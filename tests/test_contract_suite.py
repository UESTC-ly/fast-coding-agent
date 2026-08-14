"""Tests for the sealed contract task suite.

These lock the admission contract itself. The expensive part — actually running
every source variant against both suites — is exercised by one audit test that
covers the whole registry, because a task admitted on unverified evidence is
exactly the failure this suite exists to prevent.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from benchmarks import task_contract
from benchmarks.contract_suite.build import (
    ALL_TASKS,
    CaseResult,
    TaskAudit,
    audit_task,
    build_suite,
)
from benchmarks.contract_suite.spec import ContractTask
from benchmarks.contract_suite.tasks_medium import MEDIUM_TASKS
from benchmarks.contract_suite.tasks_simple import SIMPLE_TASKS
from qqcode.models.billing import BilledClient
from qqcode.models.protocol import Completion, CostLedger, ToolUseContent, Usage
from qqcode.routing import RoutingDecision, route_task
from qqcode.skills import SkillIndex


class TestRegistryShape:
    """Structural properties that need no subprocess."""

    def test_task_ids_are_unique(self) -> None:
        ids = [task.task_id for task in ALL_TASKS]
        assert len(ids) == len(set(ids))

    def test_module_paths_are_unique(self) -> None:
        """Distinct modules keep one task's fix from satisfying another."""
        paths = [task.module_path for task in ALL_TASKS]
        assert len(paths) == len(set(paths))

    def test_hidden_and_public_test_paths_are_unique(self) -> None:
        paths = [task.public_test_path for task in ALL_TASKS]
        paths += [task.hidden_test_path for task in ALL_TASKS]
        assert len(paths) == len(set(paths))

    def test_every_task_declares_a_known_difficulty(self) -> None:
        for task in ALL_TASKS:
            assert task.difficulty in {"simple", "medium"}

    def test_simple_and_medium_registries_are_disjoint(self) -> None:
        simple = {task.task_id for task in SIMPLE_TASKS}
        medium = {task.task_id for task in MEDIUM_TASKS}
        assert not (simple & medium)

    def test_statement_mentions_the_module_under_change(self) -> None:
        """A statement without its location cue is not a locatable task."""
        for task in ALL_TASKS:
            stem = Path(task.module_path).stem
            assert stem in task.statement, task.task_id

    def test_contract_fields_pass_the_load_time_validator(self) -> None:
        """The v2 contract audit must accept every task in the registry."""
        as_tasks = [
            {
                "id": task.task_id,
                "schema_version": 2,
                "baseline_behavior": task.baseline_behavior,
                "target_behavior": task.target_behavior,
                "success_criteria": list(task.success_criteria),
            }
            for task in ALL_TASKS
        ]
        violations = task_contract.validate_task_contracts(as_tasks, suite_default=2)
        assert violations == [], [str(v) for v in violations]


class TestSpecValidation:
    """ContractTask rejects specs that cannot satisfy the admission contract."""

    def _kwargs(self, **overrides: object) -> dict[str, object]:
        base: dict[str, object] = {
            "task_id": "probe",
            "difficulty": "simple",
            "behaviour_family": "public-api",
            "module_path": "probe.py",
            "public_test_path": "test_probe_public.py",
            "hidden_test_path": "test_probe_hidden.py",
            "baseline": "def f():\n    return 0\n",
            "reference": "def f():\n    return 1\n",
            "alternates": ("def f():\n    return 1\n", "def f():\n    return 2 - 1\n"),
            "mutants": (
                "def f():\n    return 2\n",
                "def f():\n    return 3\n",
                "def f():\n    return 4\n",
            ),
            "public_test": "x",
            "hidden_test": "y",
            "statement": "probe does a thing",
            "baseline_behavior": "returns zero",
            "target_behavior": "returns one",
            "success_criteria": ("returns one", "does not return zero"),
        }
        base.update(overrides)
        return base

    def test_accepts_a_well_formed_spec(self) -> None:
        assert ContractTask(**self._kwargs()).task_id == "probe"  # type: ignore[arg-type]

    def test_rejects_unknown_difficulty(self) -> None:
        with pytest.raises(ValueError, match="difficulty"):
            ContractTask(**self._kwargs(difficulty="hard"))  # type: ignore[arg-type]

    def test_rejects_fewer_than_two_alternates(self) -> None:
        with pytest.raises(ValueError, match="alternate"):
            ContractTask(**self._kwargs(alternates=("def f():\n    return 1\n",)))  # type: ignore[arg-type]

    def test_rejects_fewer_than_three_mutants(self) -> None:
        with pytest.raises(ValueError, match="mutants"):
            ContractTask(
                **self._kwargs(  # type: ignore[arg-type]
                    mutants=("def f():\n    return 2\n", "def f():\n    return 3\n")
                )
            )

    def test_rejects_fewer_than_two_success_criteria(self) -> None:
        with pytest.raises(ValueError, match="success criteria"):
            ContractTask(**self._kwargs(success_criteria=("only one",)))  # type: ignore[arg-type]

    def test_rejects_reference_identical_to_baseline(self) -> None:
        same = "def f():\n    return 0\n"
        with pytest.raises(ValueError, match="does not change baseline"):
            ContractTask(**self._kwargs(baseline=same, reference=same))  # type: ignore[arg-type]


