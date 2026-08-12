"""Tests for paired experiment runner."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from benchmarks.run_paired_experiment import (
    ExperimentConfig,
    PairedRun,
    PreflightError,
    _paired_run_to_dict,
    assign_orders,
    load_results,
    run_preflight_phase,
    save_preflight_receipts,
)
from benchmarks.qqcode_benchmark import RunRecord
from qqcode.config import Config, ProviderConfig


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_preflight_record(task_id: str, ready: bool) -> RunRecord:
    """Minimal RunRecord simulating a preflight result."""
    return RunRecord(
        task_id=task_id,
        category="simple",
        mode="preflight",
        order="preflight",
        cycle=0,
        agent_success=False,
        mode_used="preflight",
        finish_reason="preflight_ok" if ready else "fixture_error",
        fastpath_attempted=False,
        fastpath_success=False,
        turns_used=0,
        tokens_total=0,
        tokens_routing=0,
        tokens_fastpath=0,
        tokens_fullagent=0,
        tokens_subagent=0,
        duration_ms=0.0,
        behavioral_complete=ready,
        acceptance_output="",
        preflight_ready=ready,
        baseline_failed=ready,
        reference_passed=ready,
        error=None if ready else "baseline did not fail",
        sealed_manifest_sha256="",
    )


_FAKE_TASKS = [
    {
        "id": "task-001", "difficulty": "simple",
        "repository_url": "https://github.com/fake/repo", "base_commit": "abc123",
    },
    {
        "id": "task-002", "difficulty": "simple",
        "repository_url": "https://github.com/fake/repo", "base_commit": "def456",
    },
]

_FAKE_CONFIG = Config(
    anthropic=ProviderConfig(api_key="fake-key"),
    openai=None,
    default_provider="anthropic",
    default_model="test-model",
)


class TestOrderAssignment:
    """Test AB/BA order assignment logic."""

    def test_assigns_orders_deterministically(self) -> None:
        """Same seed produces same order assignment."""
        task_ids = ["task_a", "task_b", "task_c", "task_d"]

        orders1 = assign_orders(task_ids, seed=42)
        orders2 = assign_orders(task_ids, seed=42)

        assert orders1 == orders2

    def test_different_seeds_produce_different_orders(self) -> None:
        """Different seeds produce different assignments."""
        task_ids = ["task_a", "task_b", "task_c", "task_d"]

        orders1 = assign_orders(task_ids, seed=42)
        orders2 = assign_orders(task_ids, seed=99)

        # They should differ (probabilistic but almost certain for 4 tasks)
        assert orders1 != orders2

    def test_balances_ab_ba(self) -> None:
        """Order assignment is roughly balanced between AB and BA."""
        task_ids = [f"task_{i}" for i in range(100)]

        orders = assign_orders(task_ids, seed=42)

        ab_count = sum(1 for o in orders.values() if o == "AB")
        ba_count = sum(1 for o in orders.values() if o == "BA")

        # Should be exactly 50/50 for even count
        assert ab_count == 50
        assert ba_count == 50


class TestExperimentConfig:
    """Test experiment configuration."""

    def test_config_hash_is_deterministic(self, tmp_path: Path) -> None:
        """Same config produces same hash."""
        config1 = ExperimentConfig(
            suite_path=tmp_path / "suite.json",
            output_dir=tmp_path / "output",
            provider="anthropic",
            model="claude-opus-4",
            reasoning_effort="medium",
            order_seed=42,
        )

        config2 = ExperimentConfig(
            suite_path=tmp_path / "suite.json",
            output_dir=tmp_path / "output",
            provider="anthropic",
            model="claude-opus-4",
            reasoning_effort="medium",
            order_seed=42,
        )

        assert config1.hash() == config2.hash()

    def test_different_configs_have_different_hashes(self, tmp_path: Path) -> None:
        """Different configs produce different hashes."""
        config1 = ExperimentConfig(
            suite_path=tmp_path / "suite.json",
            output_dir=tmp_path / "output",
            provider="anthropic",
            model="claude-opus-4",
            reasoning_effort="medium",
            order_seed=42,
        )

        config2 = ExperimentConfig(
            suite_path=tmp_path / "suite.json",
            output_dir=tmp_path / "output",
            provider="anthropic",
            model="claude-opus-4",
            reasoning_effort="high",  # Different
            order_seed=42,
        )

        assert config1.hash() != config2.hash()


class TestResultSerialization:
    """Test paired run serialization and deserialization."""

    def test_paired_run_to_dict_with_no_records(self) -> None:
        """PairedRun with only errors serializes correctly."""
        run = PairedRun(
            task_id="test_task",
            difficulty="simple",
            order="AB",
            automatic_error="Network timeout",
            forced_full_error="Network timeout",
        )

        result = _paired_run_to_dict(run)

        assert result["task_id"] == "test_task"
        assert result["difficulty"] == "simple"
        assert result["order"] == "AB"
        assert result["automatic"] is None
        assert result["forced_full"] is None
        assert result["automatic_error"] == "Network timeout"
        assert result["forced_full_error"] == "Network timeout"

    def test_load_results_empty_file(self, tmp_path: Path) -> None:
        """Load results from empty JSONL returns empty list."""
        results_path = tmp_path / "paired_runs.jsonl"
        results_path.write_text("")

        results = load_results(results_path)

        assert results == []

    def test_load_results_with_errors_only(self, tmp_path: Path) -> None:
        """Load results with only error entries."""
        import json

        results_path = tmp_path / "paired_runs.jsonl"

        entry = {
            "task_id": "test_task",
            "difficulty": "simple",
            "order": "AB",
            "automatic": None,
            "forced_full": None,
            "automatic_error": "Failed",
            "forced_full_error": "Failed",
        }

        results_path.write_text(json.dumps(entry) + "\n")

        results = load_results(results_path)

        assert len(results) == 1
        assert results[0].task_id == "test_task"
        assert results[0].automatic_error == "Failed"
        assert results[0].forced_full_error == "Failed"


# ---------------------------------------------------------------------------
# Preflight guard
# ---------------------------------------------------------------------------

class TestPreflightGuard:
    """Tests for run_preflight_phase, save_preflight_receipts, PreflightError."""

    def test_all_passing_returns_ready_records(self, tmp_path: Path) -> None:
        """run_preflight_phase returns records with preflight_ready=True when all pass."""
        config = ExperimentConfig(
            suite_path=Path("fake.json"), output_dir=tmp_path,
            provider="anthropic", model="fake-model",
            reasoning_effort="medium", order_seed=42,
        )
        ready = {t["id"]: _make_preflight_record(t["id"], True) for t in _FAKE_TASKS}

        with (
            patch("benchmarks.run_paired_experiment._fetch_fixture",
                  return_value=MagicMock()),
            patch("benchmarks.run_paired_experiment._ensure_venv",
                  return_value=Path("/fake/python")),
            patch("benchmarks.run_paired_experiment._run_one",
                  side_effect=lambda task, **kw: ready[task["id"]]),
        ):
            records = run_preflight_phase(_FAKE_TASKS, config, MagicMock(), _FAKE_CONFIG)

        assert len(records) == 2
        assert all(r.preflight_ready for r in records)

    def test_failing_task_returned_without_raising(self, tmp_path: Path) -> None:
        """run_preflight_phase returns all records even when some fail."""
        config = ExperimentConfig(
            suite_path=Path("fake.json"), output_dir=tmp_path,
            provider="anthropic", model="fake-model",
            reasoning_effort="medium", order_seed=42,
        )
        mixed = {
            "task-001": _make_preflight_record("task-001", True),
            "task-002": _make_preflight_record("task-002", False),
        }

        with (
            patch("benchmarks.run_paired_experiment._fetch_fixture",
                  return_value=MagicMock()),
            patch("benchmarks.run_paired_experiment._ensure_venv",
                  return_value=Path("/fake/python")),
            patch("benchmarks.run_paired_experiment._run_one",
                  side_effect=lambda task, **kw: mixed[task["id"]]),
        ):
            records = run_preflight_phase(_FAKE_TASKS, config, MagicMock(), _FAKE_CONFIG)

        assert len(records) == 2
        by_id = {r.task_id: r.preflight_ready for r in records}
        assert by_id["task-001"] is True
        assert by_id["task-002"] is False

    def test_fixture_prep_failure_produces_failing_record(self, tmp_path: Path) -> None:
        """When _fetch_fixture raises, a failing record is created (no crash)."""
        config = ExperimentConfig(
            suite_path=Path("fake.json"), output_dir=tmp_path,
            provider="anthropic", model="fake-model",
            reasoning_effort="medium", order_seed=42,
        )

        with patch("benchmarks.run_paired_experiment._fetch_fixture",
                   side_effect=RuntimeError("network unreachable")):
            records = run_preflight_phase(
                _FAKE_TASKS[:1], config, MagicMock(), _FAKE_CONFIG
            )

        assert len(records) == 1
        assert records[0].preflight_ready is False
        assert "network unreachable" in (records[0].error or "")

    def test_preflight_error_carries_failed_ids(self) -> None:
        """PreflightError stores the failing task IDs and includes them in str()."""
        err = PreflightError(["task-002", "task-007"])
        assert "task-002" in str(err)
        assert err.failed_task_ids == ["task-002", "task-007"]

    def test_save_preflight_receipts_writes_jsonl(self, tmp_path: Path) -> None:
        """save_preflight_receipts writes one JSON line per record."""
        config = ExperimentConfig(
            suite_path=Path("fake.json"), output_dir=tmp_path,
            provider="anthropic", model="fake-model",
            reasoning_effort="medium", order_seed=42,
        )
        records = [
            _make_preflight_record("task-001", True),
            _make_preflight_record("task-002", False),
        ]

        path = save_preflight_receipts(config, records)

        assert path.exists()
        lines = [json.loads(ln) for ln in path.read_text().splitlines() if ln.strip()]
        assert len(lines) == 2
        assert lines[0]["task_id"] == "task-001"
        assert lines[1]["task_id"] == "task-002"

    def test_skip_preflight_serialises_to_dict(self, tmp_path: Path) -> None:
        """skip_preflight=True is included in to_dict() and hash()."""
        config = ExperimentConfig(
            suite_path=Path("fake.json"), output_dir=tmp_path,
            provider="anthropic", model="fake-model",
            reasoning_effort="medium", order_seed=42,
            skip_preflight=True,
        )
        assert config.to_dict()["skip_preflight"] is True
        assert len(config.hash()) == 16

    def test_skip_preflight_changes_hash(self, tmp_path: Path) -> None:
        """skip_preflight flag changes the config hash."""
        base = ExperimentConfig(
            suite_path=Path("fake.json"), output_dir=tmp_path,
            provider="anthropic", model="fake-model",
            reasoning_effort="medium", order_seed=42,
        )
        skipped = ExperimentConfig(
            suite_path=Path("fake.json"), output_dir=tmp_path,
            provider="anthropic", model="fake-model",
            reasoning_effort="medium", order_seed=42,
            skip_preflight=True,
        )
        assert base.hash() != skipped.hash()
