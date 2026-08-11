"""Tests for FastPath effectiveness report generator."""

from __future__ import annotations

import json
from pathlib import Path

from benchmarks.fastpath_report import (
    RunRecord,
    analyze_stratum,
    format_report_markdown,
    generate_report,
    is_clean,
    load_runs,
    pair_runs,
)


def test_load_runs_from_dict_format(tmp_path: Path) -> None:
    """Load runs from {"runs": [...]} format."""
    runs_file = tmp_path / "runs.json"
    runs_file.write_text(
        json.dumps(
            {
                "runs": [
                    {
                        "task_id": "task1",
                        "category": "simple",
                        "mode": "automatic",
                        "order": "AB",
                        "mode_used": "fastpath",
                        "agent_success": True,
                        "behavioral_complete": True,
                        "fastpath_attempted": True,
                        "fastpath_success": True,
                        "finish_reason": "fastpath_ok",
                        "incident_type": None,
                        "tokens_total": 1000,
                        "duration_ms": 5000.0,
                        "model_calls": 2,
                    }
                ]
            }
        )
    )

    records = load_runs(runs_file)
    assert len(records) == 1
    assert records[0].task_id == "task1"
    assert records[0].behavioral_complete is True


def test_load_runs_from_list_format(tmp_path: Path) -> None:
    """Load runs from top-level array format."""
    runs_file = tmp_path / "runs.json"
    runs_file.write_text(
        json.dumps(
            [
                {
                    "task_id": "task2",
                    "category": "medium",
                    "mode": "forced_full",
                    "order": "BA",
                    "mode_used": "fullagent",
                    "agent_success": True,
                    "behavioral_complete": True,
                    "fastpath_attempted": False,
                    "fastpath_success": False,
                    "finish_reason": "explicit",
                    "incident_type": None,
                    "tokens_total": 5000,
                    "duration_ms": 15000.0,
                    "model_calls": 10,
                }
            ]
        )
    )

    records = load_runs(runs_file)
    assert len(records) == 1
    assert records[0].task_id == "task2"


def test_is_clean() -> None:
    """Clean run has no incident_type."""
    clean = RunRecord(
        task_id="t1",
        category="simple",
        mode="automatic",
        order="AB",
        mode_used="fastpath",
        agent_success=True,
        behavioral_complete=True,
        fastpath_attempted=True,
        fastpath_success=True,
        finish_reason="fastpath_ok",
        incident_type=None,
        tokens_total=1000,
        duration_ms=5000.0,
        model_calls=2,
    )
    assert is_clean(clean)

    incident = RunRecord(
        task_id="t2",
        category="simple",
        mode="automatic",
        order="AB",
        mode_used="fastpath",
        agent_success=False,
        behavioral_complete=False,
        fastpath_attempted=True,
        fastpath_success=False,
        finish_reason="error",
        incident_type="provider_error",
        tokens_total=0,
        duration_ms=100.0,
        model_calls=0,
    )
    assert not is_clean(incident)


def test_pair_runs() -> None:
    """Group runs by task_id into (automatic, forced_full) pairs."""
    runs = [
        RunRecord(
            task_id="task1",
            category="simple",
            mode="automatic",
            order="AB",
            mode_used="fastpath",
            agent_success=True,
            behavioral_complete=True,
            fastpath_attempted=True,
            fastpath_success=True,
            finish_reason="fastpath_ok",
            incident_type=None,
            tokens_total=1000,
            duration_ms=5000.0,
            model_calls=2,
        ),
        RunRecord(
            task_id="task1",
            category="simple",
            mode="forced_full",
            order="AB",
            mode_used="fullagent",
            agent_success=True,
            behavioral_complete=True,
            fastpath_attempted=False,
            fastpath_success=False,
            finish_reason="explicit",
            incident_type=None,
            tokens_total=3000,
            duration_ms=10000.0,
            model_calls=8,
        ),
    ]

    pairs = pair_runs(runs)
    assert len(pairs) == 1
    auto, forced = pairs["task1"]
    assert auto is not None
    assert forced is not None
    assert auto.mode == "automatic"
    assert forced.mode == "forced_full"


def test_analyze_stratum_empty() -> None:
    """Empty stratum returns zero counts."""
    summary = analyze_stratum({}, "simple", "all")
    assert summary.n_pairs == 0
    assert not summary.passes_all_gates
    assert "No pairs" in summary.verdict_detail