# Conforming evidence constants — the default expectations for admission
_BASELINE_OK = CaseResult(public=False, hidden=False)
_REFERENCE_OK = CaseResult(public=True, hidden=True)
_ALTERNATES_OK = (
    CaseResult(public=True, hidden=True),
    CaseResult(public=True, hidden=True),
)
_MUTANTS_OK = (
    CaseResult(public=True, hidden=False),
    CaseResult(public=False, hidden=False),
    CaseResult(public=True, hidden=False),
)


class TestAuditRules:
    """TaskAudit.failures() encodes the admission clauses."""

    def _audit(
        self,
        *,
        baseline: CaseResult = _BASELINE_OK,
        reference: CaseResult = _REFERENCE_OK,
        alternates: tuple[CaseResult, ...] = _ALTERNATES_OK,
        mutants: tuple[CaseResult, ...] = _MUTANTS_OK,
    ) -> TaskAudit:
        return TaskAudit(
            task_id="probe",
            baseline=baseline,
            reference=reference,
            alternates=alternates,
            mutants=mutants,
        )

    def test_conforming_evidence_has_no_failures(self) -> None:
        assert self._audit().failures() == []

    def test_baseline_passing_acceptance_is_rejected(self) -> None:
        audit = self._audit(baseline=CaseResult(public=False, hidden=True))
        assert any("clause 3" in problem for problem in audit.failures())

    def test_baseline_passing_public_check_is_rejected(self) -> None:
        """A baseline without a reproducer cannot exercise FastPath self-check."""
        audit = self._audit(baseline=CaseResult(public=True, hidden=False))
        assert any("reproducer" in problem for problem in audit.failures())

    def test_reference_failing_acceptance_is_rejected(self) -> None:
        audit = self._audit(reference=CaseResult(public=True, hidden=False))
        assert any("reference patch" in problem for problem in audit.failures())

    def test_alternate_failing_acceptance_is_rejected(self) -> None:
        audit = self._audit(
            alternates=(
                CaseResult(public=True, hidden=True),
                CaseResult(public=True, hidden=False),
            )
        )
        assert any("alternate[1]" in problem for problem in audit.failures())

    def test_mutant_passing_acceptance_is_rejected(self) -> None:
        """A mutant that passes proves acceptance misses a near-miss error."""
        audit = self._audit(
            mutants=(
                CaseResult(public=True, hidden=False),
                CaseResult(public=True, hidden=True),
                CaseResult(public=True, hidden=False),
            )
        )
        assert any("mutant[1]" in problem for problem in audit.failures())

    def test_admitted_flag_matches_absence_of_failures(self) -> None:
        assert self._audit().to_dict()["admitted"] is True
        rejected = self._audit(baseline=CaseResult(public=False, hidden=True))
        assert rejected.to_dict()["admitted"] is False


@pytest.mark.parametrize("task", ALL_TASKS, ids=lambda t: t.task_id)
def test_task_satisfies_admission_contract(task: ContractTask) -> None:
    """Every registered task's behavioural evidence is verified by execution.

    This is the gate that matters: it runs the baseline, the reference, every
    alternate and every mutant against both suites. A task whose mutants pass
    acceptance, or whose alternates fail it, is scoring implementation shape
    rather than behaviour and must not reach a model run.
    """
    audit = audit_task(task)
    assert audit.failures() == [], audit.failures()


