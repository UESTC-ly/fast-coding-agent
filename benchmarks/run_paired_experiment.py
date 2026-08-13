"""Paired experiment runner for FastPath effectiveness validation.

Executes paired Automatic vs Forced Full runs for each task in the suite,
collecting evidence for the three pre-registered success criteria:

1. Non-inferiority: Automatic completion rate not worse than Forced Full
2. Cost savings: Automatic reduces model calls vs Forced Full
3. Safety: Terminal FastPath false-positive rate below threshold

Each task × model pair runs both modes (AB/BA balanced order), using identical
baseline, tools, budget, and hidden acceptance tests.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, cast

from benchmarks import sealed_protocol, suite_lifecycle, task_contract
from benchmarks.paired_statistics import (
    audit_batch_completeness,
    exact_binomial_fp_upper_bound,
    paired_bootstrap_cost_saving,
    paired_risk_difference_ci,
)

# Import existing benchmark infrastructure
from benchmarks.qqcode_benchmark import (
    RepoCache,
    RunRecord,
    _ensure_venv,
    _fetch_fixture,
    _load_task_bundle,
    _run_one,
    _safe_path_component,
    suite_schema_default,
)
from qqcode.config import Config
from qqcode.workspace.isolation import (
    ArtifactCommandIsolation,
    isolation_block_is_valid,
    resolve_artifact_isolation,
)

_RECEIPT_FILENAMES = (
    "config.json",
    "plan.json",
    "paired_runs.jsonl",
    "preflight_receipts.jsonl",
    "analysis.json",
)
_FORMAL_STRATUM_SIZE = 60


@dataclass
class ExperimentConfig:
    """Configuration for a sealed paired experiment."""

    suite_path: Path
    output_dir: Path
    provider: str
    model: str
    reasoning_effort: str
    order_seed: int
    task_ids: tuple[str, ...] = ()
    max_tasks: int | None = None
    calibration_only: bool = False
    # When True, skip fixture preflight and run agents directly. Only safe when
    # the task suite has already been verified offline.
    skip_preflight: bool = False
    # Deliberately permits an unsealed suite for disposable fake-provider or
    # exploratory calibration only. A present-but-invalid seal is never waived.
    allow_unsealed: bool = False

    def __post_init__(self) -> None:
        # `git worktree add` resolves relative destinations from implementation-
        # specific working directories. Canonicalize once so every cache,
        # workspace, receipt, and config hash names the same location.
        self.output_dir = self.output_dir.resolve()

    def to_dict(self) -> dict[str, object]:
        return {
            "suite_path": str(self.suite_path),
            "output_dir": str(self.output_dir),
            "provider": self.provider,
            "model": self.model,
            "reasoning_effort": self.reasoning_effort,
            "order_seed": self.order_seed,
            "task_ids": list(self.task_ids),
            "max_tasks": self.max_tasks,
            "calibration_only": self.calibration_only,
            "skip_preflight": self.skip_preflight,
            "allow_unsealed": self.allow_unsealed,
        }

    def hash(self) -> str:
        """Deterministic hash of experiment configuration."""
        content = json.dumps(self.to_dict(), sort_keys=True)
        return hashlib.sha256(content.encode()).hexdigest()[:16]


@dataclass
class PairedRun:
    """One task executed in both Automatic and Forced Full modes."""

    task_id: str
    difficulty: Literal["simple", "medium"]
    order: Literal["AB", "BA"]  # A=Automatic, B=Forced Full
    automatic_record: RunRecord | None = None
    forced_full_record: RunRecord | None = None
    automatic_error: str | None = None
    forced_full_error: str | None = None


def assign_orders(
    task_ids: list[str], seed: int
) -> dict[str, Literal["AB", "BA"]]:
    """Assign AB/BA order to tasks, balanced within difficulty groups.

    Args:
        task_ids: List of task IDs (assumed to be grouped by difficulty)
        seed: Random seed for reproducibility

    Returns:
        Dict mapping task_id to order ("AB" or "BA")
    """
    rng = random.Random(seed)
    orders: dict[str, Literal["AB", "BA"]] = {}

    # Shuffle tasks but keep reproducible
    shuffled = task_ids[:]
    rng.shuffle(shuffled)

    # Alternate AB/BA to ensure balance
    for i, task_id in enumerate(shuffled):
        orders[task_id] = "AB" if i % 2 == 0 else "BA"

    return orders


def assign_orders_by_difficulty(
    tasks: list[dict[str, Any]], seed: int
) -> dict[str, Literal["AB", "BA"]]:
    """Assign balanced crossover order independently in each difficulty."""
    grouped: dict[str, list[str]] = {"simple": [], "medium": []}
    for task in tasks:
        grouped[_task_difficulty(task)].append(task["id"])

    orders: dict[str, Literal["AB", "BA"]] = {}
    for difficulty, task_ids in grouped.items():
        # Derive an independent deterministic shuffle for each stratum from the
        # single pre-registered seed.
        digest = hashlib.sha256(f"{seed}:{difficulty}".encode()).hexdigest()
        orders.update(assign_orders(task_ids, int(digest[:16], 16)))
    return orders


def _task_difficulty(task: dict[str, Any]) -> Literal["simple", "medium"]:
    """Read both the sealed-suite and legacy paired-runner field names."""
    difficulty = task.get("difficulty", task.get("category"))
    if difficulty not in {"simple", "medium"}:
        raise ValueError(
            f"Task {task.get('id', '<unknown>')} is not in a paired stratum: "
            f"{difficulty!r}"
        )
    return cast(Literal["simple", "medium"], difficulty)


def _select_tasks(
    tasks: list[dict[str, Any]], config: ExperimentConfig
) -> list[dict[str, Any]]:
    """Apply the pre-registered task selection in a deterministic order."""
    selected = tasks
    if config.task_ids:
        wanted = set(config.task_ids)
        selected = [task for task in selected if task["id"] in wanted]
        selected_ids = {task["id"] for task in selected}
        missing = [
            task_id for task_id in config.task_ids if task_id not in selected_ids
        ]
        if missing:
            raise ValueError(f"Unknown task id(s): {', '.join(missing)}")
    if config.calibration_only:
        selected = [task for task in selected if task.get("calibration", False)]
    if config.max_tasks is not None:
        selected = selected[: config.max_tasks]
    return selected


def _canonical_digest(value: object) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def _suite_provenance(
    config: ExperimentConfig, tasks: list[dict[str, Any]]
) -> dict[str, object]:
    """Verify a suite seal and freeze the exact suite inputs used for a run."""
    suite_path = config.suite_path
    suite_file_sha256 = hashlib.sha256(suite_path.read_bytes()).hexdigest()
    sealed_path = suite_path.with_suffix(".sealed.json")
    if not sealed_path.exists():
        if not config.allow_unsealed:
            raise FileNotFoundError(
                f"No sealed manifest at {sealed_path}; use --allow-unsealed only "
                "for disposable fake-provider or exploratory calibration"
            )
        return {
            "path": str(suite_path.resolve()),
            "file_sha256": suite_file_sha256,
            "unsealed": True,
            "sealed_manifest_path": None,
            "sealed_manifest_sha256": "",
            "sealed_manifest_file_sha256": "",
            "seal_approved": False,
        }

    sealed = sealed_protocol.load_sealed_manifest(sealed_path)
    outcome = sealed_protocol.verify_sealed_tasks(tasks, sealed)
    approval_valid = outcome.has_approval or config.allow_unsealed
    if not outcome.digest_match or not approval_valid:
        raise ValueError(
            "sealed suite digest mismatch or approval failure: "
            + "; ".join(outcome.warnings)
        )
    return {
        "path": str(suite_path.resolve()),
        "file_sha256": suite_file_sha256,
        "unsealed": False,
        "sealed_manifest_path": str(sealed_path.resolve()),
        # RunRecord historically stores the sealed suite content digest in its
        # sealed_manifest_sha256 field; retain that receipt contract.
        "sealed_manifest_sha256": sealed.suite_sha256,
        "sealed_manifest_file_sha256": hashlib.sha256(
            sealed_path.read_bytes()
        ).hexdigest(),
        "seal_approved": outcome.has_approval,
    }


def _build_plan_receipt(
    config: ExperimentConfig,
    tasks: list[dict[str, Any]],
    orders: dict[str, Literal["AB", "BA"]],
    *,
    suite_file_sha256: str,
    sealed_manifest_sha256: str,
    sealed_manifest_file_sha256: str,
    task_input_receipts: list[dict[str, str]] | None = None,
    seal_approved: bool = False,
    requires_evaluator_isolation: bool = False,
    isolation: dict[str, str] | None = None,
) -> dict[str, object]:
    """Freeze the selected schedule before provisioning or model calls."""
    fixture_types = sorted(
        {
            str(fixture.get("type", ""))
            for task in tasks
            if isinstance((fixture := task.get("fixture")), dict)
            and fixture.get("type")
        }
    )
    # Every real fixture carries reference or hidden evaluator material.  A
    # caller cannot opt out merely by forgetting the explicit flag.
    requires_evaluator_isolation = bool(
        requires_evaluator_isolation
        or (config.provider != "fake" and fixture_types)
    )
    planned_strata = {
        difficulty: sum(
            1 for task in tasks if _task_difficulty(task) == difficulty
        )
        for difficulty in ("simple", "medium")
    }
    formal_schedule_complete = (
        planned_strata
        == {
            "simple": _FORMAL_STRATUM_SIZE,
            "medium": _FORMAL_STRATUM_SIZE,
        }
        and not config.task_ids
        and config.max_tasks is None
        and not config.calibration_only
    )
    plan: dict[str, object] = {
        "schema_version": 2 if requires_evaluator_isolation else 1,
        "config_hash": config.hash(),
        "suite": {
            "path": str(config.suite_path.resolve()),
            "file_sha256": suite_file_sha256,
            "unsealed": not bool(sealed_manifest_sha256),
            "sealed_manifest_sha256": sealed_manifest_sha256,
            "sealed_manifest_file_sha256": sealed_manifest_file_sha256,
            "task_inputs": task_input_receipts or [],
            "fixture_types": fixture_types,
            "planned_strata": planned_strata,
            "formal_schedule_complete": formal_schedule_complete,
            "seal_approved": seal_approved,
            "requires_evaluator_isolation": requires_evaluator_isolation,
            "formal_eligible": (
                bool(sealed_manifest_sha256)
                and seal_approved
                and not config.allow_unsealed
                and config.provider != "fake"
                and not config.skip_preflight
                and formal_schedule_complete
                and bool(fixture_types)
                and requires_evaluator_isolation
                and (
                    not requires_evaluator_isolation
                    or isolation_block_is_valid(isolation)
                )
            ),
        },
        "schedule": [
            {
                "task_id": task["id"],
                "difficulty": _task_difficulty(task),
                "order": orders[task["id"]],
                "arms": ["automatic", "forced_full"],
            }
            for task in tasks
        ],
    }
    if requires_evaluator_isolation:
        plan["isolation"] = isolation or {}
    return {"plan": plan, "plan_sha256": _canonical_digest(plan)}


def _validate_plan_receipt(
    config: ExperimentConfig, receipt: dict[str, Any]
) -> dict[str, Any]:
    plan = receipt.get("plan")
    if not isinstance(plan, dict):
        raise ValueError("experiment plan receipt has no plan object")
    if receipt.get("plan_sha256") != _canonical_digest(plan):
        raise ValueError("experiment plan digest mismatch")
    if plan.get("config_hash") != config.hash():
        raise ValueError("experiment plan config hash mismatch")
    schedule = plan.get("schedule")
    if not isinstance(schedule, list):
        raise ValueError("experiment plan has no schedule")
    task_ids = [entry.get("task_id") for entry in schedule]
    if any(not isinstance(task_id, str) for task_id in task_ids):
        raise ValueError("experiment plan contains an invalid task id")
    if len(task_ids) != len(set(task_ids)):
        raise ValueError("experiment plan contains duplicate task ids")
    for entry in schedule:
        if entry.get("arms") != ["automatic", "forced_full"]:
            raise ValueError("experiment plan contains an invalid paired schedule")
        if entry.get("difficulty") not in {"simple", "medium"}:
            raise ValueError("experiment plan contains an invalid difficulty")
        if entry.get("order") not in {"AB", "BA"}:
            raise ValueError("experiment plan contains an invalid crossover order")
    suite = plan.get("suite")
    if not isinstance(suite, dict):
        raise ValueError("experiment plan has no suite provenance")
    requires_isolation = suite.get("requires_evaluator_isolation") is True
    schedule_strata = {
        difficulty: sum(
            1 for entry in schedule if entry["difficulty"] == difficulty
        )
        for difficulty in ("simple", "medium")
    }
    expected_schedule_complete = (
        schedule_strata
        == {
            "simple": _FORMAL_STRATUM_SIZE,
            "medium": _FORMAL_STRATUM_SIZE,
        }
        and not config.task_ids
        and config.max_tasks is None
        and not config.calibration_only
    )
    legacy_without_schedule_contract = (
        plan.get("schema_version") == 1
        and "planned_strata" not in suite
        and "formal_schedule_complete" not in suite
    )
    if not legacy_without_schedule_contract:
        if suite.get("planned_strata") != schedule_strata:
            raise ValueError("experiment plan stratum counts are inconsistent")
        if suite.get("formal_schedule_complete") is not expected_schedule_complete:
            raise ValueError("experiment plan formal schedule is inconsistent")
    if requires_isolation:
        if plan.get("schema_version") != 2:
            raise ValueError("experiment plan isolation requires schema version 2")
        if not isolation_block_is_valid(plan.get("isolation")):
            raise ValueError("experiment plan has invalid evaluator isolation")
    elif plan.get("schema_version") != 1:
        raise ValueError("experiment plan has an unsupported schema version")
    expected_formal_eligibility = (
        bool(suite.get("sealed_manifest_sha256"))
        and suite.get("seal_approved") is True
        and not config.allow_unsealed
        and config.provider != "fake"
        and not config.skip_preflight
        and expected_schedule_complete
        and bool(suite.get("fixture_types"))
        and requires_isolation
        and (not requires_isolation or isolation_block_is_valid(plan.get("isolation")))
    )
    legacy_without_fixture_provenance = (
        config.provider != "fake" and "fixture_types" not in suite
    )
    if (
        not legacy_without_fixture_provenance
        and not legacy_without_schedule_contract
        and suite.get("formal_eligible") is not expected_formal_eligibility
    ):
        raise ValueError("experiment plan formal eligibility is inconsistent")
    return plan


def _load_plan_receipt(config: ExperimentConfig) -> dict[str, Any]:
    path = config.output_dir / "plan.json"
    if not path.exists():
        raise FileNotFoundError(f"No immutable experiment plan at {path}")
    receipt = json.loads(path.read_text())
    _validate_plan_receipt(config, receipt)
    return cast(dict[str, Any], receipt)


def _save_plan_receipt(
    config: ExperimentConfig, receipt: dict[str, object]
) -> None:
    path = config.output_dir / "plan.json"
    if path.exists():
        raise FileExistsError(f"Refusing to overwrite experiment plan at {path}")
    _write_text_atomic(path, json.dumps(receipt, indent=2))


def execute_paired_run(
    task: dict[str, Any],
    order: Literal["AB", "BA"],
    config: ExperimentConfig,
    cache: RepoCache,
    qqcode_config: Config,
    output_dir: Path,
    sealed_manifest_sha256: str = "",
    command_isolation: ArtifactCommandIsolation | None = None,
    isolation_plan_sha256: str = "",
) -> PairedRun:
    """Execute one task in both Automatic and Forced Full modes.

    Args:
        task: Task definition dict
        order: Execution order (AB=Automatic first, BA=Forced Full first)
        config: Experiment configuration
        cache: Repository cache
        qqcode_config: QQCode configuration
        output_dir: Base output directory

    Returns:
        PairedRun with results from both modes
    """
    task_id = _safe_path_component(task["id"], field="task.id")
    difficulty = _task_difficulty(task)
    run = PairedRun(task_id=task_id, difficulty=difficulty, order=order)

    # Establish a trusted runtime before reading evaluator material. Isolated
    # formal runs may only reuse a matching pre-provisioned runtime: package
    # installers execute third-party build code and are not permitted to run on
    # the host while hidden/reference artifacts exist.
    try:
        if command_isolation is not None:
            venv_python = _ensure_venv(
                task,
                output_dir / "venvs",
                allow_create=False,
            )
            fixture = _fetch_fixture(task, cache)
        else:
            fixture = _fetch_fixture(task, cache)
            venv_python = _ensure_venv(task, output_dir / "venvs")
    except Exception as e:
        error_msg = f"Fixture preparation failed: {e}"
        run.automatic_error = error_msg
        run.forced_full_error = error_msg
        return run

    modes: list[tuple[str, str]] = [
        ("automatic", "automatic"),
        ("full", "forced_full"),
    ]
    if order == "BA":
        modes = list(reversed(modes))

    cycle = 1
    for mode_label, field_prefix in modes:
        try:
            # Create run directory
            run_dir = output_dir / "runs" / f"{task_id}_{mode_label}_{order}"
            run_dir.mkdir(parents=True, exist_ok=True)

            # Execute using existing infrastructure
            # NOTE: This will call the real model - should only run when authorized
            record = _run_one(
                task=task,
                fixture=fixture,
                mode_label=mode_label,
                order=order,
                cycle=cycle,
                cache=cache,
                venv_python=venv_python,
                run_dir=run_dir,
                config=qqcode_config,
                execute=True,  # Run agent, not just verify fixture
                model=config.model,
                provider=config.provider,
                reasoning_effort=config.reasoning_effort,
                sealed_manifest_sha256=sealed_manifest_sha256,
                command_isolation=command_isolation,
                isolation_plan_sha256=isolation_plan_sha256,
            )

            if field_prefix == "automatic":
                run.automatic_record = record
            else:
                run.forced_full_record = record

        except Exception as e:
            error_msg = f"{type(e).__name__}: {e}"
            if field_prefix == "automatic":
                run.automatic_error = error_msg
            else:
                run.forced_full_error = error_msg

    return run


class PreflightError(RuntimeError):
    """Raised when one or more tasks fail preflight checks.

    The experiment is aborted before any agent runs are started; failure
    receipts are already written to disk by the caller.
    """

    def __init__(self, failed_task_ids: list[str]) -> None:
        n = len(failed_task_ids)
        sample = ", ".join(failed_task_ids[:5])
        suffix = " ..." if n > 5 else ""
        super().__init__(
            f"{n} task(s) failed preflight — batch aborted. "
            f"Failed IDs: {sample}{suffix}"
        )
        self.failed_task_ids = failed_task_ids


def run_preflight_phase(
    tasks: list[dict[str, Any]],
    config: ExperimentConfig,
    cache: RepoCache,
    qqcode_config: Config,
    sealed_manifest_sha256: str = "",
    command_isolation: ArtifactCommandIsolation | None = None,
    isolation_plan_sha256: str = "",
) -> list[RunRecord]:
    """Verify fixtures for every task before spending on agent runs.

    Each task is checked with execute=False: the baseline suite must fail
    (confirming the bug is present) and the reference patch must pass.
    Returns all records regardless of outcome so the caller can save
    receipts before deciding whether to abort.
    """
    venv_dir = config.output_dir / "venvs"
    preflight_dir = config.output_dir / "preflight"
    records: list[RunRecord] = []

    for i, task in enumerate(tasks, 1):
        task_id = _safe_path_component(task["id"], field="task.id")
        print(f"  preflight [{i}/{len(tasks)}] {task_id}", flush=True)
        run_dir = preflight_dir / task_id
        run_dir.mkdir(parents=True, exist_ok=True)

        try:
            if command_isolation is not None:
                venv_python = _ensure_venv(
                    task,
                    venv_dir,
                    allow_create=False,
                )
                fixture = _fetch_fixture(task, cache)
            else:
                fixture = _fetch_fixture(task, cache)
                venv_python = _ensure_venv(task, venv_dir)
        except Exception as exc:
            # Fixture preparation itself failed — manufacture a failing record
            # so the receipt accurately reflects what went wrong.
            rec = RunRecord(
                task_id=task_id,
                category=_task_difficulty(task),
                mode="preflight",
                order="preflight",
                cycle=0,
                agent_success=False,
                mode_used="preflight",
                finish_reason="fixture_error",
                fastpath_attempted=False,
                fastpath_success=False,
                turns_used=0,
                tokens_total=0,
                tokens_routing=0,
                tokens_fastpath=0,
                tokens_fullagent=0,
                tokens_subagent=0,
                duration_ms=0.0,
                behavioral_complete=False,
                acceptance_output="",
                error=f"fixture prep failed: {exc}",
                incident_type="environment",
                preflight_ready=False,
                baseline_failed=None,
                reference_passed=None,
                sealed_manifest_sha256=sealed_manifest_sha256,
                preflight_plan_sha256=isolation_plan_sha256,
            )
            records.append(rec)
            continue

        rec = _run_one(
            task=task,
            fixture=fixture,
            mode_label="preflight",
            order="preflight",
            cycle=0,
            cache=cache,
            venv_python=venv_python,
            run_dir=run_dir,
            config=qqcode_config,
            execute=False,
            sealed_manifest_sha256=sealed_manifest_sha256,
            command_isolation=command_isolation,
            isolation_plan_sha256=isolation_plan_sha256,
        )
        records.append(rec)

    return records


def save_preflight_receipts(config: ExperimentConfig, records: list[RunRecord]) -> Path:
    """Persist preflight records as JSONL so failures are auditable after abort."""
    path = config.output_dir / "preflight_receipts.jsonl"
    config.output_dir.mkdir(parents=True, exist_ok=True)
    payload = "".join(json.dumps(rec.to_dict()) + "\n" for rec in records)
    _write_text_atomic(path, payload)
    return path


def _write_text_atomic(path: Path, content: str) -> None:
    """Replace one receipt atomically so interruption cannot leave half JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w",
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
        delete=False,
    ) as handle:
        handle.write(content)
        temporary = Path(handle.name)
    temporary.replace(path)


