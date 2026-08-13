"""Deterministic, offline provider coverage for experiment calibration."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from qqcode.config import Config
from qqcode.models.factory import build_client
from qqcode.models.fake_adapter import FAKE_TASK_PREFIX
from qqcode.models.protocol import (
    CostLedger,
    Msg,
    OutputSpec,
    Role,
    TextContent,
    ToolResultContent,
    ToolSpec,
    ToolUseContent,
)
from qqcode.orchestrator import run_task


def _config() -> Config:
    return Config(
        anthropic=None,
        openai=None,
        default_provider="anthropic",
        default_model=None,
    )


def _task(scenario: str) -> str:
    fastpath_new_string = "return 3" if scenario == "check_fail" else "return 2"
    return (
        f'{FAKE_TASK_PREFIX}{{"scenario":"{scenario}","path":"app.py",'
        f'"old_string":"return 1","new_string":"return 2",'
        f'"fastpath_new_string":"{fastpath_new_string}"}}'
    )


def _messages(scenario: str) -> list[Msg]:
    return [Msg(role=Role.USER, content=[TextContent(text=_task(scenario))])]


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    checks = repo / ".qqcode" / "checks.toml"
    checks.parent.mkdir(parents=True)
    (repo / "app.py").write_text("def value():\n    return 1\n")
    checks.write_text(
        'version = 1\n[[checks]]\nname = "fake-value"\n'
        'paths = ["**/*.py"]\n'
        'command = ["python", "-c", "import app; assert app.value() == 2"]\n'
        "timeout = 30\n"
    )
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "fake@example.invalid"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Fake Provider"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "baseline"], cwd=repo, check=True)
    return repo


def test_fake_provider_requires_explicit_structured_task_marker() -> None:
    client, _ = build_client(
        _config(), provider="fake", ledger=CostLedger(), tier_models=None
    )

    with pytest.raises(ValueError, match="fake task marker"):
        client.invoke(
            messages=[Msg(role=Role.USER, content=[TextContent(text="ordinary task")])],
            output_spec=OutputSpec(tool_name="classify_task", schema={"type": "object"}),
            phase="routing",
        )


@pytest.mark.parametrize(
    ("scenario", "decision"),
    [
        ("fastpath", "fastpath"),
        ("direct_full", "fullagent"),
        ("check_fail", "fastpath"),
    ],
)
def test_fake_provider_routes_calibration_scenarios(scenario: str, decision: str) -> None:
    client, _ = build_client(_config(), provider="fake", ledger=CostLedger())

    completion = client.invoke(
        messages=_messages(scenario),
        output_spec=OutputSpec(tool_name="classify_task", schema={"type": "object"}),
        phase="routing",
    )

    block = completion.content[0]
    assert isinstance(block, ToolUseContent)
    assert block.name == "classify_task"
    assert block.input["decision"] == decision
    assert block.input["files"] == ["app.py"]


@pytest.mark.parametrize(
    ("scenario", "expected_new_string"),
    [("fastpath", "return 2"), ("check_fail", "return 3")],
)
def test_fake_provider_generates_expected_fastpath_candidate(
    scenario: str, expected_new_string: str
) -> None:
    client, _ = build_client(_config(), provider="fake", ledger=CostLedger())

    completion = client.invoke(
        messages=_messages(scenario),
        output_spec=OutputSpec(tool_name="submit_patch", schema={"type": "object"}),
        phase="fastpath",
    )

    block = completion.content[0]
    assert isinstance(block, ToolUseContent)
    assert block.input["operations"][0]["new_string"] == expected_new_string


def test_fake_provider_drives_fullagent_edit_then_finish() -> None:
    client, ledger = build_client(_config(), provider="fake", ledger=CostLedger())
    tools = [
        ToolSpec(name="edit_file", description="edit", input_schema={"type": "object"}),
        ToolSpec(name="finish", description="finish", input_schema={"type": "object"}),
    ]

    first = client.invoke(messages=_messages("direct_full"), tools=tools, phase="fullagent")
    edit = first.content[0]
    assert isinstance(edit, ToolUseContent)
    assert edit.name == "edit_file"
    assert edit.input == {
        "path": "app.py",
        "old_string": "return 1",
        "new_string": "return 2",
    }

    second = client.invoke(
        messages=[
            *_messages("direct_full"),
            Msg(role=Role.ASSISTANT, content=[edit]),
            Msg(
                role=Role.TOOL,
                content=[ToolResultContent(tool_use_id=edit.id, content="edited")],
            ),
        ],
        tools=tools,
        phase="fullagent",
    )
    finish = second.content[0]
    assert isinstance(finish, ToolUseContent)
    assert finish.name == "finish"
    assert ledger.calls == 2


def test_fake_provider_does_not_finish_after_failed_edit() -> None:
    client, _ = build_client(_config(), provider="fake", ledger=CostLedger())
    tools = [
        ToolSpec(name="edit_file", description="edit", input_schema={"type": "object"}),
        ToolSpec(name="finish", description="finish", input_schema={"type": "object"}),
    ]
    failed_edit = ToolUseContent(id="failed", name="edit_file", input={})

    completion = client.invoke(
        messages=[
            *_messages("direct_full"),
            Msg(role=Role.ASSISTANT, content=[failed_edit]),
            Msg(
                role=Role.TOOL,
                content=[
                    ToolResultContent(
                        tool_use_id="failed", content="old_string not found", is_error=True
                    )
                ],
            ),
        ],
        tools=tools,
        phase="fullagent",
    )

    retry = completion.content[0]
    assert isinstance(retry, ToolUseContent)
    assert retry.name == "edit_file"


def test_fake_provider_name_is_explicitly_offline() -> None:
    client, _ = build_client(_config(), provider="fake", ledger=CostLedger())
    assert type(client._adapter).__name__ == "FakeAdapter"  # noqa: SLF001
    assert Path(type(client._adapter).__module__.replace(".", "/")).name == "fake_adapter"  # noqa: SLF001


@pytest.mark.parametrize(
    ("scenario", "mode_used", "escalated"),
    [
        ("fastpath", "fastpath", False),
        ("direct_full", "fullagent", False),
        ("check_fail", "fullagent", True),
    ],
)
def test_fake_provider_runs_all_automatic_product_paths(
    tmp_path: Path, scenario: str, mode_used: str, escalated: bool
) -> None:
    repo = _repo(tmp_path)

    result = run_task(
        _task(scenario),
        repo,
        _config(),
        mode="auto",
        provider="fake",
        model="fake-model",
        max_turns=4,
    )

    assert result.success
    assert result.mode_used == mode_used
    assert result.escalated_from_fastpath is escalated
    assert (repo / "app.py").read_text() == "def value():\n    return 2\n"
