"""Daily FastPath verification, escalation, routing, and UI semantics."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from rich.console import Console

from qqcode.acceptance import AcceptanceHarness, AcceptanceTest
from qqcode.config import Config, ProviderConfig
from qqcode.models.billing import BilledClient, RetryPolicy
from qqcode.models.protocol import Completion, CostLedger, Msg, ToolUseContent, Usage
from qqcode.orchestrator import RunResult, run_task
from qqcode.repl import _report_turn
from qqcode.routing import RoutingDecision, route_task
from qqcode.skills import SkillIndex


class FakeAdapter:
    def __init__(self, script: list[Completion]) -> None:
        self.script = list(script)
        self.calls = 0
        self.messages: list[list[Msg]] = []

    def invoke(self, messages: list[Msg], **_: Any) -> Completion:
        self.calls += 1
        self.messages.append(messages)
        if not self.script:
            raise AssertionError("fake script exhausted")
        return self.script.pop(0)


def _completion(name: str, payload: dict[str, Any]) -> Completion:
    return Completion(
        content=[ToolUseContent(id=f"{name}-1", name=name, input=payload)],
        stop_reason="tool_use",
        usage=Usage(input_tokens=10, output_tokens=5),
        raw={},
    )


def _replace(path: str, old: str, new: str) -> Completion:
    return _completion(
        "submit_patch",
        {
            "reasoning": "small local edit",
            "operations": [
                {
                    "op": "replace_exact",
                    "path": path,
                    "old_string": old,
                    "new_string": new,
                }
            ],
        },
    )


def _l1(path: str, **overrides: Any) -> Completion:
    payload: dict[str, Any] = {
        "decision": "fastpath",
        "confidence": 0.95,
        "files": [path],
        "reasoning": "bounded edit",
        "needs_exploration": False,
        "needs_execution": False,
        "needs_iteration": False,
        "risk_level": "low",
        "verification_required": True,
    }
    payload.update(overrides)
    return _completion("classify_task", payload)


def _write(path: str, content: str) -> Completion:
    return _completion("write_file", {"path": path, "content": content})


def _finish() -> Completion:
    return _completion("finish", {"summary": "completed in Full Agent"})


def _config() -> Config:
    return Config(
        anthropic=ProviderConfig(api_key="fake"),
        openai=None,
        default_provider="anthropic",
        default_model="fake-model",
    )


def _checks(repo: Path, command: list[str]) -> None:
    config = repo / ".qqcode" / "checks.toml"
    config.parent.mkdir(parents=True, exist_ok=True)
    argv = ", ".join(f'"{part}"' for part in command)
    config.write_text(
        "version = 1\n[[checks]]\nname = \"daily-python\"\n"
        "paths = [\"**/*.py\"]\n"
        f"command = [{argv}]\ntimeout = 30\n"
    )


def _run(repo: Path, adapter: FakeAdapter, **kwargs: Any) -> RunResult:
    client = BilledClient(
        adapter,
        ledger=CostLedger(),
        retry_policy=RetryPolicy(max_attempts=1, sleep=lambda _: None),
    )
    with patch("qqcode.orchestrator.build_client", return_value=(client, client._ledger)):
        return run_task("Change VALUE in app.py from 1 to 2", repo, _config(), **kwargs)


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("VALUE = 1\n")
    return repo


def test_verified_fastpath_uses_one_patch_call_then_asks_for_confirmation(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _checks(repo, ["python", "-c", "from pathlib import Path; assert 'VALUE = 2' in Path('app.py').read_text()"])
    adapter = FakeAdapter([_replace("app.py", "VALUE = 1", "VALUE = 2")])
    reviews = []

    result = _run(repo, adapter, mode="fast", confirm=lambda review: reviews.append(review) or True)

    assert result.success
    assert result.verification_status == "verified"
    assert adapter.calls == 1
    assert len(reviews) == 1
    assert (repo / "app.py").read_text() == "VALUE = 2\n"


def test_failed_check_escalates_from_clean_baseline_with_safe_diagnostic(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _checks(
        repo,
        [
            "python",
            "-c",
            "import sys; print('test failed'); print('API_KEY=super-secret'); sys.exit(9)",
        ],
    )
    adapter = FakeAdapter(
        [
            _l1("app.py"),
            _replace("app.py", "VALUE = 1", "VALUE = 2"),
            _write("app.py", "VALUE = 3\n"),
            _finish(),
        ]
    )

    result = _run(repo, adapter, mode="auto", confirm=lambda _: True)

    assert result.success
    assert result.mode_used == "fullagent"
    assert result.escalated_from_fastpath is True
    assert (repo / "app.py").read_text() == "VALUE = 3\n"
    full_prompt = "\n".join(
        block.text
        for message in adapter.messages[2]
        for block in message.content
        if hasattr(block, "text")
    )
    assert "daily-python" in full_prompt
    assert "exit_code=9" in full_prompt
    assert "test failed" in full_prompt
    assert "super-secret" not in full_prompt
    assert "qqcode_shadow_" not in full_prompt


def test_rejection_keeps_real_repository_unchanged(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _checks(repo, ["python", "-c", "raise SystemExit(0)"])
    adapter = FakeAdapter([_replace("app.py", "VALUE = 1", "VALUE = 2")])

    result = _run(repo, adapter, mode="fast", confirm=lambda _: False)

    assert result.rejected
    assert result.verification_status == "verified"
    assert (repo / "app.py").read_text() == "VALUE = 1\n"


def test_document_change_is_review_only(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "guide.md").write_text("old\n")
    adapter = FakeAdapter([_replace("guide.md", "old", "new")])

    result = _run(repo, adapter, mode="fast", confirm=lambda _: True)

    assert result.success
    assert result.verification_status == "review_only"
    assert (repo / "guide.md").read_text() == "new\n"


@pytest.mark.parametrize("task", ["Refactor the authentication module", "重构认证模块的整体结构"])
def test_open_ended_refactor_routes_fullagent_in_english_and_chinese(task: str) -> None:
    result = route_task(task, SkillIndex(), client=None)
    assert result.decision is RoutingDecision.FULLAGENT


def test_redundant_l1_semantic_flags_do_not_override_a_bounded_edit(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _checks(repo, ["python", "-c", "raise SystemExit(0)"])
    adapter = FakeAdapter(
        [_l1("app.py", needs_execution=True, verification_required=False)]
    )
    client = BilledClient(adapter, ledger=CostLedger())

    result = route_task("Change VALUE in app.py", SkillIndex(), client, repo=repo)

    assert result.decision is RoutingDecision.FASTPATH
    assert result.l2_override is False


def test_explicit_low_risk_checked_edit_can_route_fastpath(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _checks(repo, ["python", "-c", "raise SystemExit(0)"])
    adapter = FakeAdapter([_l1("app.py")])
    client = BilledClient(adapter, ledger=CostLedger())

    result = route_task("Change VALUE in app.py from 1 to 2", SkillIndex(), client, repo=repo)

    assert result.decision is RoutingDecision.FASTPATH


def test_source_edit_without_checks_routes_fullagent(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    adapter = FakeAdapter([_l1("app.py")])
    client = BilledClient(adapter, ledger=CostLedger())

    result = route_task("Change VALUE in app.py from 1 to 2", SkillIndex(), client, repo=repo)

    assert result.decision is RoutingDecision.FULLAGENT
    assert "verification" in result.reasoning.lower()


def test_hidden_acceptance_satisfies_the_routing_verification_gate(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    adapter = FakeAdapter([_l1("app.py")])
    client = BilledClient(adapter, ledger=CostLedger())

    result = route_task(
        "Change VALUE in app.py from 1 to 2",
        SkillIndex(),
        client,
        repo=repo,
        acceptance_available=True,
    )

    assert result.decision is RoutingDecision.FASTPATH


def test_hidden_acceptance_can_verify_terminal_fastpath_without_project_checks(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    harness = AcceptanceHarness(
        [
            AcceptanceTest(
                name="value-updated",
                command=(
                    "python",
                    "-c",
                    "from pathlib import Path; "
                    "assert 'VALUE = 2' in Path('app.py').read_text()",
                ),
            )
        ]
    )
    adapter = FakeAdapter(
        [_l1("app.py"), _replace("app.py", "VALUE = 1", "VALUE = 2")]
    )

    result = _run(
        repo,
        adapter,
        mode="auto",
        harness=harness,
        confirm=lambda _: True,
    )

    assert result.success
    assert result.mode_used == "fastpath"
    assert result.verification_status == "verified"
    assert adapter.calls == 2


def test_passing_hidden_acceptance_does_not_mask_a_failing_project_check(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    _checks(repo, ["python", "-c", "raise SystemExit(9)"])
    harness = AcceptanceHarness(
        [AcceptanceTest(name="narrow-acceptance", command=("python", "-c", "pass"))]
    )
    adapter = FakeAdapter([_replace("app.py", "VALUE = 1", "VALUE = 2")])

    result = _run(
        repo,
        adapter,
        mode="fast",
        harness=harness,
        confirm=lambda _: True,
    )

    assert not result.success
    assert result.finish_reason == "escalation_blocked"
    assert (repo / "app.py").read_text() == "VALUE = 1\n"


@pytest.mark.parametrize(
    ("status", "expected"),
    [("verified", "Verified and applied"), ("review_only", "Applied after review")],
)
def test_repl_reports_precise_fastpath_completion(status: str, expected: str) -> None:
    console = Console(file=io.StringIO(), force_terminal=False)
    result = RunResult(
        success=True,
        mode_used="fastpath",
        finish_reason="fastpath_ok",
        changed_files=frozenset({"app.py"}),
        reasoning="done",
        ledger=CostLedger(),
        verification_status=status,
    )

    _report_turn(result, "accepted", console)

    assert expected in console.file.getvalue()  # type: ignore[attr-defined]