def _claim_output(config: ExperimentConfig) -> None:
    """Atomically claim an output directory before provisioning or API calls."""
    config.output_dir.mkdir(parents=True, exist_ok=True)
    claim = config.output_dir / ".experiment.lock"
    try:
        with claim.open("x") as handle:
            handle.write(config.hash() + "\n")
    except FileExistsError as exc:
        raise FileExistsError(
            f"Experiment output is already claimed: {claim}"
        ) from exc


def _ensure_fresh_output(config: ExperimentConfig) -> None:
    existing = [
        name for name in _RECEIPT_FILENAMES if (config.output_dir / name).exists()
    ]
    if existing:
        raise FileExistsError(
            "Refusing to overwrite existing experiment receipt(s): "
            + ", ".join(existing)
        )
    for directory_name in ("runs", "preflight"):
        directory = config.output_dir / directory_name
        if directory.exists() and any(directory.iterdir()):
            raise FileExistsError(
                f"Refusing to overwrite existing experiment artifacts in {directory}"
            )


def validate_saved_config(config: ExperimentConfig) -> None:
    """Refuse analyze-only relabeling with a different experiment config."""
    path = config.output_dir / "config.json"
    if not path.exists():
        raise FileNotFoundError(f"No saved experiment config at {path}")
    saved = json.loads(path.read_text())
    saved.setdefault("task_ids", [])
    saved.setdefault("max_tasks", None)
    saved.setdefault("calibration_only", False)
    saved.setdefault("skip_preflight", False)
    saved.setdefault("allow_unsealed", False)
    saved["output_dir"] = str(Path(saved["output_dir"]).resolve())
    if saved != config.to_dict():
        raise ValueError(
            "Analyze-only configuration does not match saved config.json"
        )


