"""Fake provider validation for paired experiment flow.

Validates end-to-end paired experiment machinery using FakeAdapter from tests,
without making real API calls or consuming budget.

Purpose:
- Verify JSONL output format
- Confirm paired_statistics can consume the data
- Test analyze-only mode
- Validate experiment config serialization
"""
from __future__ import annotations

import contextlib
import io
import tempfile
from pathlib import Path

import pytest

from benchmarks.qqcode_benchmark import RunRecord
from benchmarks.run_paired_experiment import (
    ExperimentConfig,
    PairedRun,
    assign_orders,
    load_results,
    save_results,
)


def make_fake_record(
    task_id: str,
    mode: str,
    passed: bool = True,
    tokens: int = 1000,
    calls: int = 3,
) -> RunRecord:
    """Create a minimal RunRecord for testing."""
    return RunRecord(
        task_id=task_id,
        category="simple",
        mode=mode,
        order="AB",
        cycle=1,
        agent_success=passed,
        mode_used="fastpath" if mode == "automatic" and passed else "fullagent",
        finish_reason=(
            "fastpath_ok" if mode == "automatic" and passed
            else "explicit" if passed
            else "max_turns"
        ),
        fastpath_attempted=mode == "automatic",
        fastpath_success=(mode == "automatic" and passed),
        turns_used=2 if passed else 10,
        tokens_total=tokens,
        tokens_routing=100,
        tokens_fastpath=tokens // 2 if mode == "automatic" else 0,
        tokens_fullagent=tokens // 2 if mode != "automatic" else 0,
        tokens_subagent=0,
        duration_ms=5000.0,
        behavioral_complete=passed,
        acceptance_output="[acceptance]\nPASSED" if passed else "[acceptance]\nFAILED",
        error=None if passed else "failed acceptance",
        model_calls=calls,
        retried_calls=0,
        structured_output_errors=0,
        fastpath_reason="" if passed else "needs more context",
        incident_type=None,
        baseline_failed=False,
        reference_passed=True,
        preflight_ready=True,
        events_recorded=5,
        candidate_checkpoints=1 if passed else 2,
        candidate_patches=1 if passed else 2,
        candidate_patch_errors=0,
        final_patch_sha256="abc123" if passed else "",
        sealed_manifest_sha256="",
    )


def test_experiment_config_serialization():
    """Verify ExperimentConfig can round-trip through JSON."""
    with tempfile.TemporaryDirectory() as tmpdir:
        config = ExperimentConfig(
            suite_path=Path("tasks/suite.json"),
            output_dir=Path(tmpdir),
            provider="anthropic",
            model="fake-model",
            reasoning_effort="medium",
            order_seed=42,
            max_tasks=5,
            calibration_only=True,
        )

        config_dict = config.to_dict()
        assert config_dict["provider"] == "anthropic"
        assert config_dict["model"] == "fake-model"
        assert config_dict["max_tasks"] == 5

        config_hash = config.hash()
        assert len(config_hash) == 16
        print(f"✓ Config serialization OK (hash: {config_hash})")


def test_order_assignment():
    """Verify AB/BA assignment is balanced and reproducible."""
    task_ids = [f"task-{i:03d}" for i in range(10)]

    # Same seed → same assignment
    orders1 = assign_orders(task_ids, seed=42)
    orders2 = assign_orders(task_ids, seed=42)
    assert orders1 == orders2

    # Different seed → different assignment
    orders3 = assign_orders(task_ids, seed=99)
    assert orders1 != orders3

    # Balance check
    ab_count = sum(1 for o in orders1.values() if o == "AB")
    ba_count = sum(1 for o in orders1.values() if o == "BA")
    assert ab_count == ba_count == 5

    print(f"✓ Order assignment OK (AB={ab_count}, BA={ba_count})")


