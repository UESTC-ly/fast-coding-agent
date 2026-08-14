"""Tests for the benchmark evaluator's failure attribution.

The evaluator's whole output is a behavioral rate, so it is only as trustworthy
as its ability to tell "the agent's fix was wrong" apart from "the measurement
apparatus broke". `RunRecord.incident_type` exists for exactly that split and
documents itself as "set when failure is NOT due to agent capability".

`_run_acceptance` defeated it: a `git apply` failure of the hidden test patch
was caught and returned as `passed=False`, indistinguishable from tests that
ran and failed. That happens whenever the agent edits a test file the hidden
patch also touches — which FastPath's prompt explicitly forbids, so the case
that most needs to be visible was the one being silently scored as incapacity.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from qqcode.memory.trace import TraceRecord, TraceStore
from qqcode.models.errors import StructuredOutputError
from qqcode.models.protocol import CostLedger
from qqcode.workspace.isolation import (
    ISOLATION_PROTOCOL,
    MACOS_BACKEND,
    IsolationUnavailableError,
    resolve_artifact_isolation,
)

_BENCH = Path(__file__).resolve().parent.parent / "benchmarks" / "qqcode_benchmark.py"


def _load_benchmark_module() -> Any:
    """Import the benchmark script, which lives outside the package."""
    spec = importlib.util.spec_from_file_location("qqcode_benchmark", _BENCH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["qqcode_benchmark"] = module
    spec.loader.exec_module(module)
    return module


bench = _load_benchmark_module()


class TestIsolatedRuntimeProvisioning:
    def test_stdlib_runtime_can_be_created_after_isolation_is_planned(
        self, tmp_path: Path
    ) -> None:
        task = {
            "fixture": {
                "runtime_key": "contract-suite-stdlib",
                "runtime_packages": [],
            }
        }

        python = bench._ensure_venv(
            task,
            tmp_path / "venvs",
            allow_create=False,
        )

        assert python.is_file()

    def test_dependency_runtime_still_requires_preprovisioning(
        self, tmp_path: Path
    ) -> None:
        task = {
            "fixture": {
                "runtime_key": "third-party-runtime",
                "runtime_packages": ["example-package==1.0"],
            }
        }

        with pytest.raises(RuntimeError, match="pre-provisioned runtime"):
            bench._ensure_venv(
                task,
                tmp_path / "venvs",
                allow_create=False,
            )


class TestBenchmarkEntryPointReceipts:
    def test_composed_suite_loads_manifests_without_copying_tasks(
        self, tmp_path: Path
    ) -> None:
        (tmp_path / "base.json").write_text(
            '{"tasks": [{"id": "base", "category": "simple"}]}'
        )
        (tmp_path / "extra.json").write_text(
            '{"tasks": [{"id": "extra", "category": "full_only"}]}'
        )
        suite = tmp_path / "suite.json"
        suite.write_text('{"task_files": ["base.json", "extra.json"]}')

        tasks, inputs, _lifecycles = bench._load_task_bundle(suite)

        assert [task["id"] for task in tasks] == ["base", "extra"]
        assert inputs == [
            suite.absolute(),
            (tmp_path / "base.json").absolute(),
            (tmp_path / "extra.json").absolute(),
        ]

    def test_composed_suite_applies_local_runtime_overrides(
        self, tmp_path: Path
    ) -> None:
        base = tmp_path / "base.json"
        base.write_text(
            '{"tasks": [{"id": "base", "category": "simple", '
            '"fixture": {"runtime_key": "shared", '
            '"runtime_packages": ["pytest==7.2.0"]}}]}'
        )
        suite = tmp_path / "suite.json"
        suite.write_text(
            '{"task_files": ["base.json"], "runtime_overrides": {'
            '"base": {"runtime_key": "local", '
            '"runtime_packages": ["pytest==7.2.0", "click==8.1.3"]}}}'
        )

        tasks, _inputs, _lifecycles = bench._load_task_bundle(suite)

        assert tasks[0]["category"] == "simple"
        assert tasks[0]["fixture"] == {
            "runtime_key": "local",
            "runtime_packages": ["pytest==7.2.0", "click==8.1.3"],
        }
        assert json.loads(base.read_text())["tasks"][0]["fixture"] == {
            "runtime_key": "shared",
            "runtime_packages": ["pytest==7.2.0"],
        }

    def test_composed_suite_rejects_runtime_override_for_unknown_task(
        self, tmp_path: Path
    ) -> None:
        (tmp_path / "base.json").write_text('{"tasks": [{"id": "base"}]}')
        suite = tmp_path / "suite.json"
        suite.write_text(
            '{"task_files": ["base.json"], '
            '"runtime_overrides": {"missing": {"runtime_key": "local"}}}'
        )

        with pytest.raises(ValueError, match="unknown runtime override ids"):
            bench._load_task_bundle(suite)

    def test_composed_suite_rejects_non_runtime_override_field(
        self, tmp_path: Path
    ) -> None:
        (tmp_path / "base.json").write_text(
            '{"tasks": [{"id": "base", "fixture": {}}]}'
        )
        suite = tmp_path / "suite.json"
        suite.write_text(
            '{"task_files": ["base.json"], '
            '"runtime_overrides": {"base": {"acceptance_command": ["true"]}}}'
        )

        with pytest.raises(ValueError, match="unsupported runtime override fields"):
            bench._load_task_bundle(suite)

    def test_composed_suite_replaces_task_without_mutating_shared_manifest(
        self, tmp_path: Path
    ) -> None:
        base = tmp_path / "base.json"
        base.write_text(
            json.dumps(
                {
                    "tasks": [
                        {
                            "id": "base",
                            "category": "simple",
                            "source_statement": "ambiguous behavior",
                            "acceptance_command": ["pytest", "whole_file.py"],
                            "fixture": {
                                "type": "swebench_lite",
                                "runtime_key": "shared",
                                "test_patch_sha256": "upstream-test-sha",
                            },
                        }
                    ]
                }
            )
        )
        original = base.read_bytes()
        local_patch = tmp_path / "semantic.patch"
        local_patch.write_text("semantic acceptance\n")
        suite = tmp_path / "suite.json"
        suite.write_text(
            json.dumps(
                {
                    "task_files": ["base.json"],
                    "runtime_overrides": {
                        "base": {"runtime_key": "local-runtime"}
                    },
                    "task_replacements": [
                        {
                            "source_task_id": "base",
                            "id": "base-repaired-v1",
                            "source_statement": "observable semantic behavior",
                            "acceptance_command": ["pytest", "focused::test"],
                            "fixture_overrides": {
                                "test_patch_file": "semantic.patch",
                                "upstream_test_patch_sha256": "upstream-test-sha",
                                "test_patch_sha256": hashlib.sha256(
                                    local_patch.read_bytes()
                                ).hexdigest(),
                            },
                        }
                    ],
                }
            )
        )

        tasks, inputs, _lifecycles = bench._load_task_bundle(suite)

        assert [task["id"] for task in tasks] == ["base-repaired-v1"]
        task = tasks[0]
        assert task["category"] == "simple"
        assert task["source_statement"] == "observable semantic behavior"
        assert task["acceptance_command"] == ["pytest", "focused::test"]
        assert task["fixture"]["runtime_key"] == "local-runtime"
        assert Path(task["fixture"]["test_patch_file"]) == local_patch.absolute()
        assert inputs == [suite.absolute(), base.absolute(), local_patch.absolute()]
        assert base.read_bytes() == original

    def test_task_replacement_cannot_reclassify_difficulty(
        self, tmp_path: Path
    ) -> None:
        (tmp_path / "base.json").write_text(
            '{"tasks": [{"id": "base", "category": "simple", "fixture": {}}]}'
        )
        suite = tmp_path / "suite.json"
        suite.write_text(
            json.dumps(
                {
                    "task_files": ["base.json"],
                    "task_replacements": [
                        {
                            "source_task_id": "base",
                            "id": "base-repaired-v1",
                            "category": "full_only",
                        }
                    ],
                }
            )
        )

        with pytest.raises(ValueError, match="unsupported task replacement fields"):
            bench._load_task_bundle(suite)

    @pytest.mark.parametrize(
        ("source_id", "replacement_id", "message"),
        [
            ("missing", "base-repaired-v1", "unknown replacement source task id"),
            ("base", "other", "duplicate replacement task id"),
        ],
    )
    def test_task_replacement_rejects_unknown_source_or_existing_id(
        self,
        tmp_path: Path,
        source_id: str,
        replacement_id: str,
        message: str,
    ) -> None:
        (tmp_path / "base.json").write_text(
            '{"tasks": [{"id": "base"}, {"id": "other"}]}'
        )
        suite = tmp_path / "suite.json"
        suite.write_text(
            json.dumps(
                {
                    "task_files": ["base.json"],
                    "task_replacements": [
                        {
                            "source_task_id": source_id,
                            "id": replacement_id,
                        }
                    ],
                }
            )
        )

        with pytest.raises(ValueError, match=message):
            bench._load_task_bundle(suite)

    def test_local_test_patch_cannot_escape_suite_directory(
        self, tmp_path: Path
    ) -> None:
        suite_dir = tmp_path / "suite"
        suite_dir.mkdir()
        (suite_dir / "base.json").write_text(
            '{"tasks": [{"id": "base", "category": "simple", "fixture": {}}]}'
        )
        outside_patch = tmp_path / "outside.patch"
        outside_patch.write_text("outside\n")
        suite = suite_dir / "suite.json"
        suite.write_text(
            json.dumps(
                {
                    "task_files": ["base.json"],
                    "task_replacements": [
                        {
                            "source_task_id": "base",
                            "id": "base-repaired-v1",
                            "fixture_overrides": {
                                "test_patch_file": "../outside.patch",
                                "upstream_test_patch_sha256": "upstream",
                                "test_patch_sha256": hashlib.sha256(
                                    outside_patch.read_bytes()
                                ).hexdigest(),
                            },
                        }
                    ],
                }
            )
        )

        with pytest.raises(ValueError, match="escapes manifest directory"):
            bench._load_task_bundle(suite)

    def test_local_test_patch_cannot_be_a_symlink(self, tmp_path: Path) -> None:
        patch = tmp_path / "semantic.patch"
        patch.write_text("semantic\n")
        link = tmp_path / "linked.patch"
        link.symlink_to(patch.name)
        (tmp_path / "base.json").write_text(
            '{"tasks": [{"id": "base", "fixture": {}}]}'
        )
        suite = tmp_path / "suite.json"
        suite.write_text(
            json.dumps(
                {
                    "task_files": ["base.json"],
                    "task_replacements": [
                        {
                            "source_task_id": "base",
                            "id": "base-repaired-v1",
                            "fixture_overrides": {
                                "test_patch_file": link.name,
                                "upstream_test_patch_sha256": "upstream",
                                "test_patch_sha256": hashlib.sha256(
                                    patch.read_bytes()
                                ).hexdigest(),
                            },
                        }
                    ],
                }
            )
        )

        with pytest.raises(ValueError, match="must not be a symlink"):
            bench._load_task_bundle(suite)

    def test_execute_requires_explicit_provider_and_model(self) -> None:
        with pytest.raises(SystemExit):
            bench._parse_args(["--execute"])
        with pytest.raises(SystemExit):
            bench._parse_args(["--execute", "--provider", "openai"])
        with pytest.raises(SystemExit):
            bench._parse_args(
                [
                    "--execute",
                    "--provider",
                    "openai",
                    "--model",
                    "model-x",
                ]
            )

        args = bench._parse_args(
            [
                "--execute",
                "--provider",
                "openai",
                "--model",
                "model-x",
                "--effort",
                "high",
            ]
        )

        assert args.provider == "openai"
        assert args.model == "model-x"
        assert args.effort == "high"

    def test_preflight_writes_complete_plan_runs_and_audit(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        tasks_file = tmp_path / "tasks.json"
        tasks_file.write_text(
            '{"tasks": [{"id": "alpha", "category": "simple", '
            '"fixture": {}}]}'
        )
        derivability = tmp_path / "derivability.json"
        derivability.write_text(
            '{"verdicts": {"alpha": {"verdict": "derivable"}}}'
        )
        monkeypatch.setattr(bench, "RESULTS_ROOT", tmp_path / "results")
        monkeypatch.setattr(bench, "REPO_CACHE_DIR", tmp_path / "repos")
        monkeypatch.setattr(bench, "VENV_CACHE_DIR", tmp_path / "venvs")
        monkeypatch.setattr(bench, "DERIVABILITY_PATH", derivability)
        monkeypatch.setattr(
            bench.Config,
            "from_env",
            lambda: SimpleNamespace(default_provider="openai"),
        )
        monkeypatch.setattr(
            bench,
            "_fetch_fixture",
            lambda *_args, **_kwargs: bench.FixtureMaterial("", "patch", "fix"),
        )
        monkeypatch.setattr(bench, "_ensure_venv", lambda *_args: Path(sys.executable))

        def fake_run_one(**_kwargs: Any) -> Any:
            record = _record()
            record.task_id = "alpha"
            record.order = "preflight"
            record.agent_success = False
            record.mode_used = ""
            record.finish_reason = ""
            record.tokens_total = 0
            record.fastpath_attempted = False
            record.fastpath_success = False
            record.behavioral_complete = True
            record.baseline_failed = True
            record.reference_passed = True
            record.preflight_ready = True
            return record

        monkeypatch.setattr(bench, "_run_one", fake_run_one)

        code = bench.main(
            ["--verify-fixtures", "--tasks-file", str(tasks_file)]
        )

        assert code == 0
        result_dir = next((tmp_path / "results").iterdir())
        plan = json.loads((result_dir / "plan.json").read_text())
        runs = json.loads((result_dir / "runs.json").read_text())
        audit = json.loads((result_dir / "audit.json").read_text())
        report = json.loads((result_dir / "report.json").read_text())
        assert plan["schedule"][0]["key"] == "alpha:automatic:preflight:1"
        assert runs["plan_sha256"] == bench.canonical_digest(plan)
        assert audit["status"] == "complete"
        assert report["fixture_preflight"] == {
            "attempted": 1,
            "baseline_failed": 1,
            "reference_passed": 1,
            "ready": 1,
            "not_ready": [],
        }

    def test_execute_aborts_before_model_run_when_fixture_is_not_ready(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        tasks_file = tmp_path / "tasks.json"
        tasks_file.write_text(
            '{"tasks": [{"id": "alpha", "category": "simple", '
            '"fixture": {}}]}'
        )
        derivability = tmp_path / "derivability.json"
        derivability.write_text(
            '{"verdicts": {"alpha": {"verdict": "derivable"}}}'
        )
        monkeypatch.setattr(bench, "RESULTS_ROOT", tmp_path / "results")
        monkeypatch.setattr(bench, "REPO_CACHE_DIR", tmp_path / "repos")
        monkeypatch.setattr(bench, "VENV_CACHE_DIR", tmp_path / "venvs")
        monkeypatch.setattr(bench, "DERIVABILITY_PATH", derivability)
        monkeypatch.setattr(
            bench.Config,
            "from_env",
            lambda: SimpleNamespace(default_provider="openai"),
        )
        monkeypatch.setattr(
            bench,
            "_fetch_fixture",
            lambda *_args, **_kwargs: bench.FixtureMaterial("", "patch", "fix"),
        )
        monkeypatch.setattr(bench, "_ensure_venv", lambda *_args: Path(sys.executable))
        model_runs: list[str] = []

        def fake_run_one(**kwargs: Any) -> Any:
            if kwargs["execute"]:
                model_runs.append(kwargs["task"]["id"])
                raise AssertionError("model run must be gated by preflight")
            record = bench._empty_run_record(
                kwargs["task"], "automatic", "preflight", 0
            )
            record.baseline_failed = True
            record.reference_passed = False
            record.preflight_ready = False
            record.incident_type = "fixture"
            record.error = "reference did not pass"
            return record

        monkeypatch.setattr(bench, "_run_one", fake_run_one)

        code = bench.main(
            [
                "--execute",
                "--provider",
                "openai",
                "--model",
                "model-x",
                "--effort",
                "medium",
                "--tasks-file",
                str(tasks_file),
            ]
        )

        assert code == 1
        assert model_runs == []
        result_dir = next((tmp_path / "results").iterdir())
        receipt = json.loads((result_dir / "fixture_preflight.json").read_text())
        assert receipt["summary"]["ready"] == 0
        assert receipt["summary"]["not_ready"][0]["task_id"] == "alpha"


class TestAgentExceptionAttribution:
    def test_typed_structured_output_error_is_a_provider_incident(self) -> None:
        exc = StructuredOutputError("contract violation at $.arbitrary")

        assert bench._classify_agent_exception(exc) == "provider"

    def test_plain_keyerror_is_not_classified_by_historical_field_text(self) -> None:
        assert bench._classify_agent_exception(KeyError("decision")) is None

    def test_report_surfaces_recovered_contract_violations(self) -> None:
        record = _record()
        record.structured_output_errors = 2

        report = bench._build_report([record], {})

        assert report["structured_output"] == {
            "errors": 2,
            "affected_runs": 1,
            "note": (
                "Schema-derived provider response violations. A recovered run remains "
                "in the task-completion denominator."
            ),
        }
        markdown = bench._markdown(report)
        assert "Contract violations: 2" in markdown
        assert "Affected runs: 1" in markdown


DIFF_AGAINST_TEST_FILE = """\
diff --git a/tests/test_thing.py b/tests/test_thing.py
--- a/tests/test_thing.py
+++ b/tests/test_thing.py
@@ -1,2 +1,3 @@
 def test_one():