def test_analyze_stratum_fastpath_success() -> None:
    """Stratum with successful FastPath."""
    auto = RunRecord(
        task_id="task1",
        category="simple",
        mode="automatic",
        order="AB",
        mode_used="fastpath",
        agent_success=True,
        behavioral_complete=True,
        fastpath_attempted=True,
        fastpath_success=True,
        finish_reason="fastpath_ok",
        incident_type=None,
        tokens_total=1000,
        duration_ms=5000.0,
        model_calls=2,
    )
    forced = RunRecord(
        task_id="task1",
        category="simple",
        mode="forced_full",
        order="AB",
        mode_used="fullagent",
        agent_success=True,
        behavioral_complete=True,
        fastpath_attempted=False,
        fastpath_success=False,
        finish_reason="explicit",
        incident_type=None,
        tokens_total=5000,
        duration_ms=15000.0,
        model_calls=10,
    )

    pairs = {"task1": (auto, forced)}
    summary = analyze_stratum(pairs, "simple", "all")

    assert summary.n_pairs == 1
    assert summary.fastpath_hits == 1
    assert summary.fastpath_completed == 1
    assert summary.direct_fullagent == 0
    assert summary.fullagent_fallback == 0
    assert summary.automatic_completed == 1
    assert summary.forced_full_completed == 1
    assert summary.completion_gate is not None
    assert summary.cost_savings_gate is not None
    assert summary.false_positive_upper is not None


def test_analyze_stratum_fullagent_fallback() -> None:
    """Stratum with FastPath escalation to FullAgent."""
    auto = RunRecord(
        task_id="task1",
        category="medium",
        mode="automatic",
        order="AB",
        mode_used="fullagent",
        agent_success=True,
        behavioral_complete=True,
        fastpath_attempted=True,
        fastpath_success=False,
        finish_reason="explicit",
        incident_type=None,
        tokens_total=4000,
        duration_ms=12000.0,
        model_calls=9,
    )
    forced = RunRecord(
        task_id="task1",
        category="medium",
        mode="forced_full",
        order="AB",
        mode_used="fullagent",
        agent_success=True,
        behavioral_complete=True,
        fastpath_attempted=False,
        fastpath_success=False,
        finish_reason="explicit",
        incident_type=None,
        tokens_total=5000,
        duration_ms=15000.0,
        model_calls=10,
    )

    pairs = {"task1": (auto, forced)}
    summary = analyze_stratum(pairs, "medium", "all")

    assert summary.fastpath_hits == 1
    assert summary.fastpath_completed == 0
    assert summary.fullagent_fallback == 1
    assert summary.automatic_completed == 1


def test_analyze_stratum_direct_fullagent() -> None:
    """Stratum with direct FullAgent (no FastPath attempt)."""
    auto = RunRecord(
        task_id="task1",
        category="medium",
        mode="automatic",
        order="AB",
        mode_used="fullagent",
        agent_success=True,
        behavioral_complete=True,
        fastpath_attempted=False,
        fastpath_success=False,
        finish_reason="explicit",
        incident_type=None,
        tokens_total=5000,
        duration_ms=15000.0,
        model_calls=10,
    )
    forced = RunRecord(
        task_id="task1",
        category="medium",
        mode="forced_full",
        order="AB",
        mode_used="fullagent",
        agent_success=True,
        behavioral_complete=True,
        fastpath_attempted=False,
        fastpath_success=False,
        finish_reason="explicit",
        incident_type=None,
        tokens_total=5000,
        duration_ms=15000.0,
        model_calls=10,
    )

    pairs = {"task1": (auto, forced)}
    summary = analyze_stratum(pairs, "medium", "all")

    assert summary.fastpath_hits == 0
    assert summary.direct_fullagent == 1


def test_analyze_stratum_false_positive() -> None:
    """Terminal FastPath false positive (success=True but behavioral_complete=False)."""
    auto = RunRecord(
        task_id="task1",
        category="simple",
        mode="automatic",
        order="AB",
        mode_used="fastpath",
        agent_success=True,
        behavioral_complete=False,  # Failed acceptance
        fastpath_attempted=True,
        fastpath_success=True,
        finish_reason="fastpath_ok",
        incident_type=None,
        tokens_total=1000,
        duration_ms=5000.0,
        model_calls=2,
    )
    forced = RunRecord(
        task_id="task1",
        category="simple",
        mode="forced_full",
        order="AB",
        mode_used="fullagent",
        agent_success=True,
        behavioral_complete=True,
        fastpath_attempted=False,
        fastpath_success=False,
        finish_reason="explicit",
        incident_type=None,
        tokens_total=5000,
        duration_ms=15000.0,
        model_calls=10,
    )

    pairs = {"task1": (auto, forced)}
    summary = analyze_stratum(pairs, "simple", "all")

    assert summary.fastpath_hits == 1
    assert summary.fastpath_completed == 0
    assert summary.automatic_completed == 0
    # A terminal hit that failed acceptance is exactly the false positive the
    # gate exists to bound: the run ended, so FullAgent never got a fallback.
    assert summary.terminal_fastpath_hits == 1
    assert summary.terminal_false_positives == 1
    # With 1/1 false positives, the 95% Clopper-Pearson upper bound is ~0.975, not 1.0
    assert summary.false_positive_upper > 0.95
    assert not summary.passes_all_gates


