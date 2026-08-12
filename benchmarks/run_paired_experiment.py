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
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

# Import existing benchmark infrastructure
from benchmarks.qqcode_benchmark import (
    RunRecord,
    _run_one,
    _fetch_fixture,
    _ensure_venv,
    load_tasks,
    RepoCache,
)
from benchmarks.paired_statistics import (
    audit_batch_completeness,
    exact_binomial_fp_upper_bound,
    paired_bootstrap_cost_saving,
    paired_risk_difference_ci,
)
from qqcode.config import Config


@dataclass
class ExperimentConfig:
    """Configuration for a sealed paired experiment."""

    suite_path: Path
    output_dir: Path
    provider: str
    model: str
    reasoning_effort: str
    order_seed: int
    max_tasks: int | None = None
    calibration_only: bool = False
    # When True, skip fixture preflight and run agents directly. Only safe when
    # the task suite has already been verified offline.
    skip_preflight: bool = False

    def to_dict(self) -> dict:
        return {
            "suite_path": str(self.suite_path),
            "output_dir": str(self.output_dir),
            "provider": self.provider,
            "model": self.model,
            "reasoning_effort": self.reasoning_effort,
            "order_seed": self.order_seed,
            "max_tasks": self.max_tasks,
            "calibration_only": self.calibration_only,
            "skip_preflight": self.skip_preflight,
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


def execute_paired_run(
    task: dict,
    order: Literal["AB", "BA"],
    config: ExperimentConfig,
    cache: RepoCache,
    qqcode_config: Config,
    output_dir: Path,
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
    task_id = task["id"]
    difficulty = task["difficulty"]
    run = PairedRun(task_id=task_id, difficulty=difficulty, order=order)

    # Fetch fixture once for both runs
    try:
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
    tasks: list[dict],
    config: ExperimentConfig,
    cache: RepoCache,
    qqcode_config: Config,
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
        task_id = task["id"]
        print(f"  preflight [{i}/{len(tasks)}] {task_id}", flush=True)
        run_dir = preflight_dir / task_id
        run_dir.mkdir(parents=True, exist_ok=True)

        try:
            fixture = _fetch_fixture(task, cache)
            venv_python = _ensure_venv(task, venv_dir)
        except Exception as exc:
            # Fixture preparation itself failed — manufacture a failing record
            # so the receipt accurately reflects what went wrong.
            rec = RunRecord(
                task_id=task_id,
                category=task.get("difficulty", "unknown"),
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
                sealed_manifest_sha256="",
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
        )
        records.append(rec)

    return records


def save_preflight_receipts(config: ExperimentConfig, records: list[RunRecord]) -> Path:
    """Persist preflight records as JSONL so failures are auditable after abort."""
    path = config.output_dir / "preflight_receipts.jsonl"
    config.output_dir.mkdir(parents=True, exist_ok=True)
    with path.open("w") as f:
        for rec in records:
            f.write(json.dumps(rec.to_dict()) + "\n")
    return path


def run_experiment(config: ExperimentConfig) -> list[PairedRun]:
    """Execute full paired experiment.

    Args:
        config: Experiment configuration

    Returns:
        List of PairedRun results
    """
    # Load task suite
    tasks = load_tasks(config.suite_path)

    # Filter tasks
    if config.calibration_only:
        tasks = [t for t in tasks if t.get("calibration", False)]
    if config.max_tasks is not None:
        tasks = tasks[: config.max_tasks]

    # Assign orders
    task_ids = [t["id"] for t in tasks]
    orders = assign_orders(task_ids, config.order_seed)

    # Initialize infrastructure
    cache = RepoCache(config.output_dir / "repos")
    qqcode_config = Config.from_env()

    # Preflight: verify all fixtures before spending on agent runs.
    # Any failure aborts the batch and preserves receipts on disk.
    if not config.skip_preflight:
        print(f"Running preflight checks for {len(tasks)} task(s)...")
        preflight_records = run_preflight_phase(tasks, config, cache, qqcode_config)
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
        difficulty = task["difficulty"]
        order = orders[task_id]

        print(f"[{i}/{len(tasks)}] Running {task_id} ({difficulty}, {order})")

        paired_run = execute_paired_run(
            task=task,
            order=order,
            config=config,
            cache=cache,
            qqcode_config=qqcode_config,
            output_dir=config.output_dir,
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
    config_path.write_text(json.dumps(config.to_dict(), indent=2))

    # Save results
    results_path = config.output_dir / "paired_runs.jsonl"
    with results_path.open("w") as f:
        for run in results:
            f.write(json.dumps(_paired_run_to_dict(run)) + "\n")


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


def _paired_run_to_dict(run: PairedRun) -> dict:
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


def analyze_results(
    config: ExperimentConfig, results: list[PairedRun]
) -> dict:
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

    report = {
        "config_hash": config.hash(),
        "total_pairs": len(results),
        "simple": _analyze_stratum(simple_runs),
        "medium": _analyze_stratum(medium_runs),
    }

    return report


def _analyze_stratum(runs: list[PairedRun]) -> dict:
    """Analyze one difficulty stratum."""
    # Filter to complete pairs only
    complete = [r for r in runs if r.automatic_record and r.forced_full_record]

    if not complete:
        return {"error": "No complete pairs"}

    # Extract completion flags
    auto_complete = [r.automatic_record.behavioral_complete for r in complete]
    forced_complete = [r.forced_full_record.behavioral_complete for r in complete]

    # Extract model call counts for cost savings gate (gate 2: reduce model calls).
    auto_calls = [r.automatic_record.model_calls for r in complete]
    forced_calls = [r.forced_full_record.model_calls for r in complete]

    # Terminal FastPath: mode_used=="fastpath" and finish_reason=="fastpath_ok"
    # means the agent committed without escalating. A false positive is one where
    # behavioral_complete is False despite the FastPath claiming success.
    terminal_fp_attempts = [
        r for r in complete
        if r.automatic_record.mode_used == "fastpath"
        and r.automatic_record.finish_reason == "fastpath_ok"
    ]
    n_terminal = len(terminal_fp_attempts)
    n_fp = sum(
        1 for r in terminal_fp_attempts
        if not r.automatic_record.behavioral_complete
    )

    # Compute three gates
    completion_result = paired_risk_difference_ci(auto_complete, forced_complete)
    cost_result = paired_bootstrap_cost_saving(auto_calls, forced_calls)

    fp_result = (
        exact_binomial_fp_upper_bound(n_terminal, n_fp)
        if n_terminal > 0
        else None
    )

    return {
        "n_pairs": len(complete),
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
        "false_positive": {
            "terminal_attempts": n_terminal,
            "false_positives": n_fp,
            "rate_pct": fp_result.rate_pct if fp_result else None,
            "upper_bound_pct": fp_result.upper_bound_pct if fp_result else None,
            "acceptable": fp_result.acceptable if fp_result else None,
        } if n_terminal > 0 else None,
    }


def _print_analysis(analysis: dict) -> None:
    """Print a human-readable summary of analyze_results() output."""
    print(f"\nExperiment config hash: {analysis['config_hash']}")
    print(f"Total pairs: {analysis['total_pairs']}")

    for stratum in ("simple", "medium"):
        s = analysis.get(stratum)
        if s is None:
            continue
        print(f"\n[{stratum.upper()}] n={s.get('n_pairs', 0)}")

        if "error" in s:
            print(f"  ERROR: {s['error']}")
            continue

        c = s["completion"]
        status = "✓ PASS" if c["non_inferior"] else "✗ FAIL"
        print(
            f"  Gate 1 completion  {status}  "
            f"auto={c['automatic_rate']:.1f}%  forced={c['forced_rate']:.1f}%  "
            f"RD={c['risk_difference_pp']:.1f}pp  CI_lower={c['ci_lower_pp']:.1f}pp"
        )

        cs = s["cost_savings"]
        status2 = "✓ PASS" if cs["significantly_positive"] else "✗ FAIL"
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
            status3 = "✓ PASS" if fp["acceptable"] else "✗ FAIL"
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

    args = parser.parse_args()

    config = ExperimentConfig(
        suite_path=args.suite,
        output_dir=args.output_dir,
        provider=args.provider,
        model=args.model,
        reasoning_effort=args.reasoning_effort,
        order_seed=args.order_seed,
        max_tasks=args.max_tasks,
        calibration_only=args.calibration_only,
        skip_preflight=args.skip_preflight,
    )

    print(f"Experiment config hash: {config.hash()}")

    if not args.analyze_only:
        # Execute experiment
        results = run_experiment(config)
        print(f"\nCompleted {len(results)} paired runs")
    else:
        # Load existing results
        results_path = config.output_dir / "paired_runs.jsonl"
        if not results_path.exists():
            print(f"Error: No results found at {results_path}", file=sys.stderr)
            return 1
        results = load_results(results_path)
        print(f"Loaded {len(results)} paired runs from {results_path}")

    # Analyze and report
    analysis = analyze_results(config, results)
    analysis_path = config.output_dir / "analysis.json"
    analysis_path.write_text(json.dumps(analysis, indent=2))

    _print_analysis(analysis)
    print(f"\nFull analysis saved to: {analysis_path}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