-    assert compute() == 1
+    assert compute() == 2
+    assert compute() != 3
"""


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    """A workspace whose test file does NOT match the hidden patch's context."""
    root = tmp_path / "ws"
    (root / "tests").mkdir(parents=True)
    # The agent rewrote this file, so the hidden patch's context no longer applies.
    (root / "tests" / "test_thing.py").write_text(
        "def test_one():\n    assert compute() == 99  # agent edited this\n"
    )
    (root / "thing.py").write_text("def compute():\n    return 1\n")
    return root


def _task() -> dict[str, Any]:
    return {
        "id": "probe",
        "acceptance_command": ["{python}", "-m", "pytest", "-q"],
        "fixture": {},
    }


def _record() -> Any:
    """A RunRecord for an agent run that succeeded on its own terms."""
    return bench.RunRecord(
        task_id="probe", category="simple", mode="automatic", order="AB", cycle=1,
        agent_success=True, mode_used="fastpath", finish_reason="fastpath_ok",
        fastpath_attempted=True, fastpath_success=True, turns_used=0,
        tokens_total=800, tokens_routing=0, tokens_fastpath=800, tokens_fullagent=0,
        tokens_subagent=0,
        duration_ms=1.0, behavioral_complete=False, acceptance_output="",
    )


class TestTestPatchConflictErrorIsAnIncident:
    def test_conflict_is_reported_not_scored_as_failure(self, workspace: Path) -> None:
        """A hidden patch that will not apply must be attributable, not a verdict.

        The agent's fix may have been perfect; we cannot tell, because the
        measurement never ran. Folding this into `passed=False` inflates the
        apparent failure rate with apparatus faults.
        """
        result = bench._run_acceptance(
            _task(), workspace, DIFF_AGAINST_TEST_FILE, Path(sys.executable)
        )

        assert result.conflict, (
            "a test_patch that cannot be applied must be flagged as a conflict, "
            f"got {result!r}"
        )
        assert not result.passed

    def test_incident_type_is_set_for_a_conflict(self, workspace: Path) -> None:
        """The conflict must reach `RunRecord.incident_type`.

        Detecting it inside `_run_acceptance` is worthless if the caller still
        records the run as a clean behavioral failure — the rate is computed
        from `incident_type`, not from the returned value.
        """
        result = bench._run_acceptance(
            _task(), workspace, DIFF_AGAINST_TEST_FILE, Path(sys.executable)
        )
        record = _record()
        bench._apply_acceptance_result(record, result)

        assert record.incident_type == bench.INCIDENT_TEST_CONFLICT
        assert record.behavioral_complete is False

    def test_clean_failure_stays_a_verdict(self, tmp_path: Path) -> None:
        """A patch that applies and then fails tests is a real behavioral failure.

        This is the control: the fix must not reclassify genuine failures as
        incidents, which would hide real incapacity instead of real faults.
        """
        root = tmp_path / "ws"
        (root / "tests").mkdir(parents=True)
        (root / "tests" / "test_thing.py").write_text(
            "def test_one():\n    assert compute() == 1\n"
        )
        (root / "thing.py").write_text("def compute():\n    return 1\n")

        result = bench._run_acceptance(
            _task(), root, DIFF_AGAINST_TEST_FILE, Path(sys.executable)
        )
        assert not result.conflict, "an applicable patch must not be called a conflict"