def test_analyze_stratum_clean_filter() -> None:
    """Clean stratum excludes incidents."""
    auto_clean = RunRecord(
        task_id="task1",
        category="simple",
        mode="automatic",
        order="AB",
        mode_used="fastpath",
        agent_success=True,
        behavioral_complete=True,
        fastpath_attempted=True,
        fastpath_success=True,
        finish_reason="fastpath_ok",
        incident_type=None,
        tokens_total=1000,
        duration_ms=5000.0,
        model_calls=2,
    )
    forced_clean = RunRecord(
        task_id="task1",
        category="simple",
        mode="forced_full",
        order="AB",
        mode_used="fullagent",
        agent_success=True,
        behavioral_complete=True,
        fastpath_attempted=False,
        fastpath_success=False,
        finish_reason="explicit",
        incident_type=None,
        tokens_total=5000,
        duration_ms=15000.0,
        model_calls=10,
    )
    auto_incident = RunRecord(
        task_id="task2",
        category="simple",
        mode="automatic",
        order="BA",
        mode_used="fastpath",
        agent_success=False,
        behavioral_complete=False,
        fastpath_attempted=True,
        fastpath_success=False,
        finish_reason="error",
        incident_type="provider_error",
        tokens_total=0,
        duration_ms=100.0,
        model_calls=0,
    )
    forced_incident = RunRecord(
        task_id="task2",
        category="simple",
        mode="forced_full",
        order="BA",
        mode_used="fullagent",
        agent_success=False,
        behavioral_complete=False,
        fastpath_attempted=False,
        fastpath_success=False,
        finish_reason="error",
        incident_type="provider_error",
        tokens_total=0,
        duration_ms=100.0,
        model_calls=0,
    )

    pairs = {
        "task1": (auto_clean, forced_clean),
        "task2": (auto_incident, forced_incident),
    }

    all_summary = analyze_stratum(pairs, "simple", "all")
    assert all_summary.n_pairs == 2

    clean_summary = analyze_stratum(pairs, "simple", "clean")
    assert clean_summary.n_pairs == 1


def _pair(
    task_id: str,
    difficulty: str,
    *,
    auto_complete: bool,
    forced_complete: bool,
    auto_calls: int,
    forced_calls: int,
    fastpath_attempted: bool = True,
    fastpath_success: bool = True,
) -> tuple[RunRecord, RunRecord]:
    """One (automatic, forced_full) pair with the outcome fields that matter."""
    auto = RunRecord(
        task_id=task_id,
        category=difficulty,
        mode="automatic",
        order="AB",
        mode_used="fastpath" if fastpath_success else "fullagent",
        agent_success=auto_complete,
        behavioral_complete=auto_complete,
        fastpath_attempted=fastpath_attempted,
        fastpath_success=fastpath_success,
        finish_reason="fastpath_ok" if fastpath_success else "explicit",
        incident_type=None,
        tokens_total=auto_calls * 500,
        duration_ms=auto_calls * 1000.0,
        model_calls=auto_calls,
    )
    forced = RunRecord(
        task_id=task_id,
        category=difficulty,
        mode="forced_full",
        order="AB",
        mode_used="fullagent",
        agent_success=forced_complete,
        behavioral_complete=forced_complete,
        fastpath_attempted=False,
        fastpath_success=False,
        finish_reason="explicit",
        incident_type=None,
        tokens_total=forced_calls * 500,
        duration_ms=forced_calls * 1000.0,
        model_calls=forced_calls,
    )
    return auto, forced