class TestBuildOutputs:
    """The emitted suite is loadable, complete, and refuses to clobber a seal."""

    def test_build_emits_manifest_artifacts_and_audit(self, tmp_path: Path) -> None:
        out = tmp_path / "suite"
        manifest = build_suite(out, tasks=SIMPLE_TASKS[:1])

        assert manifest.exists()
        assert (out / "fixture_audit.json").exists()
        assert (out / "baseline").is_dir()

        data = json.loads(manifest.read_text())
        assert data["schema_version"] == 2
        assert data["lifecycle"]["status"] == "active"
        assert len(data["tasks"]) == 1

        checks = out / "baseline" / ".qqcode" / "checks.toml"
        assert checks.is_file()
        checks_text = checks.read_text()
        assert "test_settings_flag_public.py" in checks_text
        assert "test_settings_flag_hidden.py" not in checks_text
        assert 'paths = ["settings_flag.py"]' in checks_text

        entry = data["tasks"][0]
        task = SIMPLE_TASKS[0]
        assert entry["id"] == task.task_id
        # Both field names are written: RunRecord reads `category`, the paired
        # runner's strata read `difficulty`.
        assert entry["category"] == task.difficulty
        assert entry["difficulty"] == task.difficulty
        assert entry["allowed_paths"] == [task.module_path]
        assert entry["fixture"]["type"] == "local_artifact"
        assert entry["success_criteria"] == list(task.success_criteria)

        for field in ("source_patch_file", "test_patch_file"):
            patch = out / entry["fixture"][field]
            assert patch.is_file(), field
            assert patch.read_text().strip()

    def test_generated_public_checks_remove_verification_gate_for_bounded_tasks(
        self, tmp_path: Path
    ) -> None:
        """External hidden evaluation must not be the router's verification gate.

        Every admitted statement is an explicit one-file behavioral change.
        L0 must let these tasks reach semantic classification, while the public
        check prevents external hidden evaluation from becoming a routing gate.
        """
        manifest = build_suite(tmp_path / "suite")
        data = json.loads(manifest.read_text())

        # Use a separate adapter per task so the test remains independent of
        # any call ordering or mutable provider state.
        def adapter_for(paths: list[str]) -> object:
            class TaskAdapter:
                def invoke(self, messages: object, **kwargs: object) -> Completion:
                    del messages, kwargs
                    return Completion(
                        content=[
                            ToolUseContent(
                                id="route",
                                name="classify_task",
                                input={
                                    "decision": "fastpath",
                                    "confidence": 0.99,
                                    "files": paths,
                                    "reasoning": "bounded local edit",
                                },
                            )
                        ],
                        stop_reason="tool_use",
                        usage=Usage(input_tokens=1, output_tokens=1),
                        raw={},
                    )

            return TaskAdapter()

        for task in data["tasks"]:
            result = route_task(
                task["source_statement"],
                SkillIndex(),
                BilledClient(adapter_for(task["allowed_paths"]), ledger=CostLedger()),
                repo=manifest.parent / "baseline",
            )
            assert len(task["source_statement"]) < 900, task["id"]
            assert result.decision is RoutingDecision.FASTPATH, task["id"]

    def test_patch_digests_match_emitted_files(self, tmp_path: Path) -> None:
        """A stale digest would fail at load time, not at run time."""
        import hashlib

        out = tmp_path / "suite"
        manifest = build_suite(out, tasks=SIMPLE_TASKS[:1])
        fixture = json.loads(manifest.read_text())["tasks"][0]["fixture"]

        for path_field, digest_field in (
            ("source_patch_file", "source_patch_sha256"),
            ("test_patch_file", "test_patch_sha256"),
        ):
            text = (out / fixture[path_field]).read_text()
            actual = hashlib.sha256(text.encode()).hexdigest()
            assert actual == fixture[digest_field], path_field

    def test_baseline_repo_is_clean_after_build(self, tmp_path: Path) -> None:
        """Patch generation must leave the baseline at its sealed commit."""
        import subprocess

        out = tmp_path / "suite"
        build_suite(out, tasks=SIMPLE_TASKS[:2])
        status = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=out / "baseline",
            capture_output=True,
            text=True,
            check=True,
        )
        assert status.stdout.strip() == ""

    def test_build_refuses_to_overwrite_existing_suite(self, tmp_path: Path) -> None:
        out = tmp_path / "suite"
        build_suite(out, tasks=SIMPLE_TASKS[:1])
        with pytest.raises(FileExistsError, match="refusing to overwrite"):
            build_suite(out, tasks=SIMPLE_TASKS[:1])

    def test_emitted_suite_passes_the_load_time_contract_audit(
        self, tmp_path: Path
    ) -> None:
        from benchmarks.qqcode_benchmark import load_tasks, suite_schema_default

        out = tmp_path / "suite"
        manifest = build_suite(out, tasks=SIMPLE_TASKS[:2] + MEDIUM_TASKS[:1])

        tasks = load_tasks(manifest)
        assert len(tasks) == 3
        violations = task_contract.validate_task_contracts(
            tasks, suite_default=suite_schema_default(manifest)
        )
        assert violations == [], [str(v) for v in violations]

    def test_emitted_suite_can_be_sealed_and_verified(self, tmp_path: Path) -> None:
        from benchmarks import sealed_protocol

        out = tmp_path / "suite"
        manifest = build_suite(out, tasks=SIMPLE_TASKS[:1])

        sealed_path = sealed_protocol.seal_suite(manifest)
        sealed = sealed_protocol.load_sealed_manifest(sealed_path)
        outcome = sealed_protocol.verify_sealed_manifest(manifest, sealed)
        assert outcome.digest_match is True

    def test_seal_breaks_when_a_statement_is_edited(self, tmp_path: Path) -> None:
        """Post-hoc task edits must invalidate the seal."""
        from benchmarks import sealed_protocol

        out = tmp_path / "suite"
        manifest = build_suite(out, tasks=SIMPLE_TASKS[:1])
        sealed = sealed_protocol.load_sealed_manifest(
            sealed_protocol.seal_suite(manifest)
        )

        data = json.loads(manifest.read_text())
        data["tasks"][0]["source_statement"] += " (edited after sealing)"
        manifest.write_text(json.dumps(data, indent=2))

        outcome = sealed_protocol.verify_sealed_manifest(manifest, sealed)
        assert outcome.digest_match is False
        assert outcome.is_safe_to_execute() is False