def save_analysis(path: Path, analysis: dict[str, Any]) -> None:
    """Write a new analysis or verify an existing receipt without replacing it."""
    if path.exists():
        if json.loads(path.read_text()) != analysis:
            raise FileExistsError(
                f"Refusing to overwrite different analysis receipt at {path}"
            )
        return
    _write_text_atomic(path, json.dumps(analysis, indent=2))


def run_experiment(config: ExperimentConfig) -> list[PairedRun]:
    """Execute full paired experiment.

    Args:
        config: Experiment configuration

    Returns:
        List of PairedRun results
    """
    _ensure_fresh_output(config)

    tasks, task_inputs, lifecycles = _load_task_bundle(config.suite_path)
    refusing = suite_lifecycle.refusals(
        lifecycles, suite_lifecycle.OPERATION_EXECUTE
    )
    if refusing:
        raise ValueError(
            suite_lifecycle.format_refusal(
                suite_lifecycle.OPERATION_EXECUTE, refusing
            )
        )
    violations = task_contract.validate_task_contracts(
        tasks, suite_default=suite_schema_default(config.suite_path)
    )
    if violations:
        raise ValueError(task_contract.format_violations(violations))
    for task in tasks:
        _safe_path_component(task.get("id"), field="task.id")
        fixture = task.get("fixture")
        if isinstance(fixture, dict):
            _safe_path_component(
                fixture.get("runtime_key", "default"),
                field=f"{task['id']}.fixture.runtime_key",
            )
    provenance = _suite_provenance(config, tasks)
    tasks = _select_tasks(tasks, config)
    requires_evaluator_isolation = bool(
        tasks and config.provider != "fake"
    )
    command_isolation: ArtifactCommandIsolation | None = None
    if requires_evaluator_isolation:
        # Claim first so the probe can create only random, O_EXCL-owned files
        # inside an experiment directory no competing process may use.
        _claim_output(config)
        # Capability-probe the resolved OS boundary before provisioning
        # repositories, loading provider credentials, or making
        # any model call. Unsupported hosts fail closed and leave the ownership
        # receipt behind so a later invocation cannot overwrite the failed run.
        command_isolation = resolve_artifact_isolation(
            output_root=config.output_dir,
            protected_paths=task_inputs,
            runtime_roots=(config.output_dir / "venvs",),
        )

    # Freeze the exact selected schedule and suite identity before any fixture
    # provisioning or provider initialization.
    orders = assign_orders_by_difficulty(tasks, config.order_seed)
    plan_receipt = _build_plan_receipt(
        config,
        tasks,
        orders,
        suite_file_sha256=cast(str, provenance["file_sha256"]),
        sealed_manifest_sha256=cast(
            str, provenance["sealed_manifest_sha256"]
        ),
        sealed_manifest_file_sha256=cast(
            str, provenance["sealed_manifest_file_sha256"]
        ),
        task_input_receipts=[
            {
                "path": str(path.resolve()),
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
            for path in task_inputs
        ],
        seal_approved=bool(provenance["seal_approved"]),
        requires_evaluator_isolation=requires_evaluator_isolation,
        isolation=(
            command_isolation.receipt()
            if command_isolation is not None
            else None
        ),
    )
    if not requires_evaluator_isolation:
        _claim_output(config)
    _save_plan_receipt(config, plan_receipt)

    # Establish an ownership/config receipt before provisioning or model calls.
    # A killed run will therefore be rejected rather than silently resumed or
    # overwritten by a later invocation.
    save_results(config, [])

    # Initialize infrastructure
    cache = RepoCache(config.output_dir / "repos")
    qqcode_config = Config.from_env()

    # Preflight: verify all fixtures before spending on agent runs.
    # Any failure aborts the batch and preserves receipts on disk.
    if not config.skip_preflight:
        print(f"Running preflight checks for {len(tasks)} task(s)...")
        preflight_records = run_preflight_phase(
            tasks,
            config,
            cache,
            qqcode_config,
            cast(str, provenance["sealed_manifest_sha256"]),
            command_isolation,
            cast(str, plan_receipt["plan_sha256"]),
        )
        receipts_path = save_preflight_receipts(config, preflight_records)
        failed_ids = [r.task_id for r in preflight_records if not r.preflight_ready]
        if failed_ids:
            print(
                f"\nPreflight FAILED for {len(failed_ids)} task(s). "
                f"Receipts saved to: {receipts_path}",
                file=sys.stderr,
            )
            raise PreflightError(failed_ids)
        print(f"✓ All {len(tasks)} task(s) passed preflight")

    # Execute paired runs
    results: list[PairedRun] = []
    for i, task in enumerate(tasks, 1):
        task_id = task["id"]
        difficulty = _task_difficulty(task)
        order = orders[task_id]

        print(f"[{i}/{len(tasks)}] Running {task_id} ({difficulty}, {order})")

        paired_run = execute_paired_run(
            task=task,
            order=order,
            config=config,
            cache=cache,
            qqcode_config=qqcode_config,
            output_dir=config.output_dir,
            sealed_manifest_sha256=cast(
                str, provenance["sealed_manifest_sha256"]
            ),
            command_isolation=command_isolation,
            isolation_plan_sha256=cast(str, plan_receipt["plan_sha256"]),
        )
        results.append(paired_run)

        # Save intermediate results
        save_results(config, results)

    return results


def save_results(config: ExperimentConfig, results: list[PairedRun]) -> None:
    """Save paired run results to disk.

    Args:
        config: Experiment configuration
        results: List of paired runs
    """
    config.output_dir.mkdir(parents=True, exist_ok=True)

    # Save configuration
    config_path = config.output_dir / "config.json"
    _write_text_atomic(config_path, json.dumps(config.to_dict(), indent=2))

    # Save results
    results_path = config.output_dir / "paired_runs.jsonl"
    payload = "".join(
        json.dumps(_paired_run_to_dict(run)) + "\n" for run in results
    )
    _write_text_atomic(results_path, payload)


def load_results(results_path: Path) -> list[PairedRun]:
    """Load paired run results from JSONL file.

    Args:
        results_path: Path to paired_runs.jsonl

    Returns:
        List of PairedRun objects
    """
    results: list[PairedRun] = []
    with results_path.open("r") as f:
        for line in f:
            if not line.strip():
                continue
            data = json.loads(line)

            # Reconstruct RunRecord from dict
            auto_record = None
            if data.get("automatic"):
                auto_record = RunRecord(**data["automatic"])

            forced_record = None
            if data.get("forced_full"):
                forced_record = RunRecord(**data["forced_full"])

            results.append(
                PairedRun(
                    task_id=data["task_id"],
                    difficulty=data["difficulty"],
                    order=data["order"],
                    automatic_record=auto_record,
                    forced_full_record=forced_record,
                    automatic_error=data.get("automatic_error"),
                    forced_full_error=data.get("forced_full_error"),
                )
            )

    return results


def _paired_run_to_dict(run: PairedRun) -> dict[str, Any]:
    """Convert PairedRun to JSON-serializable dict."""
    return {
        "task_id": run.task_id,
        "difficulty": run.difficulty,
        "order": run.order,
        "automatic": run.automatic_record.to_dict()
        if run.automatic_record
        else None,
        "forced_full": run.forced_full_record.to_dict()
        if run.forced_full_record
        else None,
        "automatic_error": run.automatic_error,
        "forced_full_error": run.forced_full_error,
    }


def _audit_dict(audit: Any) -> dict[str, object]:
    return {
        "planned_count": audit.planned_count,
        "actual_count": audit.actual_count,
        "missing_ids": sorted(audit.missing_ids),
        "extra_ids": sorted(audit.extra_ids),
        "duplicate_ids": sorted(audit.duplicate_ids),
        "is_complete": audit.is_complete,
    }


def _isolation_attestation_error(
    record: RunRecord,
    *,
    expected_arm_id: str,
    plan_sha256: str,
    isolation: dict[str, Any],
) -> str | None:
    attestation = record.isolation_attestation
    if not isinstance(attestation, dict) or not attestation:
        return "missing evaluator isolation attestation"
    expected = {
        "status": "verified",
        "plan_sha256": plan_sha256,
        "arm_id": expected_arm_id,
        "protocol": isolation.get("protocol"),
        "backend": isolation.get("backend"),
        "policy_sha256": isolation.get("policy_sha256"),
        "backend_executable_sha256": isolation.get(
            "backend_executable_sha256"
        ),
        "host_os_version": isolation.get("host_os_version"),
        "generation_closed_before_evaluation": True,
        "standalone_git": True,
    }
    for field, value in expected.items():
        if attestation.get(field) != value:
            return f"evaluator isolation attestation {field} mismatch"
    digest = attestation.get("candidate_sha256")
    if (
        not isinstance(digest, str)
        or len(digest) != 64
        or any(ch not in "0123456789abcdef" for ch in digest)
    ):
        return "evaluator isolation attestation has invalid candidate digest"
    if attestation.get("evaluated_candidate_sha256") != digest:
        return "evaluator isolation attestation evaluated candidate mismatch"
    return None


def _preflight_receipt_errors(
    config: ExperimentConfig,
    schedule: list[dict[str, Any]],
    *,
    expected_seal: str,
    plan_sha256: str,
    isolation: dict[str, Any] | None,
) -> list[str]:
    """Audit durable baseline-fail/reference-pass evidence for formal replay."""
    path = config.output_dir / "preflight_receipts.jsonl"
    if not path.is_file():
        return ["missing preflight receipt"]
    records: list[RunRecord] = []
    try:
        for line in path.read_text().splitlines():
            if line.strip():
                records.append(RunRecord(**json.loads(line)))
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        return [f"invalid preflight receipt: {exc}"]

    planned_ids = {str(entry["task_id"]) for entry in schedule}
    audit = audit_batch_completeness(
        planned_ids, [record.task_id for record in records]
    )
    errors: list[str] = []
    if not audit.is_complete:
        errors.append("preflight task receipts do not match the frozen schedule")
    for record in records:
        if record.task_id not in planned_ids:
            continue
        if (
            record.mode != "preflight"
            or record.mode_used != "preflight"
            or record.order != "preflight"
            or record.cycle != 0
        ):
            errors.append(f"{record.task_id}: invalid preflight identity")
        if record.sealed_manifest_sha256 != expected_seal:
            errors.append(f"{record.task_id}: preflight seal digest mismatch")
        if record.preflight_plan_sha256 != plan_sha256:
            errors.append(f"{record.task_id}: preflight plan digest mismatch")
        if isolation is not None:
            attestation = record.isolation_attestation
            expected = {
                "status": "preflight_verified",
                "plan_sha256": plan_sha256,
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
            for field, value in expected.items():
                if attestation.get(field) != value:
                    errors.append(
                        f"{record.task_id}: preflight isolation {field} mismatch"
                    )
        if not (
            record.preflight_ready is True
            and record.baseline_failed is True
            and record.reference_passed is True
            and record.behavioral_complete is True
            and record.incident_type is None
            and not record.error
        ):
            errors.append(f"{record.task_id}: preflight was not ready")
    return errors


def analyze_results(
    config: ExperimentConfig,
    results: list[PairedRun],
    plan_receipt: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Analyze paired results and compute statistics.

    Args:
        config: Experiment configuration
        results: List of paired runs

    Returns:
        Analysis report dict with completion rates, cost savings, and false positive rate
    """
    # Separate by difficulty
    simple_runs = [r for r in results if r.difficulty == "simple"]
    medium_runs = [r for r in results if r.difficulty == "medium"]

    plan_error: str | None = None
    try:
        receipt = plan_receipt or _load_plan_receipt(config)
        plan = _validate_plan_receipt(config, receipt)
        schedule = cast(list[dict[str, Any]], plan["schedule"])
    except (FileNotFoundError, json.JSONDecodeError, ValueError, TypeError) as exc:
        plan_error = str(exc)
        receipt = None
        schedule = []
    plan_valid = plan_error is None

    planned_ids = {entry["task_id"] for entry in schedule}
    batch_audit = audit_batch_completeness(
        planned_ids, [run.task_id for run in results]
    )
    planned_auto_arms = {
        f"{entry['task_id']}:automatic" for entry in schedule
    }
    planned_paired_arms = planned_auto_arms | {
        f"{entry['task_id']}:forced_full" for entry in schedule
    }
    actual_auto_arms = [
        f"{run.automatic_record.task_id}:automatic"
        for run in results
        if run.automatic_record is not None
    ]
    actual_paired_arms = [
        *actual_auto_arms,
        *(
            f"{run.forced_full_record.task_id}:forced_full"
            for run in results
            if run.forced_full_record is not None
        ),
    ]
    automatic_arm_audit = audit_batch_completeness(
        planned_auto_arms, actual_auto_arms
    )
    paired_arm_audit = audit_batch_completeness(
        planned_paired_arms, actual_paired_arms
    )
    schedule_by_id = {entry["task_id"]: entry for entry in schedule}
    expected_seal = ""
    plan_receipt_sha256 = ""
    formal_eligible = False
    expected_isolation: dict[str, Any] = {}
    isolation_required = False
    if receipt:
        plan_receipt_sha256 = str(receipt.get("plan_sha256", ""))
        plan_suite = cast(dict[str, Any], plan.get("suite", {}))
        expected_seal = str(plan_suite.get("sealed_manifest_sha256", ""))
        formal_eligible = (
            plan_suite.get("formal_eligible") is True
            and plan_suite.get("formal_schedule_complete") is True
            and "planned_strata" in plan_suite
            and not (
                config.provider != "fake"
                and "fixture_types" not in plan_suite
            )
        )
        isolation_required = (
            plan_suite.get("requires_evaluator_isolation") is True
        )
        if isolation_required:
            expected_isolation = cast(
                dict[str, Any], plan.get("isolation", {})
            )
    automatic_receipt_errors: list[str] = []
    forced_receipt_errors: list[str] = []
    preflight_receipt_errors: list[str] = []
    if plan_valid and schedule and not config.skip_preflight:
        preflight_receipt_errors = _preflight_receipt_errors(
            config,
            schedule,
            expected_seal=expected_seal,
            plan_sha256=plan_receipt_sha256,
            isolation=expected_isolation if isolation_required else None,
        )
    for run in results:
        scheduled = schedule_by_id.get(run.task_id)
        if scheduled is None:
            continue
        if run.difficulty != scheduled["difficulty"]:
            automatic_receipt_errors.append(
                f"{run.task_id}: paired difficulty does not match plan"
            )
        if run.order != scheduled["order"]:
            automatic_receipt_errors.append(
                f"{run.task_id}: paired order does not match plan"
            )
        if run.automatic_record is not None:
            record = run.automatic_record
            if record.task_id != run.task_id or record.mode != "automatic":
                automatic_receipt_errors.append(
                    f"{run.task_id}: invalid Automatic arm identity"
                )
            if record.sealed_manifest_sha256 != expected_seal:
                automatic_receipt_errors.append(
                    f"{run.task_id}: Automatic arm seal digest mismatch"
                )
            if isolation_required:
                error = _isolation_attestation_error(
                    record,
                    expected_arm_id=(
                        f"{run.task_id}:automatic:{run.order}"
                    ),
                    plan_sha256=plan_receipt_sha256,
                    isolation=expected_isolation,
                )
                if error:
                    automatic_receipt_errors.append(
                        f"{run.task_id}: {error}"
                    )
        if run.forced_full_record is not None:
            record = run.forced_full_record
            if record.task_id != run.task_id or record.mode != "full":
                forced_receipt_errors.append(
                    f"{run.task_id}: invalid Forced Full arm identity"
                )
            if record.sealed_manifest_sha256 != expected_seal:
                forced_receipt_errors.append(
                    f"{run.task_id}: Forced Full arm seal digest mismatch"
                )
            if isolation_required:
                error = _isolation_attestation_error(
                    record,
                    expected_arm_id=f"{run.task_id}:full:{run.order}",
                    plan_sha256=plan_receipt_sha256,
                    isolation=expected_isolation,
                )
                if error:
                    forced_receipt_errors.append(
                        f"{run.task_id}: {error}"
                    )
    clean_pair_count = sum(
        1
        for run in results
        if run.automatic_record is not None
        and run.forced_full_record is not None
        and run.automatic_record.incident_type is None
        and run.forced_full_record.incident_type is None
    )
    clean_terminal_count = sum(
        1
        for run in results
        if run.automatic_record is not None
        and run.automatic_record.incident_type is None
        and run.automatic_record.mode_used == "fastpath"
        and run.automatic_record.finish_reason == "fastpath_ok"
    )
    planned_by_difficulty = {
        difficulty: sum(
            1 for entry in schedule if entry["difficulty"] == difficulty
        )
        for difficulty in ("simple", "medium")
    }
    clean_by_difficulty = {
        difficulty: sum(
            1
            for run in results
            if run.difficulty == difficulty
            and run.automatic_record is not None
            and run.forced_full_record is not None
            and run.automatic_record.incident_type is None
            and run.forced_full_record.incident_type is None
        )
        for difficulty in ("simple", "medium")
    }
    paired_clean_coverage = {
        difficulty: {
            "planned": planned_by_difficulty[difficulty],
            "clean_pairs": clean_by_difficulty[difficulty],
            "rate": (
                clean_by_difficulty[difficulty]
                / planned_by_difficulty[difficulty]
                if planned_by_difficulty[difficulty]
                else None
            ),
            "meets_minimum": (
                clean_by_difficulty[difficulty]
                / planned_by_difficulty[difficulty]
                >= 0.90
                if planned_by_difficulty[difficulty]
                else False
            ),
        }
        for difficulty in ("simple", "medium")
    }
    coverage_valid = all(
        details["meets_minimum"] is True
        for details in paired_clean_coverage.values()
    )
    paired_gates_valid = (
        plan_valid
        and formal_eligible
        and batch_audit.is_complete
        and paired_arm_audit.is_complete
        and not preflight_receipt_errors
        and not automatic_receipt_errors
        and not forced_receipt_errors
        and clean_pair_count > 0
        and coverage_valid
    )
    false_positive_gate_valid = (
        plan_valid
        and formal_eligible
        and batch_audit.is_complete
        and automatic_arm_audit.is_complete
        and not preflight_receipt_errors
        and not automatic_receipt_errors
        and clean_terminal_count > 0
    )

    report: dict[str, Any] = {
        "config_hash": config.hash(),
        "plan_sha256": receipt.get("plan_sha256") if receipt else None,
        "total_pairs": len(results),
        "gated_verdict_valid": (
            paired_gates_valid and false_positive_gate_valid
        ),
        "gate_validity": {
            "completion_and_cost": paired_gates_valid,
            "false_positive": false_positive_gate_valid,
        },
        "formal_eligible": formal_eligible,
        "evaluator_isolation": {
            "required": isolation_required,
            "plan": expected_isolation if isolation_required else None,
        },
        "batch_audit": _audit_dict(batch_audit),
        "automatic_arm_audit": _audit_dict(automatic_arm_audit),
        "paired_arm_audit": _audit_dict(paired_arm_audit),
        "paired_clean_coverage": paired_clean_coverage,
        "receipt_contract_audit": {
            "preflight_errors": preflight_receipt_errors,
            "automatic_errors": automatic_receipt_errors,
            "forced_full_errors": forced_receipt_errors,
            "is_valid": not preflight_receipt_errors
            and not automatic_receipt_errors
            and not forced_receipt_errors,
        },
        "combined": _analyze_stratum(simple_runs + medium_runs),
        "simple": _analyze_stratum(simple_runs),
        "medium": _analyze_stratum(medium_runs),
    }

    if not paired_gates_valid:
        for stratum in ("combined", "simple", "medium"):
            section = report[stratum]
            if "completion" in section:
                section["completion"]["non_inferior"] = None
            if "cost_savings" in section:
                section["cost_savings"]["significantly_positive"] = None
    if not false_positive_gate_valid:
        for stratum in ("combined", "simple", "medium"):
            section = report[stratum]
            if section.get("false_positive") is not None:
                section["false_positive"]["acceptable"] = None
    invalid_reasons = []
    if plan_error:
        invalid_reasons.append(f"invalid or missing plan receipt: {plan_error}")
    if plan_valid and not formal_eligible:
        invalid_reasons.append(
            "exploratory or unapproved suite is not eligible for formal gates"
        )
    if not batch_audit.is_complete:
        invalid_reasons.append("task receipts do not match the frozen schedule")
    if not paired_arm_audit.is_complete:
        invalid_reasons.append("one or more scheduled paired arms are missing")
    if not automatic_arm_audit.is_complete:
        invalid_reasons.append("one or more scheduled Automatic arms are missing")
    if automatic_receipt_errors or forced_receipt_errors:
        invalid_reasons.append("one or more arm receipts violate the frozen plan")
    if preflight_receipt_errors:
        invalid_reasons.append("preflight receipts do not prove fixture readiness")
    if formal_eligible and clean_pair_count == 0:
        invalid_reasons.append("no clean complete pair is available for Gates 1 and 2")
    if formal_eligible and not coverage_valid:
        invalid_reasons.append(
            "one or more main strata have paired-clean coverage below 90%"
        )
    if formal_eligible and clean_terminal_count == 0:
        invalid_reasons.append("no clean terminal FastPath is available for Gate 3")
    if invalid_reasons:
        report["invalid_reason"] = "; ".join(invalid_reasons)

    return report


def _analyze_stratum(runs: list[PairedRun]) -> dict[str, Any]:
    """Analyze one difficulty stratum."""
    # Gates 1 and 2 need two clean arms. Gate 3 and path attribution need only
    # the clean Automatic arm, so a missing/incident Forced Full run must not
    # erase a terminal FastPath observation.
    complete = [
        r
        for r in runs
        if r.automatic_record
        and r.forced_full_record
        and r.automatic_record.incident_type is None
        and r.forced_full_record.incident_type is None
    ]
    clean_auto = [
        r.automatic_record
        for r in runs
        if r.automatic_record and r.automatic_record.incident_type is None
    ]

    terminal = [
        record
        for record in clean_auto
        if record.mode_used == "fastpath" and record.finish_reason == "fastpath_ok"
    ]
    direct = [
        record
        for record in clean_auto
        if record.mode_used == "fullagent" and not record.fastpath_attempted
    ]
    fallback = [
        record
        for record in clean_auto
        if record.mode_used == "fullagent" and record.fastpath_attempted
    ]
    routed = {id(record) for record in terminal + direct + fallback}
    paths = {
        "terminal_fastpath": {
            "attempted": len(terminal),
            "completed": sum(record.behavioral_complete for record in terminal),
        },
        "direct_fullagent": {
            "attempted": len(direct),
            "completed": sum(record.behavioral_complete for record in direct),
        },
        "fallback_fullagent": {
            "attempted": len(fallback),
            "completed": sum(record.behavioral_complete for record in fallback),
        },
        "routing_errors": sum(id(record) not in routed for record in clean_auto),
    }

    n_terminal = len(terminal)
    n_fp = sum(not record.behavioral_complete for record in terminal)
    fp_result = (
        exact_binomial_fp_upper_bound(n_terminal, n_fp)
        if n_terminal > 0
        else None
    )
    false_positive = {
        "terminal_attempts": n_terminal,
        "false_positives": n_fp,
        "rate_pct": fp_result.observed_rate * 100 if fp_result else None,
        "upper_bound_pct": fp_result.ci_upper * 100 if fp_result else None,
        "acceptable": fp_result.acceptable if fp_result else None,
    } if n_terminal > 0 else None

    if not complete:
        return {
            "n_pairs": 0,
            "error": "No clean complete pairs",
            "paths": paths,
            "false_positive": false_positive,
        }

    # Extract completion flags
    automatic_records: list[RunRecord] = []
    forced_records: list[RunRecord] = []
    for run in complete:
        assert run.automatic_record is not None
        assert run.forced_full_record is not None
        automatic_records.append(run.automatic_record)
        forced_records.append(run.forced_full_record)
    auto_complete = [record.behavioral_complete for record in automatic_records]
    forced_complete = [record.behavioral_complete for record in forced_records]

    # Extract model call counts for cost savings gate (gate 2: reduce model calls).
    auto_calls = [record.model_calls for record in automatic_records]
    forced_calls = [record.model_calls for record in forced_records]

    # Compute three gates
    completion_result = paired_risk_difference_ci(auto_complete, forced_complete)
    cost_result = paired_bootstrap_cost_saving(auto_calls, forced_calls)

    return {
        "n_pairs": len(complete),
        "paths": paths,
        "completion": {
            "automatic_rate": completion_result.automatic_successes / completion_result.n_pairs * 100,
            "forced_rate": completion_result.forced_successes / completion_result.n_pairs * 100,
            "risk_difference_pp": completion_result.risk_difference,
            "ci_lower_pp": completion_result.ci_lower,
            "non_inferior": completion_result.non_inferior,
        },
        "cost_savings": {
            "observed_saving_frac": cost_result.observed_saving,
            "ci_lower": cost_result.ci_lower,
            "significantly_positive": cost_result.significantly_positive,
            "total_auto_calls": cost_result.total_auto_calls,
            "total_forced_calls": cost_result.total_forced_calls,
        },
        "false_positive": false_positive,
    }


def _print_analysis(analysis: dict[str, Any]) -> None:
    """Print a human-readable summary of analyze_results() output."""
    print(f"\nExperiment config hash: {analysis['config_hash']}")
    print(f"Total pairs: {analysis['total_pairs']}")
    if not analysis.get("gated_verdict_valid", True):
        print(f"GATED VERDICT INVALID: {analysis['invalid_reason']}")

    for stratum in ("combined", "simple", "medium"):
        s = analysis.get(stratum)
        if s is None:
            continue
        print(f"\n[{stratum.upper()}] n={s.get('n_pairs', 0)}")

        paths = s.get("paths", {})
        if paths:
            print(
                "  Paths               "
                f"terminal={paths['terminal_fastpath']['attempted']}  "
                f"direct={paths['direct_fullagent']['attempted']}  "
                f"fallback={paths['fallback_fullagent']['attempted']}  "
                f"errors={paths['routing_errors']}"
            )

        if "error" in s:
            print(f"  Paired gates         —  {s['error']}")
        else:
            c = s["completion"]
            status = (
                "— INVALID"
                if c["non_inferior"] is None
                else "✓ PASS" if c["non_inferior"] else "✗ FAIL"
            )
            print(
                f"  Gate 1 completion  {status}  "
                f"auto={c['automatic_rate']:.1f}%  forced={c['forced_rate']:.1f}%  "
                f"RD={c['risk_difference_pp']:.1f}pp  CI_lower={c['ci_lower_pp']:.1f}pp"
            )

            cs = s["cost_savings"]
            status2 = (
                "— INVALID"
                if cs["significantly_positive"] is None
                else "✓ PASS" if cs["significantly_positive"] else "✗ FAIL"
            )
            saving_pct = cs["observed_saving_frac"] * 100
            print(
                f"  Gate 2 cost saving {status2}  "
                f"saving={saving_pct:.1f}%  "
                f"({cs['total_auto_calls']} vs {cs['total_forced_calls']} calls)"
            )

        fp = s.get("false_positive")
        if fp is None:
            print("  Gate 3 false-pos   —  no terminal FastPath attempts")
        else:
            status3 = (
                "— INVALID"
                if fp["acceptable"] is None
                else "✓ PASS" if fp["acceptable"] else "✗ FAIL"
            )
            print(
                f"  Gate 3 false-pos   {status3}  "
                f"n={fp['terminal_attempts']}  fp={fp['false_positives']}  "
                f"upper_bound={fp['upper_bound_pct']:.1f}%"
            )


def main() -> int:
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description="Run paired FastPath effectiveness experiment"
    )
    parser.add_argument(
        "--suite",
        type=Path,
        required=True,
        help="Path to task suite JSON",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        required=True,
        help="Output directory for results",
    )
    parser.add_argument(
        "--provider",
        default="anthropic",
        help="Model provider",
    )
    parser.add_argument(
        "--model",
        required=True,
        help="Model name",
    )
    parser.add_argument(
        "--reasoning-effort",
        default="medium",
        help="Reasoning effort level",
    )
    parser.add_argument(
        "--order-seed",
        type=int,
        default=42,
        help="Random seed for AB/BA order assignment",
    )
    parser.add_argument(
        "--task-id",
        action="append",
        default=[],
        help="Run only this task id; repeat for multiple tasks",
    )
    parser.add_argument(
        "--max-tasks",
        type=int,
        help="Maximum number of tasks to run (for testing)",
    )
    parser.add_argument(
        "--calibration-only",
        action="store_true",
        help="Run only calibration tasks",
    )
    parser.add_argument(
        "--analyze-only",
        action="store_true",
        help="Skip execution, only analyze existing results",
    )
    parser.add_argument(
        "--skip-preflight",
        action="store_true",
        help="Skip fixture preflight checks (only safe when suite was pre-verified)",
    )
    parser.add_argument(
        "--allow-unsealed",
        action="store_true",
        help=(
            "Permit a suite with no .sealed.json sidecar for disposable fake or "
            "exploratory calibration; never use for formal gated conclusions"
        ),
    )

    args = parser.parse_args()

    config = ExperimentConfig(
        suite_path=args.suite,
        output_dir=args.output_dir,
        provider=args.provider,
        model=args.model,
        reasoning_effort=args.reasoning_effort,
        order_seed=args.order_seed,
        task_ids=tuple(args.task_id),
        max_tasks=args.max_tasks,
        calibration_only=args.calibration_only,
        skip_preflight=args.skip_preflight,
        allow_unsealed=args.allow_unsealed,
    )

    print(f"Experiment config hash: {config.hash()}")

    if not args.analyze_only:
        # Execute experiment
        results = run_experiment(config)
        print(f"\nCompleted {len(results)} paired runs")
    else:
        # Load existing results
        validate_saved_config(config)
        results_path = config.output_dir / "paired_runs.jsonl"
        if not results_path.exists():
            print(f"Error: No results found at {results_path}", file=sys.stderr)
            return 1
        results = load_results(results_path)
        print(f"Loaded {len(results)} paired runs from {results_path}")

    # Analyze and report
    analysis = analyze_results(config, results)
    analysis_path = config.output_dir / "analysis.json"
    save_analysis(analysis_path, analysis)

    _print_analysis(analysis)
    print(f"\nFull analysis saved to: {analysis_path}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