def test_paired_run_serialization():
    """Verify PairedRun can save/load through JSONL."""
    with tempfile.TemporaryDirectory() as tmpdir:
        output_dir = Path(tmpdir)

        config = ExperimentConfig(
            suite_path=Path("fake.json"),
            output_dir=output_dir,
            provider="anthropic",
            model="fake-model",
            reasoning_effort="medium",
            order_seed=42,
        )

        # Create fake paired runs
        runs = [
            PairedRun(
                task_id="task-001",
                difficulty="simple",
                order="AB",
                automatic_record=make_fake_record("task-001", "automatic", True),
                forced_full_record=make_fake_record("task-001", "full", True),
            ),
            PairedRun(
                task_id="task-002",
                difficulty="medium",
                order="BA",
                automatic_record=make_fake_record("task-002", "automatic", False),
                forced_full_record=make_fake_record("task-002", "full", True),
            ),
        ]

        # Save and reload
        save_results(config, runs)

        results_path = output_dir / "paired_runs.jsonl"
        assert results_path.exists()

        loaded = load_results(results_path)
        assert len(loaded) == 2
        assert loaded[0].task_id == "task-001"
        assert loaded[0].automatic_record.behavioral_complete is True
        assert loaded[1].automatic_record.behavioral_complete is False

        print(f"✓ JSONL serialization OK ({len(loaded)} runs)")


def test_statistics_integration():
    """Verify paired_statistics can consume fake experiment results."""
    from benchmarks.paired_statistics import (
        audit_batch_completeness,
        paired_risk_difference_ci,
    )

    with tempfile.TemporaryDirectory() as tmpdir:
        output_dir = Path(tmpdir)

        config = ExperimentConfig(
            suite_path=Path("fake.json"),
            output_dir=output_dir,
            provider="anthropic",
            model="fake-model",
            reasoning_effort="medium",
            order_seed=42,
        )

        # Scenario: Automatic has 8/10 success, Forced Full has 9/10
        runs = []
        for i in range(10):
            auto_pass = i < 8  # 80% success
            full_pass = i < 9  # 90% success
            runs.append(
                PairedRun(
                    task_id=f"task-{i:03d}",
                    difficulty="simple",
                    order="AB" if i % 2 == 0 else "BA",
                    automatic_record=make_fake_record(
                        f"task-{i:03d}", "automatic", auto_pass
                    ),
                    forced_full_record=make_fake_record(
                        f"task-{i:03d}", "full", full_pass
                    ),
                )
            )

        save_results(config, runs)
        loaded = load_results(output_dir / "paired_runs.jsonl")

        # Audit completeness
        planned_ids = {f"task-{i:03d}" for i in range(10)}
        actual_ids = [r.task_id for r in loaded]
        report = audit_batch_completeness(planned_ids, actual_ids)
        assert report.planned_count == 10
        assert report.actual_count == 10
        assert len(report.missing_ids) == 0
        assert len(report.extra_ids) == 0
        assert report.is_complete is True
        print(f"✓ Completeness audit OK: {report.actual_count}/{report.planned_count}")

        # Compute risk difference CI
        automatic_success = [
            r.automatic_record.behavioral_complete for r in loaded if r.automatic_record
        ]
        forced_full_success = [
            r.forced_full_record.behavioral_complete
            for r in loaded
            if r.forced_full_record
        ]

        ci = paired_risk_difference_ci(
            automatic_success, forced_full_success, confidence_level=0.95
        )

        # Automatic 80% vs Forced Full 90% → RD ≈ -10pp (in percentage points)
        assert ci.risk_difference < 0  # Automatic worse
        assert -15.0 < ci.risk_difference < -5.0  # Between -15pp and -5pp
        print(
            f"✓ Risk difference CI OK: "
            f"RD={ci.risk_difference:.1f}pp [95% CI lower: {ci.ci_lower:.1f}pp]"
        )


