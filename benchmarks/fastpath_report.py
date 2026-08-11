"""FastPath effectiveness report generator.

Reads paired AB/BA runs, stratifies by difficulty, applies pre-registered
statistical tests, and produces a verdict on whether FastPath meets the
three effectiveness gates:

1. Completion rate non-inferiority (McNemar exact, -5pp lower bound)
2. Model-call cost savings (paired bootstrap, >0 lower bound)
3. False-positive ceiling (Clopper-Pearson upper bound ≤5%)

All analysis respects the within-task pairing structure. Marginal proportions
are not computed; only paired tests are valid for AB/BA designs.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from benchmarks.paired_statistics import (
    PairedComparison,
    paired_bootstrap_ci,
    paired_proportion_ci,
    terminal_fastpath_false_positive_upper_bound,
)

Stratum = Literal["all", "clean", "paired_clean"]


@dataclass(frozen=True)
class RunRecord:
    """Single run record from runs.json."""

    task_id: str
    category: str
    mode: str
    order: str
    mode_used: str
    agent_success: bool
    behavioral_complete: bool
    fastpath_attempted: bool
    fastpath_success: bool
    finish_reason: str
    incident_type: str | None
    tokens_total: int
    duration_ms: float
    model_calls: int


@dataclass(frozen=True)
class StratumSummary:
    """Aggregate statistics for one difficulty × stratum."""

    difficulty: str
    stratum: Stratum
    n_pairs: int
    # Automatic path breakdown
    fastpath_hits: int
    fastpath_completed: int
    direct_fullagent: int
    fullagent_fallback: int
    automatic_completed: int
    # Forced Full
    forced_full_completed: int
    # Gates
    completion_gate: PairedComparison | None
    cost_savings_gate: PairedComparison | None
    # One-sided upper bound on the terminal-FastPath false-positive rate.
    # None only when the stratum has no pairs at all.
    false_positive_upper: float | None
    terminal_fastpath_hits: int
    terminal_false_positives: int
    # Pass/fail verdict
    passes_all_gates: bool
    verdict_detail: str


def load_runs(path: Path) -> list[RunRecord]:
    """Load runs from a batch runs.json."""
    data = json.loads(path.read_text())
    runs_list = data if isinstance(data, list) else data.get("runs", [])
    return [
        RunRecord(
            task_id=r["task_id"],
            category=r["category"],
            mode=r["mode"],
            order=r["order"],
            mode_used=r["mode_used"],
            agent_success=r["agent_success"],
            behavioral_complete=r["behavioral_complete"],
            fastpath_attempted=r["fastpath_attempted"],
            fastpath_success=r["fastpath_success"],
            finish_reason=r["finish_reason"],
            incident_type=r.get("incident_type"),
            tokens_total=r["tokens_total"],
            duration_ms=r["duration_ms"],
            model_calls=r["model_calls"],
        )
        for r in runs_list
    ]


def is_clean(r: RunRecord) -> bool:
    """True if no typed external incident."""
    return r.incident_type is None


def pair_runs(
    runs: list[RunRecord],
) -> dict[str, tuple[RunRecord | None, RunRecord | None]]:
    """Group by task_id into (automatic, forced_full) pairs."""
    pairs: dict[str, list[RunRecord]] = {}
    for r in runs:
        pairs.setdefault(r.task_id, []).append(r)

    result: dict[str, tuple[RunRecord | None, RunRecord | None]] = {}
    for task_id, group in pairs.items():
        auto = next((r for r in group if r.mode == "automatic"), None)
        forced = next((r for r in group if r.mode == "forced_full"), None)
        result[task_id] = (auto, forced)
    return result


def analyze_stratum(
    pairs: dict[str, tuple[RunRecord | None, RunRecord | None]],
    difficulty: str,
    stratum: Stratum,
) -> StratumSummary:
    """Analyze one difficulty × stratum combination."""
    # Filter by difficulty and stratum
    filtered = []
    for task_id, (auto, forced) in pairs.items():
        if auto is None or forced is None:
            continue
        if auto.category != difficulty:
            continue

        if stratum == "clean" and not (is_clean(auto) and is_clean(forced)):
            continue
        if stratum == "paired_clean" and not (is_clean(auto) and is_clean(forced)):
            continue

        filtered.append((task_id, auto, forced))

    n_pairs = len(filtered)
    if n_pairs == 0:
        return StratumSummary(
            difficulty=difficulty,
            stratum=stratum,
            n_pairs=0,
            fastpath_hits=0,
            fastpath_completed=0,
            direct_fullagent=0,
            fullagent_fallback=0,
            automatic_completed=0,
            forced_full_completed=0,
            completion_gate=None,
            cost_savings_gate=None,
            false_positive_upper=None,
            terminal_fastpath_hits=0,
            terminal_false_positives=0,
            passes_all_gates=False,
            verdict_detail="No pairs in this stratum",
        )

    # Count outcomes
    fastpath_hits = sum(1 for _, a, _ in filtered if a.fastpath_attempted)
    fastpath_completed = sum(
        1 for _, a, _ in filtered if a.fastpath_success and a.behavioral_complete
    )
    direct_fullagent = sum(
        1
        for _, a, _ in filtered
        if not a.fastpath_attempted and a.mode_used == "fullagent" and a.behavioral_complete
    )
    fullagent_fallback = sum(
        1
        for _, a, _ in filtered
        if a.fastpath_attempted
        and not a.fastpath_success
        and a.mode_used == "fullagent"
        and a.behavioral_complete
    )
    automatic_completed = sum(1 for _, a, _ in filtered if a.behavioral_complete)
    forced_full_completed = sum(1 for _, _, f in filtered if f.behavioral_complete)

    # Gate 1: Completion rate non-inferiority (McNemar)
    # Count discordant pairs
    auto_only = sum(
        1 for _, a, f in filtered if a.behavioral_complete and not f.behavioral_complete
    )
    forced_only = sum(
        1 for _, a, f in filtered if not a.behavioral_complete and f.behavioral_complete
    )
    completion_gate = paired_proportion_ci(
        n_discordant_favoring_a=auto_only,
        n_discordant_favoring_b=forced_only,
        confidence_level=0.95,
    )
    completion_pass = completion_gate.ci_lower >= -0.05

    # Gate 2: Model-call cost savings (paired bootstrap)
    # Compute proportional savings as (forced - auto) / forced
    auto_calls = [a.model_calls for _, a, _ in filtered]
    forced_calls = [f.model_calls for _, _, f in filtered]

    # Bootstrap requires at least 3 pairs
    if n_pairs >= 3:
        # Orientation matters: a saving is calls avoided, so condition A must be
        # forced_full and condition B automatic. Passing them the other way round
        # makes a more expensive Automatic arm look like a saving.
        cost_savings_gate = paired_bootstrap_ci(
            condition_a=forced_calls,
            condition_b=auto_calls,
            n_resamples=10000,
            confidence_level=0.95,
        )
        cost_pass = cost_savings_gate.ci_lower > 0
    else:
        # Not enough pairs for bootstrap; report point estimate only
        mean_auto = sum(auto_calls) / len(auto_calls) if auto_calls else 0
        mean_forced = sum(forced_calls) / len(forced_calls) if forced_calls else 1
        point_savings = mean_forced - mean_auto
        cost_savings_gate = PairedComparison(
            n_pairs=n_pairs,
            point_estimate=point_savings,
            ci_lower=float("-inf"),
            ci_upper=float("inf"),
            p_value=1.0,
            effect_size=float("nan"),
            method=f"insufficient pairs for bootstrap (n={n_pairs}, need 3)",
        )
        # An unbounded interval cannot establish a saving, so the gate stays shut.
        cost_pass = False

    # Gate 3: Terminal FastPath false-positive upper bound
    # Only terminal FastPath hits (fastpath_success=True, no fallback)
    terminal_fps = sum(
        1
        for _, a, _ in filtered
        if a.fastpath_success and not a.behavioral_complete
    )
    terminal_hits = sum(1 for _, a, _ in filtered if a.fastpath_success)
    false_positive_upper = terminal_fastpath_false_positive_upper_bound(
        n_false_positives=terminal_fps,
        n_terminal_fastpath_hits=terminal_hits,
        confidence_level=0.95,
    )
    # With no terminal hits the bound is 1.0 by construction: absence of hits is
    # not evidence of a low false-positive rate, so the gate must not open.
    fp_pass = false_positive_upper <= 0.05

    passes_all = completion_pass and cost_pass and fp_pass
    verdict_parts = []
    if not completion_pass:
        verdict_parts.append(
            f"completion CI lower {completion_gate.ci_lower:.3f} < -0.05"
        )
    if not cost_pass:
        verdict_parts.append(f"cost savings CI lower {cost_savings_gate.ci_lower:.3f} ≤ 0")
    if not fp_pass:
        verdict_parts.append(
            f"FP upper bound {false_positive_upper:.3f} > 0.05 "
            f"({terminal_fps}/{terminal_hits} terminal hits)"
        )
    verdict_detail = "; ".join(verdict_parts) if verdict_parts else "All gates passed"

    return StratumSummary(
        difficulty=difficulty,
        stratum=stratum,
        n_pairs=n_pairs,
        fastpath_hits=fastpath_hits,
        fastpath_completed=fastpath_completed,
        direct_fullagent=direct_fullagent,
        fullagent_fallback=fullagent_fallback,
        automatic_completed=automatic_completed,
        forced_full_completed=forced_full_completed,
        completion_gate=completion_gate,
        cost_savings_gate=cost_savings_gate,
        false_positive_upper=false_positive_upper,
        terminal_fastpath_hits=terminal_hits,
        terminal_false_positives=terminal_fps,
        passes_all_gates=passes_all,
        verdict_detail=verdict_detail,
    )


def generate_report(batch_dirs: list[Path]) -> dict[str, list[StratumSummary]]:
    """Generate effectiveness report from one or more batch directories."""
    # Load all runs
    all_runs = []
    for batch_dir in batch_dirs:
        runs_path = batch_dir / "runs.json"
        if runs_path.exists():
            all_runs.extend(load_runs(runs_path))

    # Pair by task_id
    pairs = pair_runs(all_runs)

    # Analyze each difficulty × stratum
    results = {}
    for difficulty in ["simple", "medium"]:
        results[difficulty] = [
            analyze_stratum(pairs, difficulty, "all"),
            analyze_stratum(pairs, difficulty, "clean"),
            analyze_stratum(pairs, difficulty, "paired_clean"),
        ]

    return results


def format_report_markdown(summaries: dict[str, list[StratumSummary]]) -> str:
    """Format effectiveness report as markdown."""
    lines = ["# FastPath Effectiveness Report", ""]

    for difficulty, strata in summaries.items():
        lines.append(f"## {difficulty.capitalize()}")
        lines.append("")

        for s in strata:
            lines.append(f"### Stratum: {s.stratum}")
            lines.append(f"- **n pairs:** {s.n_pairs}")
            lines.append(f"- **FastPath hits:** {s.fastpath_hits}")
            lines.append(f"- **FastPath completed:** {s.fastpath_completed}")
            lines.append(f"- **Direct FullAgent completed:** {s.direct_fullagent}")
            lines.append(f"- **FullAgent fallback completed:** {s.fullagent_fallback}")
            lines.append(
                f"- **Automatic total completed:** {s.automatic_completed}"
            )
            lines.append(
                f"- **Forced Full completed:** {s.forced_full_completed}"
            )
            lines.append("")

            if s.completion_gate:
                lines.append(
                    f"**Gate 1 (Completion):** {s.completion_gate.point_estimate:.3f} "
                    f"[{s.completion_gate.ci_lower:.3f}, {s.completion_gate.ci_upper:.3f}], "
                    f"p={s.completion_gate.p_value:.4f}"
                )
            if s.cost_savings_gate:
                lines.append(
                    f"**Gate 2 (Cost savings):** {s.cost_savings_gate.point_estimate:.3f} "
                    f"[{s.cost_savings_gate.ci_lower:.3f}, {s.cost_savings_gate.ci_upper:.3f}]"
                )
            if s.false_positive_upper is not None:
                lines.append(
                    f"**Gate 3 (FP upper bound):** {s.false_positive_upper:.3f} "
                    f"({s.terminal_false_positives}/{s.terminal_fastpath_hits} "
                    f"terminal FastPath hits, one-sided 95%)"
                )

            lines.append("")
            lines.append(
                f"**Verdict:** {'PASS' if s.passes_all_gates else 'FAIL'} — {s.verdict_detail}"
            )
            lines.append("")

    return "\n".join(lines)
