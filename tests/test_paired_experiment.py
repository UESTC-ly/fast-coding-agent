"""Tests for paired experiment runner."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from benchmarks.qqcode_benchmark import RunRecord
from benchmarks.run_paired_experiment import (
    ExperimentConfig,
    PairedRun,
    PreflightError,
    _analyze_stratum,
    _build_plan_receipt,
    _canonical_digest,
    _claim_output,
    _paired_run_to_dict,
    _select_tasks,
    analyze_results,
    assign_orders,
    assign_orders_by_difficulty,
    execute_paired_run,
    load_results,
    run_experiment,
    run_preflight_phase,
    save_analysis,
    save_preflight_receipts,
    validate_saved_config,
)
from benchmarks.sealed_protocol import seal_suite, seal_tasks
from qqcode.config import Config, ProviderConfig
from qqcode.workspace.isolation import (
    ISOLATION_POLICY,
    ISOLATION_PROTOCOL,
    MACOS_BACKEND,
    IsolationUnavailableError,
)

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

    def test_balances_each_difficulty_stratum(self) -> None:
        tasks = [
            *({"id": f"simple-{i}", "category": "simple"} for i in range(6)),
            *({"id": f"medium-{i}", "category": "medium"} for i in range(6)),
        ]

        orders = assign_orders_by_difficulty(tasks, seed=42)

        for prefix in ("simple", "medium"):
            stratum = [orders[f"{prefix}-{i}"] for i in range(6)]
            assert stratum.count("AB") == 3
            assert stratum.count("BA") == 3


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

    def test_output_directory_is_canonicalized_for_git_worktrees(
        self, tmp_path: Path, monkeypatch: MagicMock
    ) -> None:
        monkeypatch.chdir(tmp_path)

        config = ExperimentConfig(
            suite_path=Path("suite.json"),
            output_dir=Path("relative-results"),
            provider="openai",
            model="gpt-5.6-terra",
            reasoning_effort="medium",
            order_seed=42,
        )

        assert config.output_dir == (tmp_path / "relative-results").resolve()
        assert config.output_dir.is_absolute()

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

    def test_selected_task_ids_are_part_of_config_hash(self, tmp_path: Path) -> None:
        base = ExperimentConfig(
            suite_path=tmp_path / "suite.json",
            output_dir=tmp_path / "output",
            provider="openai",
            model="gpt-5.6-terra",
            reasoning_effort="medium",
            order_seed=42,
        )
        selected = ExperimentConfig(
            suite_path=base.suite_path,
            output_dir=base.output_dir,
            provider=base.provider,
            model=base.model,
            reasoning_effort=base.reasoning_effort,
            order_seed=base.order_seed,
            task_ids=("task-001", "task-002"),
        )

        assert selected.to_dict()["task_ids"] == ["task-001", "task-002"]
        assert selected.hash() != base.hash()


class TestTaskSelection:
    def test_selects_repeatable_ids_and_accepts_real_category_field(
        self, tmp_path: Path
    ) -> None:
        tasks = [
            {"id": "safe", "category": "simple"},
            {"id": "skip", "category": "medium"},
            {"id": "other", "category": "simple"},
        ]
        config = ExperimentConfig(
            suite_path=tmp_path / "suite.json",
            output_dir=tmp_path / "output",
            provider="openai",
            model="gpt-5.6-terra",
            reasoning_effort="medium",
            order_seed=42,
            task_ids=("safe", "skip"),
        )

        selected = _select_tasks(tasks, config)

        assert [task["id"] for task in selected] == ["safe", "skip"]


def _analysis_plan(
    config: ExperimentConfig, tasks: list[dict[str, object]]
) -> dict[str, object]:
    orders = assign_orders_by_difficulty(tasks, config.order_seed)
    plan = _build_plan_receipt(
        config,
        tasks,
        orders,
        suite_file_sha256="test-suite-digest",
        sealed_manifest_sha256="test-seal",
        sealed_manifest_file_sha256="test-seal-file",
        seal_approved=True,
    )
    _write_ready_preflight(config, tasks, plan=plan)
    return plan


def _write_ready_preflight(
    config: ExperimentConfig,
    tasks: list[dict[str, object]],
    *,
    seal: str = "test-seal",
    plan: dict[str, object] | None = None,
) -> None:
    records: list[RunRecord] = []
    for task in tasks:
        record = _agent_record(
            str(task["id"]),
            mode="preflight",
            mode_used="preflight",
            fastpath_attempted=False,
            complete=True,
            calls=0,
        )
        record.order = "preflight"
        record.cycle = 0
        record.finish_reason = "preflight_ready"
        record.preflight_ready = True
        record.baseline_failed = True
        record.reference_passed = True
        record.sealed_manifest_sha256 = seal
        record.preflight_plan_sha256 = str(
            plan.get("plan_sha256", "") if plan else ""
        )
        plan_body = plan.get("plan") if plan else None
        if isinstance(plan_body, dict) and isinstance(
            plan_body.get("isolation"), dict
        ):
            isolation = plan_body["isolation"]
            record.isolation_attestation = {
                "status": "preflight_verified",
                "plan_sha256": record.preflight_plan_sha256,
                "task_id": record.task_id,
                "protocol": isolation.get("protocol"),
                "backend": isolation.get("backend"),
                "policy_sha256": isolation.get("policy_sha256"),
                "backend_executable_sha256": isolation.get(
                    "backend_executable_sha256"
                ),
                "host_os_version": isolation.get("host_os_version"),
                "commands_quiescent": True,
            }
        records.append(record)
    save_preflight_receipts(config, records)


_VERIFIED_ISOLATION = {
    "protocol": ISOLATION_PROTOCOL,
    "backend": MACOS_BACKEND,
    "policy": ISOLATION_POLICY,
    "policy_sha256": "a" * 64,
    "capability": "verified",
    "backend_executable_sha256": "d" * 64,
    "host_os_version": "test-macos",
    "process_fork": "denied",
    "network": "denied",
    "process_info": "self-only",
}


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

    def test_execution_refuses_to_overwrite_existing_receipts(
        self, tmp_path: Path
    ) -> None:
        output = tmp_path / "existing"
        output.mkdir()
        (output / "paired_runs.jsonl").write_text("historical\n")
        config = ExperimentConfig(
            suite_path=tmp_path / "suite.json",
            output_dir=output,
            provider="openai",
            model="gpt-5.6-terra",
            reasoning_effort="medium",
            order_seed=42,
            skip_preflight=True,
        )

        with pytest.raises(FileExistsError, match="existing experiment receipt"):
            run_experiment(config)

        assert (output / "paired_runs.jsonl").read_text() == "historical\n"

    def test_analyze_only_rejects_mismatched_saved_config(
        self, tmp_path: Path
    ) -> None:
        config = ExperimentConfig(
            suite_path=tmp_path / "suite.json",
            output_dir=tmp_path / "output",
            provider="openai",
            model="gpt-5.6-terra",
            reasoning_effort="medium",
            order_seed=42,
        )
        config.output_dir.mkdir()
        saved = config.to_dict()
        saved["model"] = "different-model"
        (config.output_dir / "config.json").write_text(json.dumps(saved))

        with pytest.raises(ValueError, match="does not match"):
            validate_saved_config(config)

    def test_existing_matching_analysis_is_not_rewritten(self, tmp_path: Path) -> None:
        path = tmp_path / "analysis.json"
        analysis = {"config_hash": "abc", "total_pairs": 2}
        original = json.dumps(analysis, indent=4) + "\n"
        path.write_text(original)

        save_analysis(path, analysis)

        assert path.read_text() == original

    def test_output_claim_is_exclusive(self, tmp_path: Path) -> None:
        config = ExperimentConfig(
            suite_path=tmp_path / "suite.json",
            output_dir=tmp_path / "output",
            provider="openai",
            model="gpt-5.6-terra",
            reasoning_effort="medium",
            order_seed=42,
        )

        _claim_output(config)

        with pytest.raises(FileExistsError, match="already claimed"):
            _claim_output(config)

    def test_legacy_saved_config_normalizes_compatible_defaults(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        config = ExperimentConfig(
            suite_path=Path("suite.json"),
            output_dir=Path("output"),
            provider="openai",
            model="gpt-5.6-terra",
            reasoning_effort="medium",
            order_seed=42,
        )
        config.output_dir.mkdir()
        saved = config.to_dict()
        saved.pop("task_ids")
        saved["output_dir"] = "output"
        (config.output_dir / "config.json").write_text(json.dumps(saved))

        validate_saved_config(config)

    def test_unsealed_execution_requires_explicit_exploratory_mode(
        self, tmp_path: Path
    ) -> None:
        suite = tmp_path / "suite.json"
        suite.write_text(json.dumps({"schema_version": 1, "tasks": []}))
        config = ExperimentConfig(
            suite_path=suite,
            output_dir=tmp_path / "output",
            provider="fake",
            model="fake-model",
            reasoning_effort="none",
            order_seed=42,
            skip_preflight=True,
        )

        with pytest.raises(FileNotFoundError, match="sealed manifest"):
            run_experiment(config)

        assert not (config.output_dir / "plan.json").exists()

    def test_local_artifacts_require_verified_os_isolation_before_initialization(
        self, tmp_path: Path
    ) -> None:
        artifacts = tmp_path / "artifacts"
        artifacts.mkdir()
        (artifacts / "source.patch").write_text("source\n")
        (artifacts / "hidden.patch").write_text("hidden\n")
        suite = tmp_path / "suite.json"
        suite.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "tasks": [
                        {
                            "id": "local-artifact-task",
                            "category": "simple",
                            "fixture": {
                                "type": "local_artifact",
                                "source_patch_file": "artifacts/source.patch",
                                "test_patch_file": "artifacts/hidden.patch",
                                "source_patch_sha256": "source-hash",
                                "test_patch_sha256": "hidden-hash",
                            },
                        }
                    ],
                }
            )
        )
        config = ExperimentConfig(
            suite_path=suite,
            output_dir=tmp_path / "output",
            provider="openai",
            model="gpt-5.6-terra",
            reasoning_effort="medium",
            order_seed=42,
            skip_preflight=True,
            allow_unsealed=True,
        )

        with (
            patch("benchmarks.run_paired_experiment.Config.from_env") as from_env,
            patch(
                "benchmarks.run_paired_experiment.resolve_artifact_isolation",
                side_effect=IsolationUnavailableError("sandbox unavailable"),
            ),
            pytest.raises(IsolationUnavailableError, match="sandbox unavailable"),
        ):
            run_experiment(config)

        from_env.assert_not_called()
        assert (config.output_dir / ".experiment.lock").exists()

    def test_upstream_reference_objects_also_require_isolation_before_provider(
        self, tmp_path: Path
    ) -> None:
        suite = tmp_path / "suite.json"
        suite.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "tasks": [
                        {
                            "id": "upstream-task",
                            "category": "simple",
                            "fixture": {
                                "type": "upstream_commit",
                                "fix_commit": "deadbeef",
                            },
                        }
                    ],
                }
            )
        )
        config = ExperimentConfig(
            suite_path=suite,
            output_dir=tmp_path / "output",
            provider="openai",
            model="gpt-5.6-terra",
            reasoning_effort="medium",
            order_seed=42,
            skip_preflight=True,
            allow_unsealed=True,
        )

        with (
            patch("benchmarks.run_paired_experiment.Config.from_env") as from_env,
            patch(
                "benchmarks.run_paired_experiment.resolve_artifact_isolation",
                side_effect=IsolationUnavailableError("sandbox unavailable"),
            ),
            pytest.raises(IsolationUnavailableError, match="sandbox unavailable"),
        ):
            run_experiment(config)

        from_env.assert_not_called()
        assert (config.output_dir / ".experiment.lock").exists()

    def test_verified_isolation_is_frozen_and_propagated_to_real_arms(
        self, tmp_path: Path
    ) -> None:
        artifacts = tmp_path / "artifacts"
        artifacts.mkdir()
        (artifacts / "source.patch").write_text("source\n")
        (artifacts / "hidden.patch").write_text("hidden\n")
        suite = tmp_path / "suite.json"
        suite.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "tasks": [
                        {
                            "id": "isolated-task",
                            "category": "simple",
                            "fixture": {
                                "type": "local_artifact",
                                "source_patch_file": "artifacts/source.patch",
                                "test_patch_file": "artifacts/hidden.patch",
                                "source_patch_sha256": "source-hash",
                                "test_patch_sha256": "hidden-hash",
                            },
                        }
                    ],
                }
            )
        )
        config = ExperimentConfig(
            suite_path=suite,
            output_dir=tmp_path / "output",
            provider="openai",
            model="gpt-5.6-terra",
            reasoning_effort="medium",
            order_seed=42,
            skip_preflight=True,
            allow_unsealed=True,
        )
        isolation = MagicMock()
        isolation.receipt.return_value = _VERIFIED_ISOLATION

        with (
            patch(
                "benchmarks.run_paired_experiment.resolve_artifact_isolation",
                return_value=isolation,
            ) as resolve,
            patch(
                "benchmarks.run_paired_experiment.Config.from_env",
                return_value=_FAKE_CONFIG,
            ),
            patch(
                "benchmarks.run_paired_experiment.execute_paired_run",
                return_value=PairedRun(
                    task_id="isolated-task", difficulty="simple", order="AB"
                ),
            ) as execute,
        ):
            run_experiment(config)

        resolve.assert_called_once()
        protected = set(resolve.call_args.kwargs["protected_paths"])
        assert {suite, artifacts / "source.patch", artifacts / "hidden.patch"} <= protected
        receipt = json.loads((config.output_dir / "plan.json").read_text())
        assert receipt["plan"]["schema_version"] == 2
        assert receipt["plan"]["isolation"] == _VERIFIED_ISOLATION
        assert receipt["plan"]["suite"][
            "requires_evaluator_isolation"
        ] is True
        assert execute.call_args.kwargs["command_isolation"] is isolation
        assert execute.call_args.kwargs["isolation_plan_sha256"] == (
            receipt["plan_sha256"]
        )

    @pytest.mark.parametrize(
        ("field", "value"),
        [("task_id", "../escape"), ("runtime_key", "../../venv")],
    )
    def test_manifest_path_components_fail_before_claim_and_provider(
        self, tmp_path: Path, field: str, value: str
    ) -> None:
        task_id = value if field == "task_id" else "safe-task"
        runtime_key = value if field == "runtime_key" else "safe-runtime"
        suite = tmp_path / "suite.json"
        suite.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "tasks": [
                        {
                            "id": task_id,
                            "category": "simple",
                            "fixture": {
                                "type": "upstream_commit",
                                "runtime_key": runtime_key,
                            },
                        }
                    ],
                }
            )
        )
        config = ExperimentConfig(
            suite_path=suite,
            output_dir=tmp_path / "output",
            provider="fake",
            model="fake-model",
            reasoning_effort="none",
            order_seed=42,
            allow_unsealed=True,
        )

        with (
            patch("benchmarks.run_paired_experiment.Config.from_env") as from_env,
            pytest.raises(ValueError, match="must contain only"),
        ):
            run_experiment(config)

        from_env.assert_not_called()
        assert not (config.output_dir / ".experiment.lock").exists()

    def test_seal_mismatch_blocks_before_provider_initialization(
        self, tmp_path: Path
    ) -> None:
        suite = tmp_path / "suite.json"
        suite.write_text(
            json.dumps(
                {"tasks": [{"id": "task-a", "category": "simple"}]}
            )
        )
        seal_suite(suite)
        suite.write_text(
            json.dumps(
                {"tasks": [{"id": "task-b", "category": "simple"}]}
            )
        )
        config = ExperimentConfig(
            suite_path=suite,
            output_dir=tmp_path / "output",
            provider="fake",
            model="fake-model",
            reasoning_effort="none",
            order_seed=42,
            skip_preflight=True,
        )

        with (
            patch("benchmarks.run_paired_experiment.Config.from_env") as from_env,
            pytest.raises(ValueError, match="sealed suite digest mismatch"),
        ):
            run_experiment(config)

        from_env.assert_not_called()

    def test_unapproved_seal_requires_explicit_exploratory_mode(
        self, tmp_path: Path
    ) -> None:
        suite = tmp_path / "suite.json"
        suite.write_text(
            json.dumps(
                {"schema_version": 1, "tasks": [{"id": "task-a", "category": "simple"}]}
            )
        )
        seal_suite(suite)
        config = ExperimentConfig(
            suite_path=suite,
            output_dir=tmp_path / "output",
            provider="fake",
            model="fake-model",
            reasoning_effort="none",
            order_seed=42,
            skip_preflight=True,
        )

        with (
            patch("benchmarks.run_paired_experiment.Config.from_env") as from_env,
            pytest.raises(ValueError, match="approval failure"),
        ):
            run_experiment(config)

        from_env.assert_not_called()
        assert not (config.output_dir / ".experiment.lock").exists()

    def test_unapproved_seal_waiver_freezes_exploratory_only_plan(
        self, tmp_path: Path
    ) -> None:
        suite = tmp_path / "suite.json"
        task = {"id": "task-a", "category": "simple"}
        suite.write_text(json.dumps({"schema_version": 1, "tasks": [task]}))
        seal_suite(suite)
        config = ExperimentConfig(
            suite_path=suite,
            output_dir=tmp_path / "output",
            provider="fake",
            model="fake-model",
            reasoning_effort="none",
            order_seed=42,
            skip_preflight=True,
            allow_unsealed=True,
        )

        with (
            patch(
                "benchmarks.run_paired_experiment.Config.from_env",
                return_value=_FAKE_CONFIG,
            ),
            patch(
                "benchmarks.run_paired_experiment.execute_paired_run",
                return_value=PairedRun(
                    task_id="task-a", difficulty="simple", order="AB"
                ),
            ),
        ):
            run_experiment(config)

        plan = json.loads((config.output_dir / "plan.json").read_text())["plan"]
        assert plan["suite"]["unsealed"] is False
        assert plan["suite"]["seal_approved"] is False
        assert plan["suite"]["formal_eligible"] is False

    def test_approved_seal_with_waiver_is_still_exploratory_only(
        self, tmp_path: Path
    ) -> None:
        config = ExperimentConfig(
            suite_path=tmp_path / "suite.json",
            output_dir=tmp_path / "output",
            provider="fake",
            model="fake-model",
            reasoning_effort="none",
            order_seed=42,
            allow_unsealed=True,
        )
        task = {"id": "task-a", "category": "simple"}
        orders = assign_orders_by_difficulty([task], config.order_seed)
        plan = _build_plan_receipt(
            config,
            [task],
            orders,
            suite_file_sha256="suite-file",
            sealed_manifest_sha256="approved-seal",
            sealed_manifest_file_sha256="seal-file",
            seal_approved=True,
        )
        auto = _agent_record(
            "task-a", mode="automatic", mode_used="fastpath",
            fastpath_attempted=True, complete=True, calls=1,
        )
        forced = _agent_record(
            "task-a", mode="full", mode_used="fullagent",
            fastpath_attempted=False, complete=True, calls=2,
        )
        auto.sealed_manifest_sha256 = "approved-seal"
        forced.sealed_manifest_sha256 = "approved-seal"
        run = PairedRun(
            task_id="task-a",
            difficulty="simple",
            order=orders["task-a"],
            automatic_record=auto,
            forced_full_record=forced,
        )
        _write_ready_preflight(config, [task], plan=plan)

        analysis = analyze_results(config, [run], plan)

        assert analysis["formal_eligible"] is False
        assert analysis["gated_verdict_valid"] is False
        assert analysis["gate_validity"] == {
            "completion_and_cost": False,
            "false_positive": False,
        }

    def test_selected_schedule_receipt_applies_all_filters(
        self, tmp_path: Path
    ) -> None:
        suite = tmp_path / "suite.json"
        tasks = [
            {"id": "simple-cal", "category": "simple", "calibration": True},
            {"id": "medium-cal", "category": "medium", "calibration": True},
            {"id": "simple-other", "category": "simple", "calibration": False},
        ]
        suite.write_text(json.dumps({"schema_version": 1, "tasks": tasks}))
        config = ExperimentConfig(
            suite_path=suite,
            output_dir=tmp_path / "output",
            provider="fake",
            model="fake-model",
            reasoning_effort="none",
            order_seed=42,
            task_ids=("simple-cal", "medium-cal", "simple-other"),
            max_tasks=1,
            calibration_only=True,
            skip_preflight=True,
            allow_unsealed=True,
        )

        with (
            patch(
                "benchmarks.run_paired_experiment.Config.from_env",
                return_value=_FAKE_CONFIG,
            ),
            patch(
                "benchmarks.run_paired_experiment.execute_paired_run",
                return_value=PairedRun(
                    task_id="simple-cal", difficulty="simple", order="AB"
                ),
            ),
        ):
            run_experiment(config)

        receipt = json.loads((config.output_dir / "plan.json").read_text())
        assert [
            entry["task_id"] for entry in receipt["plan"]["schedule"]
        ] == ["simple-cal"]
        assert receipt["plan"]["suite"]["unsealed"] is True

    def test_sealed_digest_is_propagated_to_both_paired_arms(
        self, tmp_path: Path
    ) -> None:
        task = {"id": "task-a", "category": "simple"}
        config = ExperimentConfig(
            suite_path=tmp_path / "suite.json",
            output_dir=tmp_path / "output",
            provider="fake",
            model="fake-model",
            reasoning_effort="none",
            order_seed=42,
        )
        auto = _agent_record(
            "task-a", mode="automatic", mode_used="fullagent",
            fastpath_attempted=False, complete=True, calls=2,
        )
        forced = _agent_record(
            "task-a", mode="full", mode_used="fullagent",
            fastpath_attempted=False, complete=True, calls=3,
        )

        with (
            patch("benchmarks.run_paired_experiment._fetch_fixture"),
            patch(
                "benchmarks.run_paired_experiment._ensure_venv",
                return_value=tmp_path / "python",
            ),
            patch(
                "benchmarks.run_paired_experiment._run_one",
                side_effect=[auto, forced],
            ) as run_one,
        ):
            execute_paired_run(
                task,
                "AB",
                config,
                MagicMock(),
                _FAKE_CONFIG,
                config.output_dir,
                sealed_manifest_sha256="sealed-suite-digest",
            )

        assert len(run_one.call_args_list) == 2
        assert all(
            call.kwargs["sealed_manifest_sha256"] == "sealed-suite-digest"
            for call in run_one.call_args_list
        )

    def test_isolated_run_refuses_runtime_install_before_loading_fixture(
        self, tmp_path: Path
    ) -> None:
        config = ExperimentConfig(
            suite_path=tmp_path / "suite.json",
            output_dir=tmp_path / "output",
            provider="openai",
            model="gpt-5.6-terra",
            reasoning_effort="medium",
            order_seed=42,
        )
        isolation = MagicMock()

        with (
            patch(
                "benchmarks.run_paired_experiment._ensure_venv",
                side_effect=RuntimeError("pre-provisioned runtime required"),
            ) as ensure,
            patch(
                "benchmarks.run_paired_experiment._fetch_fixture"
            ) as fetch,
        ):
            run = execute_paired_run(
                {
                    "id": "isolated-runtime",
                    "category": "simple",
                    "fixture": {"runtime_key": "runtime"},
                },
                "AB",
                config,
                MagicMock(),
                _FAKE_CONFIG,
                config.output_dir,
                command_isolation=isolation,
            )

        ensure.assert_called_once_with(
            {
                "id": "isolated-runtime",
                "category": "simple",
                "fixture": {"runtime_key": "runtime"},
            },
            config.output_dir / "venvs",
            allow_create=False,
        )
        fetch.assert_not_called()
        assert "pre-provisioned runtime required" in run.automatic_error

    def test_composed_sealed_suite_passes_all_pre_call_guards(
        self, tmp_path: Path
    ) -> None:
        child = tmp_path / "child.json"
        child.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "lifecycle": {"status": "active"},
                    "tasks": [{"id": "task-a", "category": "simple"}],
                }
            )
        )
        suite = tmp_path / "suite.json"
        suite.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "lifecycle": {"status": "active"},
                    "task_files": ["child.json"],
                }
            )
        )
        tasks = [{"id": "task-a", "category": "simple"}]
        sealed_path = seal_tasks(suite, tasks)
        sealed_data = json.loads(sealed_path.read_text())
        sealed_data["approval"] = {
            "reviewer": "independent-reviewer",
            "reviewed_at": "2026-08-13T00:00:00Z",
            "notes": "approved for test",
        }
        sealed_path.write_text(json.dumps(sealed_data))
        config = ExperimentConfig(
            suite_path=suite,
            output_dir=tmp_path / "output",
            provider="fake",
            model="fake-model",
            reasoning_effort="none",
            order_seed=42,
            skip_preflight=True,
        )

        with (
            patch(
                "benchmarks.run_paired_experiment.Config.from_env",
                return_value=_FAKE_CONFIG,
            ),
            patch(
                "benchmarks.run_paired_experiment.execute_paired_run",
                return_value=PairedRun(
                    task_id="task-a", difficulty="simple", order="AB"
                ),
            ) as execute,
        ):
            run_experiment(config)

        execute.assert_called_once()
        plan = json.loads((config.output_dir / "plan.json").read_text())["plan"]
        assert plan["suite"]["unsealed"] is False
        assert plan["suite"]["formal_eligible"] is False
        assert len(plan["suite"]["task_inputs"]) == 2

    @pytest.mark.parametrize("retire_child", [False, True])
    def test_retired_root_or_child_is_rejected_before_claim_and_provider(
        self, tmp_path: Path, retire_child: bool
    ) -> None:
        child = tmp_path / "child.json"
        child.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "lifecycle": {
                        "status": "retired" if retire_child else "active",
                        **(
                            {"reason": "retired fixture"}
                            if retire_child
                            else {}
                        ),
                    },
                    "tasks": [{"id": "task-a", "category": "simple"}],
                }
            )
        )
        suite = tmp_path / "suite.json"
        suite.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "lifecycle": {
                        "status": "active" if retire_child else "retired",
                        **(
                            {}
                            if retire_child
                            else {"reason": "retired suite"}
                        ),
                    },
                    "task_files": ["child.json"],
                }
            )
        )
        config = ExperimentConfig(
            suite_path=suite,
            output_dir=tmp_path / "output",
            provider="fake",
            model="fake-model",
            reasoning_effort="none",
            order_seed=42,
        )

        with (
            patch("benchmarks.run_paired_experiment.Config.from_env") as from_env,
            patch(
                "benchmarks.run_paired_experiment.execute_paired_run"
            ) as execute,
            pytest.raises(ValueError, match="do not authorise"),
        ):
            run_experiment(config)

        from_env.assert_not_called()
        execute.assert_not_called()
        assert not (config.output_dir / ".experiment.lock").exists()

    def test_v2_contract_violation_is_rejected_before_claim_and_provider(
        self, tmp_path: Path
    ) -> None:
        suite = tmp_path / "suite.json"
        suite.write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "lifecycle": {"status": "active"},
                    "tasks": [{"id": "task-a", "category": "simple"}],
                }
            )
        )
        config = ExperimentConfig(
            suite_path=suite,
            output_dir=tmp_path / "output",
            provider="fake",
            model="fake-model",
            reasoning_effort="none",
            order_seed=42,
        )

        with (
            patch("benchmarks.run_paired_experiment.Config.from_env") as from_env,
            pytest.raises(ValueError, match="Task contract audit failed"),
        ):
            run_experiment(config)

        from_env.assert_not_called()
        assert not (config.output_dir / ".experiment.lock").exists()


def _agent_record(
    task_id: str,
    *,
    mode: str,
    mode_used: str,
    fastpath_attempted: bool,
    complete: bool,
    calls: int,
    incident: str | None = None,
) -> RunRecord:
    return RunRecord(
        task_id=task_id,
        category="simple",
        mode=mode,
        order="AB",
        cycle=1,
        agent_success=True,
        mode_used=mode_used,
        finish_reason="fastpath_ok" if mode_used == "fastpath" else "explicit",
        fastpath_attempted=fastpath_attempted,
        fastpath_success=mode_used == "fastpath",
        turns_used=0,
        tokens_total=0,
        tokens_routing=0,
        tokens_fastpath=0,
        tokens_fullagent=0,
        tokens_subagent=0,
        duration_ms=0.0,
        behavioral_complete=complete,
        acceptance_output="",
        model_calls=calls,
        incident_type=incident,
        sealed_manifest_sha256="test-seal",
    )


class TestPairedAnalysisPaths:
    def test_legacy_real_plan_without_fixture_provenance_is_descriptive_only(
        self, tmp_path: Path
    ) -> None:
        config = ExperimentConfig(
            suite_path=tmp_path / "suite.json",
            output_dir=tmp_path / "output",
            provider="openai",
            model="gpt-5.6-terra",
            reasoning_effort="medium",
            order_seed=42,
        )
        task = {"id": "legacy", "category": "simple"}
        plan = _analysis_plan(config, [task])
        order = assign_orders_by_difficulty([task], config.order_seed)["legacy"]
        suite = plan["plan"]["suite"]
        del suite["fixture_types"]
        del suite["planned_strata"]
        del suite["formal_schedule_complete"]
        plan["plan_sha256"] = _canonical_digest(plan["plan"])
        run = PairedRun(
            task_id="legacy",
            difficulty="simple",
            order=order,
            automatic_record=_agent_record(
                "legacy",
                mode="automatic",
                mode_used="fastpath",
                fastpath_attempted=True,
                complete=True,
                calls=1,
            ),
            forced_full_record=_agent_record(
                "legacy",
                mode="full",
                mode_used="fullagent",
                fastpath_attempted=False,
                complete=True,
                calls=2,
            ),
        )

        analysis = analyze_results(config, [run], plan)

        assert analysis["formal_eligible"] is False
        assert analysis["gated_verdict_valid"] is False

    def test_missing_preflight_receipt_invalidates_formal_gates(
        self, tmp_path: Path
    ) -> None:
        config = ExperimentConfig(
            suite_path=tmp_path / "suite.json",
            output_dir=tmp_path / "output",
            provider="openai",
            model="gpt-5.6-terra",
            reasoning_effort="medium",
            order_seed=42,
        )
        task = {"id": "missing-preflight", "category": "simple"}
        plan = _analysis_plan(config, [task])
        order = assign_orders_by_difficulty([task], config.order_seed)[
            "missing-preflight"
        ]
        (config.output_dir / "preflight_receipts.jsonl").unlink()
        run = PairedRun(
            task_id="missing-preflight",
            difficulty="simple",
            order=order,
            automatic_record=_agent_record(
                "missing-preflight",
                mode="automatic",
                mode_used="fastpath",
                fastpath_attempted=True,
                complete=True,
                calls=1,
            ),
            forced_full_record=_agent_record(
                "missing-preflight",
                mode="full",
                mode_used="fullagent",
                fastpath_attempted=False,
                complete=True,
                calls=2,
            ),
        )

        analysis = analyze_results(config, [run], plan)

        assert analysis["gate_validity"] == {
            "completion_and_cost": False,
            "false_positive": False,
        }
        assert analysis["receipt_contract_audit"]["preflight_errors"] == [
            "missing preflight receipt"
        ]

    def test_preflight_from_another_plan_or_isolation_is_rejected(
        self, tmp_path: Path
    ) -> None:
        config = ExperimentConfig(
            suite_path=tmp_path / "suite.json",
            output_dir=tmp_path / "output",
            provider="openai",
            model="gpt-5.6-terra",
            reasoning_effort="medium",
            order_seed=42,
        )
        task = {"id": "preflight-bound", "category": "simple"}
        orders = assign_orders_by_difficulty([task], config.order_seed)
        plan = _build_plan_receipt(
            config,
            [task],
            orders,
            suite_file_sha256="suite-file",
            sealed_manifest_sha256="test-seal",
            sealed_manifest_file_sha256="seal-file",
            seal_approved=True,
            requires_evaluator_isolation=True,
            isolation=_VERIFIED_ISOLATION,
        )
        _write_ready_preflight(config, [task], plan=plan)
        receipt_path = config.output_dir / "preflight_receipts.jsonl"
        receipt = json.loads(receipt_path.read_text())
        receipt["preflight_plan_sha256"] = "f" * 64
        receipt["isolation_attestation"]["policy_sha256"] = "e" * 64
        receipt_path.write_text(json.dumps(receipt) + "\n")

        analysis = analyze_results(config, [], plan)

        assert analysis["gate_validity"] == {
            "completion_and_cost": False,
            "false_positive": False,
        }
        assert analysis["receipt_contract_audit"]["preflight_errors"] == [
            "preflight-bound: preflight plan digest mismatch",
            "preflight-bound: preflight isolation policy_sha256 mismatch",
        ]

    def test_below_ninety_percent_clean_coverage_invalidates_paired_gates(
        self, tmp_path: Path
    ) -> None:
        config = ExperimentConfig(
            suite_path=tmp_path / "suite.json",
            output_dir=tmp_path / "output",
            provider="openai",
            model="gpt-5.6-terra",
            reasoning_effort="medium",
            order_seed=42,
        )
        tasks = [
            {
                "id": f"simple-{index}",
                "category": "simple",
                "fixture": {"type": "local_artifact"},
            }
            for index in range(60)
        ] + [
            {
                "id": f"medium-{index}",
                "category": "medium",
                "fixture": {"type": "local_artifact"},
            }
            for index in range(60)
        ]
        orders = assign_orders_by_difficulty(tasks, config.order_seed)
        plan = _build_plan_receipt(
            config,
            tasks,
            orders,
            suite_file_sha256="suite-file",
            sealed_manifest_sha256="test-seal",
            sealed_manifest_file_sha256="seal-file",
            seal_approved=True,
            requires_evaluator_isolation=True,
            isolation=_VERIFIED_ISOLATION,
        )
        _write_ready_preflight(config, tasks, plan=plan)
        runs = []
        for task in tasks:
            simple_index = (
                int(str(task["id"]).split("-")[1])
                if task["category"] == "simple"
                else -1
            )
            incident = "provider" if simple_index >= 6 else None
            order = orders[str(task["id"])]
            auto = _agent_record(
                str(task["id"]),
                mode="automatic",
                mode_used="fastpath",
                fastpath_attempted=True,
                complete=incident is None,
                calls=1,
                incident=incident,
            )
            forced = _agent_record(
                str(task["id"]),
                mode="full",
                mode_used="fullagent",
                fastpath_attempted=False,
                complete=incident is None,
                calls=2,
                incident=incident,
            )
            for record, arm in ((auto, "automatic"), (forced, "full")):
                record.order = order
                record.isolation_attestation = {
                    "status": "verified",
                    "plan_sha256": plan["plan_sha256"],
                    "arm_id": f"{task['id']}:{arm}:{order}",
                    "protocol": ISOLATION_PROTOCOL,
                    "backend": MACOS_BACKEND,
                    "policy_sha256": "a" * 64,
                    "backend_executable_sha256": "d" * 64,
                    "host_os_version": "test-macos",
                    "candidate_sha256": "b" * 64,
                    "evaluated_candidate_sha256": "b" * 64,
                    "generation_closed_before_evaluation": True,
                    "standalone_git": True,
                }
            runs.append(
                PairedRun(
                    task_id=str(task["id"]),
                    difficulty=str(task["category"]),
                    order=order,
                    automatic_record=auto,
                    forced_full_record=forced,
                )
            )

        analysis = analyze_results(config, runs, plan)

        assert analysis["paired_clean_coverage"]["simple"]["rate"] == 0.1
        assert analysis["paired_clean_coverage"]["medium"]["rate"] == 1.0
        assert analysis["formal_eligible"] is True
        assert analysis["gate_validity"]["completion_and_cost"] is False
        assert analysis["gate_validity"]["false_positive"] is True
        assert "paired-clean coverage below 90%" in analysis["invalid_reason"]

        for run in runs:
            if (
                run.difficulty == "simple"
                and int(run.task_id.split("-")[1]) < 54
            ):
                assert run.automatic_record is not None
                assert run.forced_full_record is not None
                run.automatic_record.incident_type = None
                run.forced_full_record.incident_type = None
        analysis = analyze_results(config, runs, plan)

        assert analysis["paired_clean_coverage"]["simple"]["rate"] == 0.9
        assert analysis["gate_validity"]["completion_and_cost"] is True

    def test_incident_only_batch_has_no_valid_gate_verdict(
        self, tmp_path: Path
    ) -> None:
        config = ExperimentConfig(
            suite_path=tmp_path / "suite.json",
            output_dir=tmp_path / "output",
            provider="openai",
            model="gpt-5.6-terra",
            reasoning_effort="medium",
            order_seed=42,
        )
        task = {"id": "incident", "category": "simple"}
        plan = _analysis_plan(config, [task])
        order = assign_orders_by_difficulty([task], config.order_seed)["incident"]
        run = PairedRun(
            task_id="incident",
            difficulty="simple",
            order=order,
            automatic_record=_agent_record(
                "incident",
                mode="automatic",
                mode_used="fastpath",
                fastpath_attempted=True,
                complete=False,
                calls=1,
                incident="environment",
            ),
            forced_full_record=_agent_record(
                "incident",
                mode="full",
                mode_used="fullagent",
                fastpath_attempted=False,
                complete=False,
                calls=1,
                incident="environment",
            ),
        )

        analysis = analyze_results(config, [run], plan)

        assert analysis["gated_verdict_valid"] is False
        assert analysis["gate_validity"] == {
            "completion_and_cost": False,
            "false_positive": False,
        }
        assert "not eligible for formal gates" in analysis["invalid_reason"]

    def test_verified_isolation_attestations_are_required_by_formal_plan(
        self, tmp_path: Path
    ) -> None:
        config = ExperimentConfig(
            suite_path=tmp_path / "suite.json",
            output_dir=tmp_path / "output",
            provider="openai",
            model="gpt-5.6-terra",
            reasoning_effort="medium",
            order_seed=42,
        )
        task = {"id": "isolated", "category": "simple"}
        orders = assign_orders_by_difficulty([task], config.order_seed)
        plan = _build_plan_receipt(
            config,
            [task],
            orders,
            suite_file_sha256="suite-file",
            sealed_manifest_sha256="test-seal",
            sealed_manifest_file_sha256="seal-file",
            seal_approved=True,
            requires_evaluator_isolation=True,
            isolation=_VERIFIED_ISOLATION,
        )
        auto = _agent_record(
            "isolated",
            mode="automatic",
            mode_used="fastpath",
            fastpath_attempted=True,
            complete=True,
            calls=1,
        )
        forced = _agent_record(
            "isolated",
            mode="full",
            mode_used="fullagent",
            fastpath_attempted=False,
            complete=True,
            calls=2,
        )
        order = orders["isolated"]
        for record, arm in ((auto, "automatic"), (forced, "full")):
            record.order = order
            record.isolation_attestation = {
                "status": "verified",
                "plan_sha256": plan["plan_sha256"],
                "arm_id": f"isolated:{arm}:{order}",
                "protocol": ISOLATION_PROTOCOL,
                "backend": MACOS_BACKEND,
                "policy_sha256": "a" * 64,
                "backend_executable_sha256": "d" * 64,
                "host_os_version": "test-macos",
                "candidate_sha256": "b" * 64,
                "evaluated_candidate_sha256": "b" * 64,
                "generation_closed_before_evaluation": True,
                "standalone_git": True,
            }
        run = PairedRun(
            task_id="isolated",
            difficulty="simple",
            order=order,
            automatic_record=auto,
            forced_full_record=forced,
        )
        _write_ready_preflight(config, [task], plan=plan)

        analysis = analyze_results(config, [run], plan)

        assert analysis["formal_eligible"] is False
        assert analysis["gate_validity"] == {
            "completion_and_cost": False,
            "false_positive": False,
        }
        assert analysis["receipt_contract_audit"]["is_valid"] is True

    def test_missing_automatic_isolation_attestation_invalidates_all_gates(
        self, tmp_path: Path
    ) -> None:
        config = ExperimentConfig(
            suite_path=tmp_path / "suite.json",
            output_dir=tmp_path / "output",
            provider="openai",
            model="gpt-5.6-terra",
            reasoning_effort="medium",
            order_seed=42,
        )
        task = {"id": "isolated", "category": "simple"}
        orders = assign_orders_by_difficulty([task], config.order_seed)
        plan = _build_plan_receipt(
            config,
            [task],
            orders,
            suite_file_sha256="suite-file",
            sealed_manifest_sha256="test-seal",
            sealed_manifest_file_sha256="seal-file",
            seal_approved=True,
            requires_evaluator_isolation=True,
            isolation=_VERIFIED_ISOLATION,
        )
        run = PairedRun(
            task_id="isolated",
            difficulty="simple",
            order=orders["isolated"],
            automatic_record=_agent_record(
                "isolated",
                mode="automatic",
                mode_used="fastpath",
                fastpath_attempted=True,
                complete=True,
                calls=1,
            ),
            forced_full_record=_agent_record(
                "isolated",
                mode="full",
                mode_used="fullagent",
                fastpath_attempted=False,
                complete=True,
                calls=2,
            ),
        )

        analysis = analyze_results(config, [run], plan)

        assert analysis["gate_validity"] == {
            "completion_and_cost": False,
            "false_positive": False,
        }
        assert analysis["receipt_contract_audit"]["automatic_errors"] == [
            "isolated: missing evaluator isolation attestation"
        ]

    def test_missing_plan_never_self_certifies_from_actual_results(
        self, tmp_path: Path
    ) -> None:
        config = ExperimentConfig(
            suite_path=tmp_path / "missing-suite.json",
            output_dir=tmp_path / "output",
            provider="openai",
            model="gpt-5.6-terra",
            reasoning_effort="medium",
            order_seed=42,
        )
        complete = PairedRun(
            task_id="task-a",
            difficulty="simple",
            order="AB",
            automatic_record=_agent_record(
                "task-a", mode="automatic", mode_used="fastpath",
                fastpath_attempted=True, complete=True, calls=1,
            ),
            forced_full_record=_agent_record(
                "task-a", mode="full", mode_used="fullagent",
                fastpath_attempted=False, complete=True, calls=2,
            ),
        )

        analysis = analyze_results(config, [complete])

        assert analysis["gated_verdict_valid"] is False
        assert analysis["plan_sha256"] is None
        assert "missing plan" in analysis["invalid_reason"]

    def test_incomplete_receipts_invalidate_all_gated_verdicts(
        self, tmp_path: Path
    ) -> None:
        config = ExperimentConfig(
            suite_path=tmp_path / "suite.json",
            output_dir=tmp_path / "output",
            provider="openai",
            model="gpt-5.6-terra",
            reasoning_effort="medium",
            order_seed=42,
            task_ids=("task-a", "task-b"),
        )
        one = PairedRun(
            task_id="task-a",
            difficulty="simple",
            order="AB",
            automatic_record=_agent_record(
                "task-a", mode="automatic", mode_used="fastpath",
                fastpath_attempted=True, complete=True, calls=2,
            ),
            forced_full_record=_agent_record(
                "task-a", mode="full", mode_used="fullagent",
                fastpath_attempted=False, complete=True, calls=4,
            ),
        )

        plan = _analysis_plan(
            config,
            [
                {"id": "task-a", "category": "simple"},
                {"id": "task-b", "category": "simple"},
            ],
        )
        analysis = analyze_results(config, [one], plan)

        assert analysis["batch_audit"]["is_complete"] is False
        assert analysis["gated_verdict_valid"] is False
        assert analysis["combined"]["completion"]["non_inferior"] is None
        assert analysis["combined"]["cost_savings"]["significantly_positive"] is None
        assert analysis["combined"]["false_positive"]["acceptable"] is None

    def test_duplicate_and_extra_receipts_invalidate_batch(self, tmp_path: Path) -> None:
        config = ExperimentConfig(
            suite_path=tmp_path / "suite.json",
            output_dir=tmp_path / "output",
            provider="openai",
            model="gpt-5.6-terra",
            reasoning_effort="medium",
            order_seed=42,
            task_ids=("task-a",),
        )
        runs = [
            PairedRun(task_id="task-a", difficulty="simple", order="AB"),
            PairedRun(task_id="task-a", difficulty="simple", order="BA"),
            PairedRun(task_id="extra", difficulty="medium", order="AB"),
        ]

        plan = _analysis_plan(
            config, [{"id": "task-a", "category": "simple"}]
        )
        audit = analyze_results(config, runs, plan)["batch_audit"]

        assert audit["is_complete"] is False
        assert audit["duplicate_ids"] == ["task-a"]
        assert audit["extra_ids"] == ["extra"]

    def test_missing_forced_arm_invalidates_paired_gates_but_keeps_gate3(
        self, tmp_path: Path
    ) -> None:
        config = ExperimentConfig(
            suite_path=tmp_path / "suite.json",
            output_dir=tmp_path / "output",
            provider="openai",
            model="gpt-5.6-terra",
            reasoning_effort="medium",
            order_seed=42,
        )
        task = {"id": "terminal", "category": "simple"}
        run = PairedRun(
            task_id="terminal",
            difficulty="simple",
            order="AB",
            automatic_record=_agent_record(
                "terminal",
                mode="automatic",
                mode_used="fastpath",
                fastpath_attempted=True,
                complete=True,
                calls=2,
            ),
            forced_full_error="provider timeout",
        )

        analysis = analyze_results(config, [run], _analysis_plan(config, [task]))

        assert analysis["gate_validity"] == {
            "completion_and_cost": False,
            "false_positive": False,
        }
        assert analysis["combined"]["false_positive"]["acceptable"] is None
        assert analysis["paired_arm_audit"]["missing_ids"] == [
            "terminal:forced_full"
        ]

    def test_missing_automatic_arm_invalidates_gate3_and_paired_gates(
        self, tmp_path: Path
    ) -> None:
        config = ExperimentConfig(
            suite_path=tmp_path / "suite.json",
            output_dir=tmp_path / "output",
            provider="openai",
            model="gpt-5.6-terra",
            reasoning_effort="medium",
            order_seed=42,
        )
        task = {"id": "missing-auto", "category": "simple"}
        run = PairedRun(
            task_id="missing-auto",
            difficulty="simple",
            order="BA",
            forced_full_record=_agent_record(
                "missing-auto",
                mode="full",
                mode_used="fullagent",
                fastpath_attempted=False,
                complete=True,
                calls=5,
            ),
            automatic_error="provider timeout",
        )

        analysis = analyze_results(config, [run], _analysis_plan(config, [task]))

        assert analysis["gate_validity"] == {
            "completion_and_cost": False,
            "false_positive": False,
        }
        assert analysis["automatic_arm_audit"]["missing_ids"] == [
            "missing-auto:automatic"
        ]

    def test_arm_seal_digest_mismatch_invalidates_formal_verdict(
        self, tmp_path: Path
    ) -> None:
        config = ExperimentConfig(
            suite_path=tmp_path / "suite.json",
            output_dir=tmp_path / "output",
            provider="openai",
            model="gpt-5.6-terra",
            reasoning_effort="medium",
            order_seed=42,
        )
        task = {"id": "task-a", "category": "simple"}
        orders = assign_orders_by_difficulty([task], config.order_seed)
        plan = _build_plan_receipt(
            config,
            [task],
            orders,
            suite_file_sha256="suite-file",
            sealed_manifest_sha256="expected-seal",
            sealed_manifest_file_sha256="seal-file",
        )
        auto = _agent_record(
            "task-a", mode="automatic", mode_used="fastpath",
            fastpath_attempted=True, complete=True, calls=1,
        )
        forced = _agent_record(
            "task-a", mode="full", mode_used="fullagent",
            fastpath_attempted=False, complete=True, calls=2,
        )
        auto.sealed_manifest_sha256 = "wrong-seal"
        forced.sealed_manifest_sha256 = "expected-seal"
        run = PairedRun(
            task_id="task-a",
            difficulty="simple",
            order=orders["task-a"],
            automatic_record=auto,
            forced_full_record=forced,
        )

        analysis = analyze_results(config, [run], plan)

        assert analysis["gated_verdict_valid"] is False
        assert analysis["gate_validity"]["false_positive"] is False
        assert analysis["receipt_contract_audit"]["automatic_errors"] == [
            "task-a: Automatic arm seal digest mismatch"
        ]

    def test_reports_terminal_direct_and_fallback_separately(self) -> None:
        runs = [
            PairedRun(
                task_id="terminal",
                difficulty="simple",
                order="AB",
                automatic_record=_agent_record(
                    "terminal", mode="automatic", mode_used="fastpath",
                    fastpath_attempted=True, complete=True, calls=2,
                ),
                forced_full_record=_agent_record(
                    "terminal", mode="full", mode_used="fullagent",
                    fastpath_attempted=False, complete=True, calls=4,
                ),
            ),
            PairedRun(
                task_id="direct",
                difficulty="simple",
                order="BA",
                automatic_record=_agent_record(
                    "direct", mode="automatic", mode_used="fullagent",
                    fastpath_attempted=False, complete=True, calls=5,
                ),
                forced_full_record=_agent_record(
                    "direct", mode="full", mode_used="fullagent",
                    fastpath_attempted=False, complete=True, calls=4,
                ),
            ),
            PairedRun(
                task_id="fallback",
                difficulty="simple",
                order="AB",
                automatic_record=_agent_record(
                    "fallback", mode="automatic", mode_used="fullagent",
                    fastpath_attempted=True, complete=False, calls=6,
                ),
                forced_full_record=_agent_record(
                    "fallback", mode="full", mode_used="fullagent",
                    fastpath_attempted=False, complete=True, calls=4,
                ),
            ),
        ]

        analysis = _analyze_stratum(runs)

        assert analysis["paths"] == {
            "terminal_fastpath": {"attempted": 1, "completed": 1},
            "direct_fullagent": {"attempted": 1, "completed": 1},
            "fallback_fullagent": {"attempted": 1, "completed": 0},
            "routing_errors": 0,
        }

    def test_gate3_uses_clean_automatic_terminals_without_complete_pair(self) -> None:
        clean_terminal = PairedRun(
            task_id="terminal",
            difficulty="simple",
            order="AB",
            automatic_record=_agent_record(
                "terminal", mode="automatic", mode_used="fastpath",
                fastpath_attempted=True, complete=False, calls=2,
            ),
        )
        incident_terminal = PairedRun(
            task_id="incident",
            difficulty="simple",
            order="BA",
            automatic_record=_agent_record(
                "incident", mode="automatic", mode_used="fastpath",
                fastpath_attempted=True, complete=False, calls=2,
                incident="provider",
            ),
        )

        analysis = _analyze_stratum([clean_terminal, incident_terminal])

        assert analysis["n_pairs"] == 0
        assert analysis["false_positive"]["terminal_attempts"] == 1
        assert analysis["false_positive"]["false_positives"] == 1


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

    def test_fixture_prep_failure_uses_real_suite_category(self, tmp_path: Path) -> None:
        config = ExperimentConfig(
            suite_path=Path("fake.json"), output_dir=tmp_path,
            provider="anthropic", model="fake-model",
            reasoning_effort="medium", order_seed=42,
        )
        task = {
            "id": "real-shape",
            "category": "medium",
            "repository_url": "unused",
            "base_commit": "unused",
        }

        with patch(
            "benchmarks.run_paired_experiment._fetch_fixture",
            side_effect=RuntimeError("network unreachable"),
        ):
            records = run_preflight_phase([task], config, MagicMock(), _FAKE_CONFIG)

        assert records[0].category == "medium"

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