def test_analyze_results_end_to_end():
    """Verify analyze_results() and _print_analysis() run without crashing.

    This test covers the full analysis path that was previously broken:
    _analyze_stratum had wrong field names for PairedCostSavingResult and
    exact_binomial_fp_upper_bound, and main() referenced a non-existent
    'report' key.
    """
    from benchmarks.run_paired_experiment import (
        _build_plan_receipt,
        _print_analysis,
        analyze_results,
        assign_orders_by_difficulty,
        save_preflight_receipts,
    )

    with tempfile.TemporaryDirectory() as tmpdir:
        output_dir = Path(tmpdir)
        config = ExperimentConfig(
            suite_path=Path("fake.json"),
            output_dir=output_dir,
            provider="anthropic",
            model="fake-model",
            reasoning_effort="medium",
            order_seed=42,
        )

        runs = [
            PairedRun(
                task_id=f"task-{i:03d}",
                difficulty="simple",
                order="AB" if i % 2 == 0 else "BA",
                automatic_record=make_fake_record(
                    f"task-{i:03d}", "automatic", i < 8
                ),
                forced_full_record=make_fake_record(
                    f"task-{i:03d}", "full", i < 9
                ),
            )
            for i in range(10)
        ]

        tasks = [
            {"id": f"task-{i:03d}", "category": "simple"}
            for i in range(10)
        ]
        orders = assign_orders_by_difficulty(tasks, config.order_seed)
        plan = _build_plan_receipt(
            config,
            tasks,
            orders,
            suite_file_sha256="fake-suite-digest",
            sealed_manifest_sha256="test-seal",
            sealed_manifest_file_sha256="test-seal-file",
            seal_approved=True,
        )
        preflight = []
        for task in tasks:
            record = make_fake_record(task["id"], "preflight", True)
            record.mode_used = "preflight"
            record.finish_reason = "preflight_ready"
            record.order = "preflight"
            record.cycle = 0
            record.baseline_failed = True
            record.reference_passed = True
            record.preflight_ready = True
            record.sealed_manifest_sha256 = "test-seal"
            record.preflight_plan_sha256 = str(plan["plan_sha256"])
            preflight.append(record)
        save_preflight_receipts(config, preflight)
        for run in runs:
            assert run.automatic_record is not None
            assert run.forced_full_record is not None
            run.order = orders[run.task_id]
            run.automatic_record.sealed_manifest_sha256 = "test-seal"
            run.forced_full_record.sealed_manifest_sha256 = "test-seal"
        report = analyze_results(config, runs, plan)

        # Required top-level keys
        assert "config_hash" in report
        assert "total_pairs" in report
        assert report["total_pairs"] == 10

        # simple stratum must have all three gate keys
        s = report["simple"]
        assert "completion" in s
        assert "cost_savings" in s
        assert s["false_positive"] is not None
        assert s["false_positive"]["terminal_attempts"] == 8
        assert s["false_positive"]["false_positives"] == 0

        # Completion fields
        c = s["completion"]
        assert c["automatic_rate"] == pytest.approx(80.0)
        assert c["forced_rate"] == pytest.approx(90.0)
        assert c["risk_difference_pp"] == pytest.approx(-10.0, abs=0.1)
        assert c["non_inferior"] is None

        # Cost savings fields (not the old wrong names)
        cs = s["cost_savings"]
        assert "observed_saving_frac" in cs
        assert "significantly_positive" in cs
        assert "total_auto_calls" in cs
        assert "total_forced_calls" in cs

        # _print_analysis must not crash
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            _print_analysis(report)
        output = buf.getvalue()
        assert "Gate 1 completion" in output
        assert "Gate 2 cost saving" in output
        assert "Gate 3 false-pos" in output

        print("✓ analyze_results() end-to-end OK")


if __name__ == "__main__":
    print("=" * 60)
    print("Fake Provider Validation for Paired Experiment")
    print("=" * 60)

    test_experiment_config_serialization()
    test_order_assignment()
    test_paired_run_serialization()
    test_statistics_integration()
    test_analyze_results_end_to_end()

    print("\n" + "=" * 60)
    print("✓ All fake provider validations passed")
    print("=" * 60)