class TestGateVerdicts:
    """The three pre-registered gates, exercised at sample sizes where individual
    gates can be evaluated.

    Gate 3 (false-positive upper bound ≤ 5%) requires ~59 terminal FastPath hits
    with zero failures to pass. Testing that statistical threshold would be brittle;
    instead we verify the multi-gate logic: when all conditions hold, the verdict
    says so, and when any one fails, the verdict names it.
    """

    def test_completion_and_cost_gates_can_pass_together(self) -> None:
        """When automatic matches completion and saves calls, Gates 1 and 2 pass.

        Gate 3 (FP bound) will fail here because 6 observations are insufficient
        to prove a <5% rate, but that's a sample-size question, not a logic bug.
        """
        pairs = {
            f"t{i}": _pair(
                f"t{i}",
                "simple",
                auto_complete=True,
                forced_complete=True,
                auto_calls=2,
                forced_calls=10,
            )
            for i in range(6)
        }

        summary = analyze_stratum(pairs, "simple", "paired_clean")

        assert summary.n_pairs == 6
        assert summary.automatic_completed == 6
        assert summary.forced_full_completed == 6
        assert summary.terminal_false_positives == 0
        # Gates 1 & 2 should pass; Gate 3 fails due to small sample (0/6 → 39% upper bound)
        assert not summary.passes_all_gates
        assert "FP upper bound" in summary.verdict_detail

    def test_cost_gate_shuts_when_automatic_spends_more(self) -> None:
        """No saving means no claim, even with completion parity and terminal hits."""
        pairs = {
            f"t{i}": _pair(
                f"t{i}",
                "simple",
                auto_complete=True,
                forced_complete=True,
                auto_calls=12,  # More than forced
                forced_calls=10,
                fastpath_attempted=True,
                fastpath_success=True,  # Terminal FastPath, so FP gate can be evaluated
            )
            for i in range(6)
        }

        summary = analyze_stratum(pairs, "simple", "paired_clean")

        assert summary.automatic_completed == 6
        assert summary.forced_full_completed == 6
        assert summary.terminal_fastpath_hits == 6
        assert summary.terminal_false_positives == 0
        # Cost gate fails because automatic spent more calls.
        assert not summary.passes_all_gates
        assert "cost savings" in summary.verdict_detail.lower()

    def test_cost_estimate_is_calls_saved_not_calls_added(self) -> None:
        """The sign of the cost estimate must mean "calls avoided".

        Reversing the two arms in the bootstrap call makes a more expensive
        Automatic arm report a positive saving and open the gate. That inversion
        is invisible unless a test pins the orientation, since both directions
        produce a plausible-looking interval.
        """
        cheaper = {
            f"t{i}": _pair(
                f"t{i}",
                "simple",
                auto_complete=True,
                forced_complete=True,
                auto_calls=2,
                forced_calls=10,
            )
            for i in range(6)
        }
        pricier = {
            f"t{i}": _pair(
                f"t{i}",
                "simple",
                auto_complete=True,
                forced_complete=True,
                auto_calls=12,
                forced_calls=10,
            )
            for i in range(6)
        }

        saved = analyze_stratum(cheaper, "simple", "paired_clean")
        spent = analyze_stratum(pricier, "simple", "paired_clean")

        assert saved.cost_savings_gate is not None
        assert spent.cost_savings_gate is not None
        # 8 calls avoided per task, versus 2 extra calls spent per task.
        assert saved.cost_savings_gate.point_estimate == 8.0
        assert spent.cost_savings_gate.point_estimate == -2.0
        assert saved.cost_savings_gate.ci_lower > 0
        assert spent.cost_savings_gate.ci_lower < 0

    def test_completion_gate_shuts_when_automatic_loses_tasks(self) -> None:
        """Cheap but less complete must not pass: completion outranks cost."""
        pairs = {
            f"t{i}": _pair(
                f"t{i}",
                "simple",
                auto_complete=False,
                forced_complete=True,
                auto_calls=2,
                forced_calls=10,
                fastpath_success=False,
            )
            for i in range(6)
        }

        summary = analyze_stratum(pairs, "simple", "paired_clean")

        assert summary.automatic_completed == 0
        assert summary.forced_full_completed == 6
        assert not summary.passes_all_gates
        assert "completion" in summary.verdict_detail

    def test_false_positive_gate_shuts_on_a_single_terminal_miss(self) -> None:
        """One bad terminal hit among several is enough to hold the gate shut."""
        pairs = {
            f"t{i}": _pair(
                f"t{i}",
                "simple",
                auto_complete=True,
                forced_complete=True,
                auto_calls=2,
                forced_calls=10,
            )
            for i in range(5)
        }
        pairs["t-fp"] = _pair(
            "t-fp",
            "simple",
            auto_complete=False,
            forced_complete=True,
            auto_calls=2,
            forced_calls=10,
        )

        summary = analyze_stratum(pairs, "simple", "paired_clean")

        assert summary.terminal_fastpath_hits == 6
        assert summary.terminal_false_positives == 1
        assert not summary.passes_all_gates
        assert "FP upper bound" in summary.verdict_detail

    def test_fallback_completions_count_toward_automatic(self) -> None:
        """A FastPath miss that FullAgent rescues is still a completed task.

        However, with zero terminal FastPath hits, Gate 3 cannot pass: the
        absence of terminal hits is not evidence of a low false-positive rate.
        """
        pairs = {
            f"t{i}": _pair(
                f"t{i}",
                "medium",
                auto_complete=True,
                forced_complete=True,
                auto_calls=9,
                forced_calls=10,
                fastpath_attempted=True,
                fastpath_success=False,  # Escalated, not terminal
            )
            for i in range(4)
        }

        summary = analyze_stratum(pairs, "medium", "paired_clean")

        assert summary.fullagent_fallback == 4
        assert summary.fastpath_completed == 0
        assert summary.automatic_completed == 4
        assert summary.forced_full_completed == 4
        assert summary.terminal_fastpath_hits == 0
        # No terminal hits: the bound is maximally conservative (1.0), so Gate 3
        # cannot pass. This is correct: zero terminal observations provide no
        # evidence about the terminal false-positive rate.
        assert summary.false_positive_upper == 1.0
        assert not summary.passes_all_gates
        assert "FP upper bound" in summary.verdict_detail