class TestRunnerNeverStartedIsAnIncident:
    """A failure with no pytest output at all is apparatus, not incapacity.

    `--verify-fixtures` already screened this through `_harness_ran`, and
    `_apply_acceptance_result`'s docstring claims both call sites attribute
    identically. The execute path did not, so any fault that stopped pytest
    before it ran was charged to the agent.

    Measured cost on the 2026-08-07 batch: all four click-borrowed-pager-stdout
    runs recorded `agent_success=True` beside `No module named pytest` -- that
    fixture declares no `runtime_packages`, so acceptance ran in a venv with no
    pytest and could not pass under any patch -- and every one was filed as a
    clean behavioral failure. A load-dependent 180s acceptance timeout arrives
    the same way: the same fixture ran in 4s alone and timed out inside a
    five-fixture batch.
    """

    def _applied(self, output: str, *, passed: bool = False) -> Any:
        record = _record()
        bench._apply_acceptance_result(
            record,
            bench.AcceptanceOutcome(passed=passed, output=output, conflict=False),
        )
        return record

    def test_missing_interpreter_module_is_an_environment_incident(self) -> None:
        """The exact output the four click runs produced."""
        record = self._applied(
            "/path/to/benchmarks/.cache/venvs/default/bin/python: "
            "No module named pytest"
        )

        assert record.incident_type == "environment"
        assert record.behavioral_complete is False

    def test_acceptance_timeout_is_an_environment_incident(self) -> None:
        """What `_run_cmd` returns when a command exceeds `_ACCEPT_TIMEOUT`."""
        record = self._applied("[timed out after 180s]")

        assert record.incident_type == "environment"

    def test_tests_that_ran_and_failed_stay_the_agents_failure(self) -> None:
        """The control that stops this branch excusing real incapacity."""
        record = self._applied(
            "=================== FAILURES ===================\n"
            "FAILED tests/test_thing.py::test_one - assert 1 == 2\n"
            "1 failed, 2 passed in 0.4s"
        )

        assert record.incident_type is None, (
            "a real test failure must not be excused as infrastructure"
        )
        assert record.behavioral_complete is False

    def test_candidate_startup_regression_is_the_agents_failure(self) -> None:
        """A working baseline proves the candidate, not the environment, broke startup."""
        record = _record()
        bench._apply_acceptance_result(
            record,
            bench.AcceptanceOutcome(
                passed=False,
                output="src/pkg.py:12\n```\n^\nSyntaxError: invalid syntax",
            ),
            baseline_outcome=bench.AcceptanceOutcome(
                passed=False,
                output="FAILED tests/test_pkg.py::test_behavior\n1 failed in 0.2s",
            ),
        )

        assert record.incident_type is None
        assert record.behavioral_complete is False

    def test_a_failure_whose_traceback_names_an_exception_is_not_excused(self) -> None:
        """Why `_harness_ran` is a whitelist, not an exception-name blacklist.

        A test that fails *because* of FileNotFoundError is the agent's failure.
        Screening on exception names would mislabel it as apparatus.
        """
        record = self._applied(
            "E   FileNotFoundError: [Errno 2] No such file or directory: 'cfg'\n"
            "1 failed in 0.2s"
        )

        assert record.incident_type is None

    def test_a_passing_run_is_never_reclassified(self) -> None:
        """Only failures are screened.

        The screen is gated on failure, not on markers, and the difference is
        observable: `acceptance_command` is per-fixture and need not be pytest,
        so a successful run can legitimately print nothing pytest-shaped.
        Screening those would relabel a real pass as an apparatus fault.

        The output here is deliberately marker-free for that reason. With a
        pytest-shaped string the assertion holds either way -- mutation testing
        showed removing the `not outcome.passed` clause survived -- so the
        fixture, not the clause, was doing the work.
        """
        record = self._applied("acceptance: OK\n", passed=True)

        assert record.incident_type is None
        assert record.behavioral_complete is True, record.acceptance_output

    def test_a_conflict_still_wins_over_the_environment_branch(
        self, workspace: Path
    ) -> None:
        """The two classifications must not compete.

        A conflict is the more specific diagnosis and is checked first. This
        pins that ordering, because a conflict's output also lacks pytest
        markers and would otherwise be relabelled `environment`.
        """
        result = bench._run_acceptance(
            _task(), workspace, DIFF_AGAINST_TEST_FILE, Path(sys.executable)
        )
        record = _record()
        bench._apply_acceptance_result(record, result)

        assert record.incident_type == bench.INCIDENT_TEST_CONFLICT

    def test_environment_incidents_are_excluded_from_the_rate(self) -> None:
        """The consequence the classification exists for.

        `incident_type` drives the exclusion, so this pins the end-to-end
        effect: the four click rows leave the denominator instead of counting
        against the agent, which moved the measured full-arm rate from 4/9 to
        4/7 and the automatic arm from 6/8 to 6/6.
        """
        rows = [
            {"behavioral_complete": True, "incident_type": None},
            {"behavioral_complete": False, "incident_type": None},
            {"behavioral_complete": False, "incident_type": "environment"},
            {"behavioral_complete": False, "incident_type": bench.INCIDENT_TEST_CONFLICT},
        ]
        clean = [r for r in rows if r["incident_type"] is None]

        assert len(clean) == 2, "both incident rows must drop out of the denominator"


