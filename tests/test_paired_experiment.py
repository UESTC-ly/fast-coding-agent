"""Tests for paired experiment runner."""

from __future__ import annotations

from pathlib import Path

import pytest

from benchmarks.run_paired_experiment import (
    ExperimentConfig,
    PairedRun,
    assign_orders,
    load_results,
    _paired_run_to_dict,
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