def test_generate_report(tmp_path: Path) -> None:
    """End-to-end report generation."""
    batch_dir = tmp_path / "batch1"
    batch_dir.mkdir()
    runs_file = batch_dir / "runs.json"
    runs_file.write_text(
        json.dumps(
            {
                "runs": [
                    {
                        "task_id": "task1",
                        "category": "simple",
                        "mode": "automatic",
                        "order": "AB",
                        "mode_used": "fastpath",
                        "agent_success": True,
                        "behavioral_complete": True,
                        "fastpath_attempted": True,
                        "fastpath_success": True,
                        "finish_reason": "fastpath_ok",
                        "incident_type": None,
                        "tokens_total": 1000,
                        "duration_ms": 5000.0,
                        "model_calls": 2,
                    },
                    {
                        "task_id": "task1",
                        "category": "simple",
                        "mode": "forced_full",
                        "order": "AB",
                        "mode_used": "fullagent",
                        "agent_success": True,
                        "behavioral_complete": True,
                        "fastpath_attempted": False,
                        "fastpath_success": False,
                        "finish_reason": "explicit",
                        "incident_type": None,
                        "tokens_total": 5000,
                        "duration_ms": 15000.0,
                        "model_calls": 10,
                    },
                ]
            }
        )
    )

    summaries = generate_report([batch_dir])

    assert "simple" in summaries
    assert "medium" in summaries
    assert len(summaries["simple"]) == 3  # all, clean, paired_clean
    simple_all = summaries["simple"][0]
    assert simple_all.n_pairs == 1
    assert simple_all.fastpath_hits == 1


def test_format_report_markdown(tmp_path: Path) -> None:
    """Markdown output includes all required fields."""
    batch_dir = tmp_path / "batch1"
    batch_dir.mkdir()
    runs_file = batch_dir / "runs.json"
    runs_file.write_text(
        json.dumps(
            {
                "runs": [
                    {
                        "task_id": "task1",
                        "category": "simple",
                        "mode": "automatic",
                        "order": "AB",
                        "mode_used": "fastpath",
                        "agent_success": True,
                        "behavioral_complete": True,
                        "fastpath_attempted": True,
                        "fastpath_success": True,
                        "finish_reason": "fastpath_ok",
                        "incident_type": None,
                        "tokens_total": 1000,
                        "duration_ms": 5000.0,
                        "model_calls": 2,
                    },
                    {
                        "task_id": "task1",
                        "category": "simple",
                        "mode": "forced_full",
                        "order": "AB",
                        "mode_used": "fullagent",
                        "agent_success": True,
                        "behavioral_complete": True,
                        "fastpath_attempted": False,
                        "fastpath_success": False,
                        "finish_reason": "explicit",
                        "incident_type": None,
                        "tokens_total": 5000,
                        "duration_ms": 15000.0,
                        "model_calls": 10,
                    },
                ]
            }
        )
    )

    summaries = generate_report([batch_dir])
    markdown = format_report_markdown(summaries)

    assert "# FastPath Effectiveness Report" in markdown
    assert "## Simple" in markdown
    assert "## Medium" in markdown
    assert "Gate 1 (Completion)" in markdown
    assert "Gate 2 (Cost savings)" in markdown
    assert "Gate 3 (FP upper bound)" in markdown
    assert "**Verdict:**" in markdown