class TestFailedCandidateEvaluation:
    def test_max_turns_run_is_evaluated_in_its_candidate_shadow(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Acceptance must see a failed agent's patch before cleanup, not the base."""

        class Cache:
            def checkout(self, _url: str, _commit: str, dest: Path) -> None:
                dest.mkdir(parents=True)
                (dest / "answer.txt").write_text("baseline\n")

        def fake_run_qqcode(
            statement: str,
            workspace: Path,
            mode: str,
            config: Any,
            results_dir: Path,
            **kwargs: Any,
        ) -> tuple[Any, float]:
            del statement, mode, config, results_dir
            assert kwargs.get("max_turns") == 7
            candidate = workspace.parent / "agent-shadow"
            candidate.mkdir()
            (candidate / "answer.txt").write_text("fixed\n")
            on_candidate = kwargs.get("on_candidate")
            if on_candidate is not None:
                on_candidate(candidate)
            return SimpleNamespace(
                success=False,
                mode_used="fullagent",
                finish_reason="max_turns",
                turns_used=30,
                ledger=CostLedger(),
                error=None,
            ), 1.0

        def fake_acceptance(
            _task: dict[str, Any], workspace: Path, _patch: str, _python: Path
        ) -> Any:
            passed = (workspace / "answer.txt").read_text() == "fixed\n"
            return bench.AcceptanceOutcome(
                passed=passed,
                output="1 passed" if passed else "1 failed",
            )

        monkeypatch.setattr(bench, "_run_qqcode", fake_run_qqcode)
        monkeypatch.setattr(bench, "_run_acceptance", fake_acceptance)

        record = bench._run_one(
            task={
                "id": "candidate-shadow",
                "category": "simple",
                "repository_url": "unused",
                "base_commit": "unused",
                "fixture": {},
            },
            fixture=bench.FixtureMaterial(
                test_patch="", source_patch="", agent_statement="fix answer"
            ),
            mode_label="full",
            order="AB",
            cycle=1,
            cache=Cache(),
            venv_python=Path(sys.executable),
            run_dir=tmp_path / "run",
            config=object(),
            execute=True,
            max_turns=7,
        )

        assert record.finish_reason == "max_turns"
        assert record.agent_success is False
        assert record.behavioral_complete is True, record.acceptance_output

    def test_run_one_compares_marker_free_candidate_failure_with_baseline(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class Cache:
            def checkout(self, _url: str, _commit: str, dest: Path) -> None:
                dest.mkdir(parents=True)
                (dest / "answer.txt").write_text("baseline\n")

        def fake_run_qqcode(
            statement: str,
            workspace: Path,
            mode: str,
            config: Any,
            results_dir: Path,
            **kwargs: Any,
        ) -> tuple[Any, float]:
            del statement, mode, config, results_dir
            candidate = workspace.parent / "agent-shadow"
            candidate.mkdir()
            (candidate / "answer.txt").write_text("```\n")
            kwargs["on_candidate"](candidate)
            return SimpleNamespace(
                success=True,
                mode_used="fastpath",
                finish_reason="fastpath_ok",
                turns_used=0,
                ledger=CostLedger(),
                error=None,
                command_isolation_verified=True,
                standalone_git_verified=True,
            ), 1.0

        seen: list[Path] = []

        def fake_acceptance(
            _task: dict[str, Any], workspace: Path, _patch: str, _python: Path
        ) -> Any:
            seen.append(workspace)
            if (workspace / "answer.txt").read_text() == "```\n":
                return bench.AcceptanceOutcome(
                    passed=False, output="SyntaxError: invalid syntax"
                )
            return bench.AcceptanceOutcome(
                passed=False,
                output="FAILED tests/test_answer.py::test_answer\n1 failed in 0.1s",
            )

        monkeypatch.setattr(bench, "_run_qqcode", fake_run_qqcode)
        monkeypatch.setattr(bench, "_run_acceptance", fake_acceptance)

        record = bench._run_one(
            task={
                "id": "startup-regression",
                "category": "simple",
                "repository_url": "unused",
                "base_commit": "unused",
                "fixture": {},
            },
            fixture=bench.FixtureMaterial(
                test_patch="", source_patch="", agent_statement="fix answer"
            ),
            mode_label="automatic",
            order="AB",
            cycle=1,
            cache=Cache(),
            venv_python=Path(sys.executable),
            run_dir=tmp_path / "run",
            config=object(),
            execute=True,
        )

        assert len(seen) == 2
        assert record.behavioral_complete is False
        assert record.incident_type is None


class TestIsolatedEvaluatorTiming:
    def test_preflight_receipt_binds_plan_and_isolation(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class Cache:
            def checkout(self, _url: str, _commit: str, dest: Path) -> None:
                dest.mkdir(parents=True)
                (dest / "app.py").write_text("VALUE = 1\n")

        isolation = MagicMock(spec=bench.ArtifactCommandIsolation)
        isolation.verified = True
        isolation.protocol = ISOLATION_PROTOCOL
        isolation.backend = MACOS_BACKEND
        isolation.policy_sha256 = "a" * 64
        isolation.assert_quiescent.return_value = True
        isolation.receipt.return_value = {
            "backend_executable_sha256": "d" * 64,
            "host_os_version": "test-macos",
        }
        monkeypatch.setattr(
            bench,
            "_verify_fixture",
            lambda *_args: bench.FixtureVerification(
                baseline_failed=True,
                reference_passed=True,
                ready=True,
                baseline_output="failed",
                reference_output="passed",
            ),
        )

        record = bench._run_one(
            task={
                "id": "preflight-isolated",
                "category": "simple",
                "repository_url": "unused",
                "base_commit": "unused",
                "fixture": {},
            },
            fixture=bench.FixtureMaterial(
                test_patch="hidden",
                source_patch="reference",
                agent_statement="fix",
            ),
            mode_label="preflight",
            order="preflight",
            cycle=0,
            cache=Cache(),
            venv_python=Path(sys.executable),
            run_dir=tmp_path / "preflight",
            config=object(),
            execute=False,
            sealed_manifest_sha256="seal",
            command_isolation=isolation,
            isolation_plan_sha256="e" * 64,
        )

        assert record.preflight_plan_sha256 == "e" * 64
        assert record.isolation_attestation == {
            "status": "preflight_verified",
            "plan_sha256": "e" * 64,
            "task_id": "preflight-isolated",
            "protocol": ISOLATION_PROTOCOL,
            "backend": MACOS_BACKEND,
            "policy_sha256": "a" * 64,
            "backend_executable_sha256": "d" * 64,
            "host_os_version": "test-macos",
            "commands_quiescent": True,
        }

    def test_candidate_freeze_rejects_special_files(self, tmp_path: Path) -> None:
        root = tmp_path / "candidate"
        root.mkdir()
        (root / "app.py").write_text("VALUE = 1\n")
        fifo = root / "agent-fifo"
        fifo.touch()
        fifo.unlink()
        os.mkfifo(fifo)

        with pytest.raises(RuntimeError, match="unsupported special file"):
            bench._candidate_tree_sha256(root)

    @pytest.mark.skipif(sys.platform != "darwin", reason="macOS Seatbelt backend")
    def test_forkless_generation_to_hidden_acceptance_e2e(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class Cache:
            def checkout(self, _url: str, _commit: str, dest: Path) -> None:
                dest.mkdir(parents=True)
                (dest / "app.py").write_text("def value():\n    return 1\n")

        def fake_run_qqcode(
            statement: str,
            workspace: Path,
            mode: str,
            config: Any,
            results_dir: Path,
            **kwargs: Any,
        ) -> tuple[Any, float]:
            del statement, mode, config, results_dir
            candidate = workspace.parent / "agent-shadow"
            candidate.mkdir()
            (candidate / "app.py").write_text("def value():\n    return 2\n")
            kwargs["on_candidate"](candidate)
            return SimpleNamespace(
                success=True,
                mode_used="fastpath",
                finish_reason="fastpath_ok",
                turns_used=0,
                ledger=CostLedger(),
                error=None,
                command_isolation_verified=True,
                standalone_git_verified=True,
            ), 1.0

        output = tmp_path / "output"
        hidden_artifact = tmp_path / "hidden.patch"
        hidden_patch = (
            "diff --git a/test_hidden.py b/test_hidden.py\n"
            "new file mode 100644\n"
            "--- /dev/null\n"
            "+++ b/test_hidden.py\n"
            "@@ -0,0 +1,6 @@\n"
            "+import unittest\n"
            "+import app\n"
            "+class HiddenTest(unittest.TestCase):\n"
            "+    def test_value(self):\n"
            "+        self.assertEqual(app.value(), 2)\n"
            "+\n"
        )
        hidden_artifact.write_text(hidden_patch)
        try:
            isolation = resolve_artifact_isolation(
                output_root=output,
                protected_paths=(hidden_artifact,),
                runtime_roots=(
                    Path(os.path.realpath(sys.executable)).parent.parent,
                ),
            )
        except IsolationUnavailableError as exc:
            pytest.skip(
                f"Seatbelt capability unavailable in this host context: {exc}"
            )
        monkeypatch.setattr(bench, "_run_qqcode", fake_run_qqcode)

        record = bench._run_one(
            task={
                "id": "isolated-e2e",
                "category": "simple",
                "repository_url": "unused",
                "base_commit": "unused",
                "acceptance_command": [
                    "{python}",
                    "-B",
                    "-m",
                    "unittest",
                    "-q",
                    "test_hidden.py",
                ],
                "fixture": {},
            },
            fixture=bench.FixtureMaterial(
                test_patch=hidden_patch,
                source_patch="",
                agent_statement="make value return two",
            ),
            mode_label="automatic",
            order="AB",
            cycle=1,
            cache=Cache(),
            venv_python=Path(os.path.realpath(sys.executable)),
            run_dir=output / "run",
            config=object(),
            execute=True,
            command_isolation=isolation,
            isolation_plan_sha256="e" * 64,
        )

        assert record.behavioral_complete is True, record.acceptance_output
        assert "OK" in record.acceptance_output
        assert record.isolation_attestation["candidate_sha256"] == (
            record.isolation_attestation["evaluated_candidate_sha256"]
        )

    @pytest.mark.skipif(sys.platform != "darwin", reason="macOS Seatbelt backend")
    def test_hidden_evaluation_starts_after_generation_returns(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class Cache:
            def checkout(self, _url: str, _commit: str, dest: Path) -> None:
                dest.mkdir(parents=True)
                (dest / "answer.txt").write_text("baseline\n")

        timeline: list[str] = []

        def fake_run_qqcode(
            statement: str,
            workspace: Path,
            mode: str,
            config: Any,
            results_dir: Path,
            **kwargs: Any,
        ) -> tuple[Any, float]:
            del statement, mode, config, results_dir
            candidate = workspace.parent / "agent-shadow"
            candidate.mkdir()
            (candidate / "answer.txt").write_text("fixed\n")
            kwargs["on_candidate"](candidate)
            assert timeline == []
            timeline.append("generation-returned")
            return SimpleNamespace(
                success=True,
                mode_used="fastpath",
                finish_reason="fastpath_ok",
                turns_used=0,
                ledger=CostLedger(),
                error=None,
                command_isolation_verified=True,
                standalone_git_verified=True,
            ), 1.0

        def fake_acceptance(
            _task: dict[str, Any],
            candidate: Path,
            _patch: str,
            _python: Path,
            _isolation: Any,
        ) -> Any:
            assert timeline == ["generation-returned"]
            assert candidate.name == "frozen_candidate"
            assert (candidate / "answer.txt").read_text() == "fixed\n"
            timeline.append("hidden-evaluated")
            return bench.AcceptanceOutcome(passed=True, output="1 passed")

        isolation = MagicMock(spec=bench.ArtifactCommandIsolation)
        isolation.verified = True
        isolation.protocol = ISOLATION_PROTOCOL
        isolation.backend = MACOS_BACKEND
        isolation.policy_sha256 = "a" * 64
        isolation.assert_quiescent.return_value = True
        isolation.receipt.return_value = {
            "backend_executable_sha256": "d" * 64,
            "host_os_version": "test-macos",
        }
        monkeypatch.setattr(bench, "_run_qqcode", fake_run_qqcode)
        monkeypatch.setattr(bench, "_run_acceptance", fake_acceptance)

        record = bench._run_one(
            task={
                "id": "isolated-task",
                "category": "simple",
                "repository_url": "unused",
                "base_commit": "unused",
                "fixture": {},
            },
            fixture=bench.FixtureMaterial(
                test_patch="hidden", source_patch="", agent_statement="fix answer"
            ),
            mode_label="automatic",
            order="AB",
            cycle=1,
            cache=Cache(),
            venv_python=Path(sys.executable),
            run_dir=tmp_path / "run",
            config=object(),
            execute=True,
            command_isolation=isolation,
            isolation_plan_sha256="c" * 64,
        )

        assert timeline == ["generation-returned", "hidden-evaluated"]
        assert record.behavioral_complete is True
        assert record.isolation_attestation["status"] == "verified"
        assert record.isolation_attestation["plan_sha256"] == "c" * 64
        assert record.isolation_attestation["arm_id"] == (
            "isolated-task:automatic:AB"
        )
        assert len(record.isolation_attestation["candidate_sha256"]) == 64
        assert record.isolation_attestation["evaluated_candidate_sha256"] == (
            record.isolation_attestation["candidate_sha256"]
        )
        assert record.isolation_attestation["standalone_git"] is True
        assert record.isolation_attestation[
            "generation_closed_before_evaluation"
        ] is True


class TestCandidateObserverTiming:
    def test_run_duration_excludes_candidate_evaluation(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        result = SimpleNamespace(success=True)

        def fake_run_task(**kwargs: Any) -> Any:
            assert kwargs["command_env"] == {"PATH": "/task/runtime/bin"}
            kwargs["on_candidate"](tmp_path)
            return result

        clock = iter((0.0, 1.0, 3.0, 10.0))
        monkeypatch.setattr(bench, "run_task", fake_run_task)
        monkeypatch.setattr(bench.time, "monotonic", lambda: next(clock))

        got, duration_ms = bench._run_qqcode(
            statement="fix it",
            workspace=tmp_path,
            mode="full",
            config=object(),
            results_dir=tmp_path,
            on_candidate=lambda _candidate: None,
            command_env={"PATH": "/task/runtime/bin"},
        )

        assert got is result
        assert duration_ms == 8_000

    def test_run_one_binds_agent_commands_to_the_task_runtime(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class Cache:
            def checkout(self, _url: str, _commit: str, dest: Path) -> None:
                dest.mkdir(parents=True)
                (dest / "app.py").write_text("VALUE = 1\n")

        captured: dict[str, str] = {}

        def fake_run_qqcode(
            statement: str,
            workspace: Path,
            mode: str,
            config: Any,
            results_dir: Path,
            **kwargs: Any,
        ) -> tuple[Any, float]:
            del statement, mode, config, results_dir
            captured.update(kwargs["command_env"])
            kwargs["on_candidate"](workspace)
            return SimpleNamespace(
                success=True,
                mode_used="fullagent",
                finish_reason="explicit",
                turns_used=1,
                ledger=CostLedger(),
                error=None,
            ), 1.0

        monkeypatch.setattr(bench, "_run_qqcode", fake_run_qqcode)
        monkeypatch.setattr(
            bench,
            "_run_acceptance",
            lambda *_args: bench.AcceptanceOutcome(passed=True, output="1 passed"),
        )
        runtime_python = tmp_path / "venvs" / "task-runtime" / "bin" / "python"

        record = bench._run_one(
            task={
                "id": "runtime-bound-agent",
                "category": "simple",
                "repository_url": "unused",
                "base_commit": "unused",
                "fixture": {
                    "runtime_environment": {"TASK_SETTING": "enabled"},
                },
            },
            fixture=bench.FixtureMaterial(
                test_patch="", source_patch="", agent_statement="fix app"
            ),
            mode_label="full",
            order="AB",
            cycle=1,
            cache=Cache(),
            venv_python=runtime_python,
            run_dir=tmp_path / "run",
            config=object(),
            execute=True,
        )

        assert record.behavioral_complete is True
        assert captured["PATH"].split(os.pathsep)[0] == str(runtime_python.parent)
        assert captured["TASK_SETTING"] == "enabled"
        assert captured["PYTHONDONTWRITEBYTECODE"] == "1"


class TestFocusedScheduling:
    def test_automatic_mode_schedules_only_the_two_crossover_orders(self) -> None:
        task = {"id": "simple", "category": "simple"}

        schedule = bench._schedule([task], cycles=2, mode="automatic")

        assert [(mode, order, cycle) for _, mode, order, cycle in schedule] == [
            ("automatic", "AB", 1),
            ("automatic", "BA", 1),
            ("automatic", "AB", 2),
            ("automatic", "BA", 2),
        ]

    def test_full_mode_schedules_no_automatic_runs(self) -> None:
        task = {"id": "simple", "category": "simple"}

        schedule = bench._schedule([task], cycles=1, mode="full")

        assert [(mode, order) for _, mode, order, _ in schedule] == [
            ("full", "AB"),
            ("full", "BA"),
        ]

    def test_report_separates_difficulty_path_and_completion(self) -> None:
        fastpath = _record()
        fastpath.task_id = "simple-fastpath"
        fastpath.behavioral_complete = True

        direct_full = _record()
        direct_full.task_id = "simple-direct-full"
        direct_full.mode_used = "fullagent"
        direct_full.finish_reason = "explicit"
        direct_full.fastpath_attempted = False
        direct_full.fastpath_success = False
        direct_full.behavioral_complete = True

        fallback = _record()
        fallback.task_id = "simple-fallback"
        fallback.mode_used = "fullagent"
        fallback.finish_reason = "explicit"
        fallback.fastpath_attempted = True
        fallback.fastpath_success = False
        fallback.behavioral_complete = False

        routing_error = _record()
        routing_error.task_id = "medium-error"
        routing_error.category = "medium"
        routing_error.mode_used = "error"
        routing_error.finish_reason = ""
        routing_error.agent_success = False
        routing_error.fastpath_attempted = False
        routing_error.fastpath_success = False
        routing_error.behavioral_complete = False

        forced_full = _record()
        forced_full.task_id = "complex-full"
        forced_full.category = "full_only"
        forced_full.mode = "full"
        forced_full.mode_used = "fullagent"
        forced_full.finish_reason = "explicit"
        forced_full.fastpath_attempted = False
        forced_full.fastpath_success = False
        forced_full.behavioral_complete = True

        report = bench._build_report(
            [fastpath, direct_full, fallback, routing_error, forced_full], {}
        )
        assert report["fastpath"] == {
            "attempted": 2,
            "completed": 1,
            "terminal": 1,
            "direct_fullagent": 1,
            "upgrades": 1,
            "routing_errors": 1,
            "success_rate": 0.5,
        }
        by_difficulty = report["routing_by_difficulty"]

        simple = by_difficulty["simple"]
        assert simple["automatic_attempted"] == 3
        assert simple["fastpath_hits"] == 1
        assert simple["direct_fullagent"] == 1
        assert simple["fallback_fullagent"] == 1
        assert simple["completed"] == 2
        assert simple["completion_rate_all"] == pytest.approx(2 / 3)
        assert simple["completed_by_path"] == {
            "fastpath": 1,
            "direct_fullagent": 1,
            "fallback_fullagent": 0,
        }

        medium = by_difficulty["medium"]
        assert medium["routing_errors"] == 1
        assert medium["completed"] == 0

        complex_row = by_difficulty["complex"]
        assert complex_row["automatic_attempted"] == 0
        assert complex_row["fastpath_hit_rate"] is None
        assert complex_row["forced_full_attempted"] == 1
        assert complex_row["forced_full_completed"] == 1

        markdown = bench._markdown(report)
        assert "| simple | 3 | 1/1 | 1/1 | 0/1 | 0 | 0 | 2 | 0.667 | n/a |" in markdown
        assert "| complex | 0 | n/a | 0/0 | 0/0 | 0 | 0 | 0 | n/a | 1/1 |" in markdown

    def test_fastpath_completed_requires_behavioral_acceptance(self) -> None:
        false_positive = _record()
        false_positive.behavioral_complete = False

        summary = bench._build_report([false_positive], {})["fastpath"]

        assert summary["attempted"] == 1
        assert summary["terminal"] == 1
        assert summary["completed"] == 0
        assert summary["success_rate"] == 0.0

    def test_difficulty_report_separates_all_clean_and_measurable_cohorts(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        completed = _record()
        completed.task_id = "derivable-complete"
        completed.behavioral_complete = True

        excluded = _record()
        excluded.task_id = "not-derivable"
        excluded.mode_used = "fullagent"
        excluded.fastpath_attempted = False
        excluded.fastpath_success = False

        incident = _record()
        incident.task_id = "derivable-incident"
        incident.mode_used = "error"
        incident.fastpath_attempted = False
        incident.fastpath_success = False
        incident.incident_type = "provider"

        monkeypatch.setattr(
            bench,
            "load_derivability",
            lambda _path=None: {
                "derivable-complete": "derivable",
                "not-derivable": "not_derivable",
                "derivable-incident": "derivable",
            },
        )

        row = bench._build_report([completed, excluded, incident], {})[
            "routing_by_difficulty"
        ]["simple"]

        assert row["cohorts"]["all"]["automatic_attempted"] == 3
        assert row["cohorts"]["clean"]["automatic_attempted"] == 2
        assert row["cohorts"]["measurable"]["automatic_attempted"] == 1
        assert row["cohorts"]["measurable"]["completed"] == 1
        assert row["cohorts"]["measurable"]["completed_by_path"] == {
            "fastpath": 1,
            "direct_fullagent": 0,
            "fallback_fullagent": 0,
        }
        assert (
            "| simple | 1 | 1 | 1.000 | 1/1 | 0/0 | 0/0 | 1/1 | n/a |"
            in bench._markdown(
                bench._build_report([completed, excluded, incident], {})
            )
        )


class TestTwoSidedFixturePreflight:
    SOURCE_PATCH = """\
diff --git a/answer.txt b/answer.txt
--- a/answer.txt
+++ b/answer.txt
@@ -1 +1 @@
-baseline
+fixed
"""

    @staticmethod
    def _task() -> dict[str, Any]:
        return {"id": "fixture-probe", "fixture": {}}

    def test_ready_requires_baseline_failure_and_reference_pass(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        (workspace / "answer.txt").write_text("baseline\n")

        def fake_acceptance(
            _task: dict[str, Any], candidate: Path, _patch: str, _python: Path
        ) -> Any:
            if (candidate / "answer.txt").read_text() == "fixed\n":
                return bench.AcceptanceOutcome(passed=True, output="1 passed")
            return bench.AcceptanceOutcome(
                passed=False,
                output="FAILED tests/test_answer.py::test_answer\n1 failed",
            )

        monkeypatch.setattr(bench, "_run_acceptance", fake_acceptance)
        fixture = bench.FixtureMaterial(
            test_patch="",
            source_patch=self.SOURCE_PATCH,
            agent_statement="fix answer",
        )

        got = bench._verify_fixture(
            self._task(), workspace, fixture, Path(sys.executable)
        )

        assert got.baseline_failed is True
        assert got.reference_passed is True
        assert got.ready is True
        assert got.incident_type is None

    def test_reference_failure_blocks_fixture_even_when_baseline_fails(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        (workspace / "answer.txt").write_text("baseline\n")
        monkeypatch.setattr(
            bench,
            "_run_acceptance",
            lambda *_args, **_kwargs: bench.AcceptanceOutcome(
                passed=False,
                output="FAILED tests/test_answer.py::test_answer\n1 failed",
            ),
        )
        fixture = bench.FixtureMaterial(
            test_patch="",
            source_patch=self.SOURCE_PATCH,
            agent_statement="fix answer",
        )

        got = bench._verify_fixture(
            self._task(), workspace, fixture, Path(sys.executable)
        )

        assert got.baseline_failed is True
        assert got.reference_passed is False
        assert got.ready is False
        assert got.incident_type == "fixture"


class TestUpstreamReferencePatch:
    def test_reference_source_patch_excludes_hidden_test_changes(
        self, tmp_path: Path
    ) -> None:
        repo = tmp_path / "repo"
        (repo / "src").mkdir(parents=True)
        (repo / "tests").mkdir()
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess.run(
            ["git", "config", "user.name", "Benchmark Test"], cwd=repo, check=True
        )
        subprocess.run(
            ["git", "config", "user.email", "benchmark@example.invalid"],
            cwd=repo,
            check=True,
        )
        (repo / "src" / "code.py").write_text("VALUE = 1\n")
        (repo / "tests" / "test_code.py").write_text("assert VALUE == 1\n")
        subprocess.run(["git", "add", "."], cwd=repo, check=True)
        subprocess.run(["git", "commit", "-qm", "base"], cwd=repo, check=True)
        base = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        (repo / "src" / "code.py").write_text("VALUE = 2\n")
        (repo / "tests" / "test_code.py").write_text("assert VALUE == 2\n")
        subprocess.run(["git", "add", "."], cwd=repo, check=True)
        subprocess.run(["git", "commit", "-qm", "fix"], cwd=repo, check=True)
        fix = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

        def diff(*paths: str) -> str:
            return subprocess.run(
                ["git", "diff", "--binary", base, fix, "--", *paths],
                cwd=repo,
                check=True,
                capture_output=True,
                text=True,
            ).stdout

        task = {
            "id": "upstream",
            "repository_url": "unused",
            "base_commit": base,
            "allowed_paths": ["src/code.py"],
            "source_statement": "change value",
            "fixture": {
                "type": "upstream_commit",
                "fix_commit": fix,
                "test_paths": ["tests/test_code.py"],
                "source_patch_sha256": bench._sha256(diff()),
                "test_patch_sha256": bench._sha256(diff("tests/test_code.py")),
            },
        }

        material = bench._fetch_upstream_commit(
            task, SimpleNamespace(ensure=lambda *_args: repo)
        )

        assert "src/code.py" in material.source_patch
        assert "tests/test_code.py" not in material.source_patch
        assert "tests/test_code.py" in material.test_patch


class TestLocalSWEbenchTestPatch:
    class _Response:
        def __init__(self, payload: dict[str, object]) -> None:
            self._payload = payload

        def __enter__(self) -> TestLocalSWEbenchTestPatch._Response:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def read(self) -> bytes:
            return json.dumps(self._payload).encode()

    def test_fetch_verifies_upstream_provenance_and_uses_local_semantic_patch(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        source_patch = "source patch\n"
        upstream_test_patch = "upstream literal assertion\n"
        local_test_patch = "local semantic assertion\n"
        patch_file = tmp_path / "semantic.patch"
        patch_file.write_text(local_test_patch)
        payload = {
            "rows": [
                {
                    "row": {
                        "patch": source_patch,
                        "test_patch": upstream_test_patch,
                        "problem_statement": "upstream statement",
                    }
                }
            ]
        }
        monkeypatch.setattr(
            bench.urllib.request,
            "urlopen",
            lambda *_args, **_kwargs: self._Response(payload),
        )
        task = {
            "id": "semantic-task",
            "source_statement": "semantic behavior",
            "fixture": {
                "dataset_id": "dataset",
                "config": "default",
                "split": "test",
                "row_index": 1,
                "revision": "pinned",
                "source_patch_sha256": bench._sha256(source_patch),
                "upstream_test_patch_sha256": bench._sha256(upstream_test_patch),
                "test_patch_file": str(patch_file),
                "test_patch_sha256": bench._sha256(local_test_patch),
            },
        }

        material = bench._fetch_swebench(task)

        assert material.source_patch == source_patch
        assert material.test_patch == local_test_patch
        assert material.agent_statement == "semantic behavior"

    def test_fetch_rejects_drift_in_pinned_upstream_test_patch(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        patch_file = tmp_path / "semantic.patch"
        patch_file.write_text("local\n")
        payload = {
            "rows": [
                {
                    "row": {
                        "patch": "source\n",
                        "test_patch": "changed upstream\n",
                    }
                }
            ]
        }
        monkeypatch.setattr(
            bench.urllib.request,
            "urlopen",
            lambda *_args, **_kwargs: self._Response(payload),
        )
        task = {
            "id": "semantic-task",
            "source_statement": "semantic behavior",
            "fixture": {
                "dataset_id": "dataset",
                "config": "default",
                "split": "test",
                "row_index": 1,
                "revision": "pinned",
                "source_patch_sha256": bench._sha256("source\n"),
                "upstream_test_patch_sha256": bench._sha256("expected upstream\n"),
                "test_patch_file": str(patch_file),
                "test_patch_sha256": bench._sha256("local\n"),
            },
        }

        with pytest.raises(RuntimeError, match="upstream test patch digest mismatch"):
            bench._fetch_swebench(task)

    def test_fetch_rejects_drift_in_local_test_patch(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        patch_file = tmp_path / "semantic.patch"
        patch_file.write_text("changed local\n")
        payload = {
            "rows": [
                {"row": {"patch": "source\n", "test_patch": "upstream\n"}}
            ]
        }
        monkeypatch.setattr(
            bench.urllib.request,
            "urlopen",
            lambda *_args, **_kwargs: self._Response(payload),
        )
        task = {
            "id": "semantic-task",
            "source_statement": "semantic behavior",
            "fixture": {
                "dataset_id": "dataset",
                "config": "default",
                "split": "test",
                "row_index": 1,
                "revision": "pinned",
                "source_patch_sha256": bench._sha256("source\n"),
                "upstream_test_patch_sha256": bench._sha256("upstream\n"),
                "test_patch_file": str(patch_file),
                "test_patch_sha256": bench._sha256("expected local\n"),
            },
        }

        with pytest.raises(RuntimeError, match="local test patch digest mismatch"):
            bench._fetch_swebench(task)


class TestLocalArtifactFixture:
    def test_loads_external_source_and_hidden_test_patches(
        self, tmp_path: Path
    ) -> None:
        source_patch = "external source patch\n"
        test_patch = "external hidden test patch\n"
        source_file = tmp_path / "source.patch"
        test_file = tmp_path / "hidden.patch"
        source_file.write_text(source_patch)
        test_file.write_text(test_patch)
        task = {
            "id": "local-artifact",
            "source_statement": "change the documented behavior",
            "fixture": {
                "type": "local_artifact",
                "source_patch_file": str(source_file),
                "test_patch_file": str(test_file),
                "source_patch_sha256": bench._sha256(source_patch),
                "test_patch_sha256": bench._sha256(test_patch),
            },
        }

        material = bench._fetch_fixture(task)

        assert material.source_patch == source_patch
        assert material.test_patch == test_patch
        assert material.agent_statement == "change the documented behavior"

    def test_rejects_external_artifact_drift(self, tmp_path: Path) -> None:
        source_file = tmp_path / "source.patch"
        test_file = tmp_path / "hidden.patch"
        source_file.write_text("changed source\n")
        test_file.write_text("changed hidden\n")
        task = {
            "id": "local-artifact",
            "fixture": {
                "type": "local_artifact",
                "source_patch_file": str(source_file),
                "test_patch_file": str(test_file),
                "source_patch_sha256": bench._sha256("expected source\n"),
                "test_patch_sha256": bench._sha256("expected hidden\n"),
            },
        }

        with pytest.raises(RuntimeError, match="source patch digest mismatch"):
            bench._fetch_fixture(task)

    def test_live_benchmark_refuses_local_artifact_before_model_setup(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        artifacts = tmp_path / "artifacts"
        artifacts.mkdir()
        (artifacts / "source.patch").write_text("source\n")
        (artifacts / "hidden.patch").write_text("hidden\n")
        manifest = tmp_path / "suite.json"
        manifest.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "tasks": [
                        {
                            "id": "local-artifact",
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

        exit_code = bench.main(
            [
                "--execute",
                "--provider",
                "openai",
                "--model",
                "gpt-5.6-terra",
                "--effort",
                "medium",
                "--tasks-file",
                str(manifest),
            ]
        )

        assert exit_code == 1
        assert "blocks local_artifact fixtures" in capsys.readouterr().out


class TestTraceDiagnostics:
    def test_success_summary_is_not_mislabeled_as_an_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class Cache:
            def checkout(self, _url: str, _commit: str, dest: Path) -> None:
                dest.mkdir(parents=True)
                (dest / "answer.txt").write_text("baseline\n")

        def fake_run_qqcode(
            statement: str,
            workspace: Path,
            mode: str,
            config: Any,
            results_dir: Path,
            **kwargs: Any,
        ) -> tuple[Any, float]:
            del statement, mode, config
            candidate = workspace.parent / "agent-shadow"
            candidate.mkdir()
            (candidate / "answer.txt").write_text("fixed\n")
            kwargs["on_candidate"](candidate)

            trace = TraceRecord()
            trace.final_success = True
            trace.mode_used = "fastpath"
            trace.finish_reason = "fastpath_ok"
            trace.finish_summary = "fixed the cache"
            trace.route_layer = "l1_l2"
            trace.route_decision = "fastpath"
            trace.l1_decision = "fastpath"
            trace.l1_confidence = 0.94
            trace.l2_override = False
            trace.l2_reason = ""
            store = TraceStore(results_dir / "trace.db")
            store.write(trace)
            store.close()
            return SimpleNamespace(
                success=True,
                mode_used="fastpath",
                finish_reason="fastpath_ok",
                turns_used=0,
                ledger=CostLedger(),
                error=None,
            ), 1.0

        def fake_acceptance(
            _task: dict[str, Any], workspace: Path, _patch: str, _python: Path
        ) -> Any:
            return bench.AcceptanceOutcome(
                passed=(workspace / "answer.txt").read_text() == "fixed\n",
                output="1 passed",
            )

        monkeypatch.setattr(bench, "_run_qqcode", fake_run_qqcode)
        monkeypatch.setattr(bench, "_run_acceptance", fake_acceptance)

        record = bench._run_one(
            task={
                "id": "trace-summary",
                "category": "simple",
                "repository_url": "unused",
                "base_commit": "unused",
                "fixture": {},
            },
            fixture=bench.FixtureMaterial(
                test_patch="", source_patch="", agent_statement="fix answer"
            ),
            mode_label="automatic",
            order="AB",
            cycle=1,
            cache=Cache(),
            venv_python=Path(sys.executable),
            run_dir=tmp_path / "run",
            config=object(),
            execute=True,
        )

        assert record.agent_success is True
        assert record.error is None
        assert record.route_layer == "l1_l2"
        assert record.route_decision == "fastpath"
        assert record.l1_decision == "fastpath"
        assert record.l1_confidence == 0.94
        assert record.l2_override is False
        assert record.l2_reason == ""


# ---------------------------------------------------------------------------
# Derivability: a fixture whose hidden assertion the statement never implies
# cannot measure capability, so it must not sit in the behavioral denominator.
# ---------------------------------------------------------------------------


class TestDerivabilityAudit:
    """The audit file must be loaded, and it must actually change the report.

    Shipping the verdicts as data while the report keeps averaging over all 15
    tasks would be the "parsed but not wired" failure this repo has hit twice.
    """

    def test_audit_file_covers_every_task(self) -> None:
        """Every task needs a verdict, or the denominator is silently partial."""
        audit = bench.load_derivability()
        task_ids = {t["id"] for t in bench.load_tasks()}

        assert task_ids, "no tasks loaded"
        assert task_ids <= set(audit), f"unaudited tasks: {sorted(task_ids - set(audit))}"

    def test_current_local_suite_includes_expanded_tasks(self) -> None:
        tasks = {task["id"]: task for task in bench.load_tasks()}

        assert len(tasks) == 20
        assert tasks["django-formset-nonform-css-class"]["category"] == "medium"
        assert tasks["pytest-unroll-all-assertion"]["category"] == "full_only"
        assert tasks["django-validationerror-equality-hash"]["category"] == "full_only"
        assert tasks["pylint-punctuation-note-tag"]["category"] == "simple"

    def test_verdicts_are_from_the_known_set(self) -> None:
        audit = bench.load_derivability()
        unknown = {v for v in audit.values() if v not in bench.DERIVABILITY_VERDICTS}
        assert not unknown, f"unknown verdicts: {unknown}"

    def test_only_derivable_counts_toward_the_rate(self) -> None:
        """The report's headline rate must exclude non-derivable fixtures.

        Two runs: one on a derivable task (failed), one on a not_derivable task
        (also failed). The measurable rate must be 0/1, not 0/2 — the second
        failure says nothing about capability.
        """
        audit = bench.load_derivability()
        derivable = next(k for k, v in audit.items() if v == "derivable")
        not_derivable = next(k for k, v in audit.items() if v == "not_derivable")

        records = []
        for task_id in (derivable, not_derivable):
            rec = _record()
            rec.task_id = task_id
            rec.behavioral_complete = False
            records.append(rec)

        report = bench._build_report(records, {})
        measurable = report["derivability"]

        assert measurable["measurable_tasks"] == 1, (
            "only the derivable task may sit in the denominator, got "
            f"{measurable['measurable_tasks']}"
        )
        assert measurable["excluded"][not_derivable] == "not_derivable"
        assert measurable["behavioral_rate_measurable"] == 0.0

    def test_excluded_fixtures_are_reported_not_hidden(self) -> None:
        """Exclusion must be visible, otherwise it looks like cherry-picking."""
        audit = bench.load_derivability()
        rec = _record()
        rec.task_id = next(k for k, v in audit.items() if v == "not_derivable")
        report = bench._build_report([rec], {})

        excluded = report["derivability"]["excluded"]
        assert rec.task_id in excluded
        assert report["derivability"]["measurable_tasks"] == 0
        assert "note" in report["derivability"]


class TestSuiteLifecycleGuard:
    """The execute fail-closed guard in `main`.

    A refusal must be distinguishable from an unrelated downstream failure, so
    every case asserts on the refusal text and on whether a batch directory was
    created — a refusal must leave no receipt behind and spend no model call.
    """

    _EXECUTE_ARGS = (
        "--execute",
        "--provider",
        "openai",
        "--model",
        "model-x",
        "--effort",
        "medium",
    )

    @staticmethod
    def _results_before(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
        """Redirect batch output so a refusal can be proven to create nothing."""
        results = tmp_path / "results"
        monkeypatch.setattr(bench, "RESULTS_ROOT", results)
        return results

    def test_retired_suite_refuses_execute(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        results = self._results_before(monkeypatch, tmp_path)
        manifest = tmp_path / "retired.json"
        manifest.write_text(
            json.dumps(
                {
                    "lifecycle": {
                        "status": "retired",
                        "reason": "Cohort retired for measurement coupling",
                        "effective_date": "2026-08-10",
                        "references": ["docs/HANDOFF.md"],
                    },
                    "tasks": [{"id": "task1", "category": "simple"}],
                }
            )
        )

        exit_code = bench.main(
            [*self._EXECUTE_ARGS, "--tasks-file", str(manifest)]
        )
        out = capsys.readouterr().out

        assert exit_code == 1
        assert "Refusing --execute" in out
        assert "status: retired" in out
        assert "Cohort retired for measurement coupling" in out
        assert "no model call was made" in out
        # Fail closed *before* any batch exists, so there is nothing to mistake
        # for a real result directory.
        assert not results.exists()

    def test_retired_suite_refuses_verify_fixtures(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        results = self._results_before(monkeypatch, tmp_path)
        manifest = tmp_path / "retired.json"
        manifest.write_text(
            json.dumps(
                {
                    "lifecycle": {
                        "status": "retired",
                        "reason": "Cohort retired",
                    },
                    "tasks": [{"id": "task1", "category": "simple"}],
                }
            )
        )

        exit_code = bench.main(["--verify-fixtures", "--tasks-file", str(manifest)])
        out = capsys.readouterr().out

        assert exit_code == 1
        assert "Refusing --verify-fixtures" in out
        assert not results.exists()

    def test_retired_child_manifest_blocks_composed_suite(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A retired manifest cannot be re-authorised by wrapping it."""
        results = self._results_before(monkeypatch, tmp_path)
        child = tmp_path / "child.json"
        child.write_text(
            json.dumps(
                {
                    "lifecycle": {
                        "status": "retired",
                        "reason": "Child cohort retired",
                    },
                    "tasks": [{"id": "child-task", "category": "simple"}],
                }
            )
        )
        parent = tmp_path / "parent.json"
        parent.write_text(
            json.dumps(
                {"lifecycle": {"status": "active"}, "task_files": ["child.json"]}
            )
        )

        exit_code = bench.main([*self._EXECUTE_ARGS, "--tasks-file", str(parent)])
        out = capsys.readouterr().out

        assert exit_code == 1
        assert "Refusing --execute" in out
        assert str(child) in out
        assert "Child cohort retired" in out
        assert not results.exists()

    @pytest.mark.parametrize(
        "lifecycle_block",
        [
            pytest.param('"lifecycle": {"status": "active"}, ', id="explicit-active"),
            pytest.param("", id="absent-defaults-active"),
        ],
    )
    def test_authorised_suite_passes_the_guard(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
        lifecycle_block: str,
    ) -> None:
        """An authorised suite is not refused, and does reach batch creation.

        This is the guard's negative control: without it, a guard that refused
        everything would pass every refusal test above.
        """
        results = self._results_before(monkeypatch, tmp_path)
        manifest = tmp_path / "suite.json"
        manifest.write_text(
            f'{{{lifecycle_block}"tasks": [{{"id": "task1", "category": "simple"}}]}}'
        )

        # Stop deterministically at fixture fetching: the guard has already been
        # passed by then, and no model call is reachable from here.
        def _refuse_fetch(task: dict[str, Any], cache: Any = None) -> None:
            raise RuntimeError("fixture fetch stopped by test")

        monkeypatch.setattr(bench, "_fetch_fixture", _refuse_fetch)

        exit_code = bench.main(
            [*self._EXECUTE_ARGS, "--tasks-file", str(manifest)]
        )
        out = capsys.readouterr().out

        assert exit_code == 1
        assert "Refusing" not in out
        assert "fixture fetch stopped by test" in out
        # The batch directory proves execution proceeded past the guard.
        assert results.exists()

    def test_retirement_is_declared_by_status_not_by_suite_identity(
        self, tmp_path: Path
    ) -> None:
        """The policy must be generic: the same id is runnable when active.

        If the guard keyed on a suite id, task id, or file name instead of the
        declared status, this pair could not both hold.
        """
        from benchmarks import suite_lifecycle

        shared_id = "qqcode-real-coding-v4"
        retired = tmp_path / "retired.json"
        retired.write_text(
            json.dumps(
                {
                    "suite_id": shared_id,
                    "lifecycle": {"status": "retired", "reason": "retired"},
                    "tasks": [],
                }
            )
        )
        active = tmp_path / "active.json"
        active.write_text(
            json.dumps(
                {
                    "suite_id": shared_id,
                    "lifecycle": {"status": "active"},
                    "tasks": [],
                }
            )
        )

        _t1, _i1, retired_lifecycles = bench._load_task_bundle(retired)
        _t2, _i2, active_lifecycles = bench._load_task_bundle(active)

        operation = suite_lifecycle.OPERATION_EXECUTE
        assert suite_lifecycle.refusals(retired_lifecycles, operation)
        assert not suite_lifecycle.refusals(active_lifecycles, operation)


class TestRetiredDefaultSuite:
    def test_shipped_default_suite_refuses_live_execution(self) -> None:
        """The default `--tasks-file` must not be runnable while retired.

        The old default entry point stayed in the code after the cohort was
        retired, so passing the old arguments has to fail closed rather than
        start a batch.
        """
        from benchmarks import suite_lifecycle

        _tasks, _inputs, lifecycles = bench._load_task_bundle(bench.TASKS_PATH)

        for operation in sorted(suite_lifecycle.LIVE_OPERATIONS):
            assert suite_lifecycle.refusals(lifecycles, operation), (
                f"default suite still authorises {operation}"
            )

    def test_retired_default_suite_is_still_readable_offline(self) -> None:
        """Retirement must not destroy offline provenance."""
        tasks = bench.load_tasks()

        assert len(tasks) == 20


class TestTaskContractGuard:
    """Contract auditing must fail closed at the live-run boundary.

    Structural admissibility is already unit-tested; what these lock is that an
    inadmissible cohort cannot reach fixture provisioning or a model call.
    """

    _EXECUTE_ARGS = (
        "--execute",
        "--provider",
        "openai",
        "--model",
        "model-x",
        "--effort",
        "medium",
    )

    @staticmethod
    def _v2_suite(tmp_path: Path, **task_overrides: Any) -> Path:
        task: dict[str, Any] = {
            "id": "contract-task",
            "category": "simple",
            "baseline_behavior": "Loading a TOML config raises UnicodeDecodeError.",
            "target_behavior": "Loading a TOML config in binary mode returns values.",
            "success_criteria": [
                "Binary mode returns the parsed values.",
                "Text mode still succeeds.",
            ],
        }
        task.update(task_overrides)
        manifest = tmp_path / "suite.json"
        manifest.write_text(json.dumps({"schema_version": 2, "tasks": [task]}))
        return manifest

    def test_inadmissible_v2_task_refuses_execute(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        results = tmp_path / "results"
        monkeypatch.setattr(bench, "RESULTS_ROOT", results)
        manifest = self._v2_suite(tmp_path, success_criteria=["only one assertion"])

        exit_code = bench.main([*self._EXECUTE_ARGS, "--tasks-file", str(manifest)])
        out = capsys.readouterr().out

        assert exit_code == 1
        assert "Task contract audit failed" in out
        assert "contract-task" in out
        assert "no model call was made" in out
        assert not results.exists()

    def test_admissible_v2_task_passes_the_guard(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Negative control: a guard that refused everything would pass the test above."""
        results = tmp_path / "results"
        monkeypatch.setattr(bench, "RESULTS_ROOT", results)

        def _refuse_fetch(task: dict[str, Any], cache: Any = None) -> None:
            raise RuntimeError("fixture fetch stopped by test")

        monkeypatch.setattr(bench, "_fetch_fixture", _refuse_fetch)
        manifest = self._v2_suite(tmp_path)

        exit_code = bench.main([*self._EXECUTE_ARGS, "--tasks-file", str(manifest)])
        out = capsys.readouterr().out

        assert exit_code == 1
        assert "Task contract audit failed" not in out
        assert "fixture fetch stopped by test" in out
        assert results.exists()

    def test_missing_contract_field_names_every_gap(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(bench, "RESULTS_ROOT", tmp_path / "results")
        manifest = tmp_path / "suite.json"
        manifest.write_text(
            json.dumps({"schema_version": 2, "tasks": [{"id": "bare"}]})
        )

        exit_code = bench.main([*self._EXECUTE_ARGS, "--tasks-file", str(manifest)])
        out = capsys.readouterr().out

        assert exit_code == 1
        for field in ("baseline_behavior", "target_behavior", "success_criteria"):
            assert field in out

    def test_retired_v1_cohort_stays_readable_offline(self) -> None:
        """Contract auditing must not break provenance for v1 cohorts."""
        assert len(bench.load_tasks()) == 20
        assert bench.suite_schema_default(bench.TASKS_PATH) == 1
