"""Full offline paired-experiment calibration through local Git fixtures."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from benchmarks.fake_calibration import run_fake_calibration
from qqcode.models.fake_adapter import FakeAdapter
from qqcode.models.protocol import Completion, Msg


def test_fake_calibration_runs_three_product_paths_and_analyze_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output_dir = tmp_path / "fake-calibration"
    captured_messages: list[str] = []
    original_invoke = FakeAdapter.invoke

    def recording_invoke(
        self: FakeAdapter,
        messages: list[Msg],
        *args: Any,
        **kwargs: Any,
    ) -> Completion:
        captured_messages.append(repr(messages))
        return original_invoke(self, messages, *args, **kwargs)

    monkeypatch.setattr(FakeAdapter, "invoke", recording_invoke)

    config, runs, analysis = run_fake_calibration(output_dir)

    assert config.provider == "fake"
    assert len(runs) == 3
    assert analysis["total_pairs"] == 3
    assert analysis["formal_eligible"] is False
    assert analysis["gated_verdict_valid"] is False
    assert analysis["gate_validity"] == {
        "completion_and_cost": False,
        "false_positive": False,
    }
    by_id = {run.task_id: run for run in runs}

    fast = by_id["fake-fastpath"].automatic_record
    direct = by_id["fake-direct-full"].automatic_record
    escalated = by_id["fake-check-fail"].automatic_record
    assert fast is not None and fast.behavioral_complete
    assert fast.route_decision == "fastpath"
    assert fast.l1_decision == "fastpath"
    assert fast.mode_used == "fastpath"
    assert fast.finish_reason == "fastpath_ok"
    assert fast.candidate_history
    assert direct is not None and direct.behavioral_complete
    assert direct.route_decision == "fullagent"
    assert direct.l1_decision == "fullagent"
    assert direct.mode_used == "fullagent"
    assert direct.fastpath_attempted is False
    assert escalated is not None and escalated.behavioral_complete
    assert escalated.route_decision == "fastpath"
    assert escalated.l1_decision == "fastpath"
    assert escalated.mode_used == "fullagent"
    assert escalated.fastpath_attempted is True
    assert escalated.fastpath_success is False
    assert escalated.fastpath_reason == "verification_failed"
    assert any(
        entry["label"] == "fastpath_escalated"
        for entry in escalated.candidate_history
    )
    failed_checkpoint = next(
        entry
        for entry in escalated.candidate_history
        if entry["label"] == "fastpath_escalated"
    )
    failed_patch = (
        output_dir
        / "runs"
        / f"fake-check-fail_automatic_{by_id['fake-check-fail'].order}"
        / "candidates"
        / failed_checkpoint["patch_file"]
    ).read_text()
    assert '+    return value.replace(" ", "-")' in failed_patch

    verification_events = [
        json.loads(line)
        for line in (
            output_dir
            / "runs"
            / f"fake-fastpath_automatic_{by_id['fake-fastpath'].order}"
            / "events.jsonl"
        ).read_text().splitlines()
    ]
    assert any(
        event["meta"] == {"phase": "verification", "status": "verified"}
        and event["detail"] == "verified and ready for review"
        for event in verification_events
    )
    assert all("hidden acceptance verified" not in event["detail"] for event in verification_events)

    assert all(
        run.forced_full_record is not None
        and run.forced_full_record.mode == "full"
        and run.forced_full_record.fastpath_attempted is False
        and run.forced_full_record.behavioral_complete
        for run in runs
    )
    assert analysis["combined"]["paths"] == {
        "terminal_fastpath": {"attempted": 1, "completed": 1},
        "direct_fullagent": {"attempted": 1, "completed": 1},
        "fallback_fullagent": {"attempted": 1, "completed": 1},
        "routing_errors": 0,
    }

    model_context = "\n".join(captured_messages)
    for hidden_fragment in (
        "test_terminal_hidden.py",
        "test_fallback_hidden.py",
        "test_direct_hidden.py",
        "HiddenSlugAcceptance",
        "HiddenLabelAcceptance",
        "HiddenIdentifierAcceptance",
        "test_backslash_is_replaced",
        "test_spaces_are_replaced",
        "test_colon_is_replaced",
        "test_plain_text_is_preserved",
    ):
        assert hidden_fragment not in model_context

    suite = json.loads(config.suite_path.read_text())
    assert suite["schema_version"] == 2
    assert all(
        task["fixture"]["type"] == "local_artifact"
        for task in suite["tasks"]
    )
    expected_paths = {
        "fake-fastpath": ("terminal_slug.py", "test_terminal_hidden.py"),
        "fake-check-fail": ("fallback_label.py", "test_fallback_hidden.py"),
        "fake-direct-full": ("direct_identifier.py", "test_direct_hidden.py"),
    }
    assert {
        task["id"]: (task["allowed_paths"][0], task["acceptance_command"][-1])
        for task in suite["tasks"]
    } == expected_paths
    assert len({task["source_statement"] for task in suite["tasks"]}) == 3

    check_task = next(
        task for task in suite["tasks"] if task["id"] == "fake-check-fail"
    )
    baseline = check_task["base_commit"]
    repository = Path(check_task["repository_url"])
    public_check = subprocess.run(
        ["git", "show", f"{baseline}:.qqcode/checks.toml"],
        cwd=repository,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    for source_path, hidden_path in expected_paths.values():
        public_path = hidden_path.replace("_hidden.py", "_public.py")
        assert f'paths = ["{source_path}"]' in public_check
        assert public_path in public_check
        assert hidden_path not in public_check
        hidden_at_baseline = subprocess.run(
            ["git", "cat-file", "-e", f"{baseline}:{hidden_path}"],
            cwd=repository,
            capture_output=True,
            text=True,
        )
        assert hidden_at_baseline.returncode != 0
    assert subprocess.run(
        ["git", "rev-list", "--all"],
        cwd=repository,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines() == [baseline]
    assert subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=repository,
        capture_output=True,
        text=True,
        check=True,
    ).stdout == ""

    fixture_audit = json.loads((output_dir / "fixture_audit.json").read_text())
    expected_audit = {
        "baseline": {"public": False, "hidden": False},
        "reference": {"public": True, "hidden": True},
        "public_only_mutant": {"public": True, "hidden": False},
        "hidden_only_mutant": {"public": False, "hidden": True},
    }
    assert fixture_audit == dict.fromkeys(expected_paths, expected_audit)

    plan = json.loads((output_dir / "plan.json").read_text())["plan"]
    input_paths = {
        Path(entry["path"]).name for entry in plan["suite"]["task_inputs"]
    }
    assert {
        "fake_suite.json",
        "fake-fastpath.reference.patch",
        "fake-fastpath.hidden.patch",
        "fake-check-fail.reference.patch",
        "fake-check-fail.hidden.patch",
        "fake-direct-full.reference.patch",
        "fake-direct-full.hidden.patch",
    } <= input_paths

    results_path = output_dir / "paired_runs.jsonl"
    rows = [json.loads(line) for line in results_path.read_text().splitlines()]
    assert len(rows) == 3
    assert all(row["automatic"]["candidate_history"] for row in rows)
    assert (output_dir / "preflight_receipts.jsonl").is_file()
    analysis_before = (output_dir / "analysis.json").read_bytes()

    rerun = subprocess.run(
        [
            sys.executable,
            "-m",
            "benchmarks.run_paired_experiment",
            "--suite",
            str(config.suite_path),
            "--output-dir",
            str(output_dir),
            "--provider",
            "fake",
            "--model",
            "fake-model",
            "--reasoning-effort",
            "none",
            "--order-seed",
            str(config.order_seed),
            "--allow-unsealed",
            "--analyze-only",
        ],
        cwd=Path(__file__).parents[1],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert rerun.returncode == 0, rerun.stderr
    assert "Gate 1 completion" in rerun.stdout
    assert "Gate 2 cost saving" in rerun.stdout
    assert "Gate 3 false-pos" in rerun.stdout
    assert (output_dir / "analysis.json").read_bytes() == analysis_before


def test_fake_calibration_refuses_to_overwrite_existing_receipts(tmp_path: Path) -> None:
    output_dir = tmp_path / "existing"
    output_dir.mkdir()
    receipt = output_dir / "paired_runs.jsonl"
    receipt.write_text("historical\n")

    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        run_fake_calibration(output_dir)

    assert receipt.read_text() == "historical\n"


def test_fake_calibration_canonicalizes_relative_output_before_fixture_creation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    config, runs, _ = run_fake_calibration(Path("relative-calibration"))

    assert config.output_dir == (tmp_path / "relative-calibration").resolve()
    assert len(runs) == 3
    suite = json.loads(config.suite_path.read_text())
    assert all(
        Path(task["repository_url"]).is_absolute() for task in suite["tasks"]
    )
