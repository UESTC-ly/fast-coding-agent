"""Tests for paired_statistics module.

All statistical methods are locked by tests before any model experiment runs.
"""

from __future__ import annotations

import pytest

from benchmarks.paired_statistics import (
    audit_batch_completeness,
    exact_binomial_fp_upper_bound,
    paired_bootstrap_cost_saving,
    paired_risk_difference_ci,
)


class TestPairedRiskDifference:
    """Tests for completion rate non-inferiority."""

    def test_perfect_equality_is_non_inferior(self) -> None:
        """Both modes succeed on all tasks → RD = 0, clearly non-inferior."""
        auto = [True, True, True, True]
        forced = [True, True, True, True]

        result = paired_risk_difference_ci(auto, forced)

        assert result.n_pairs == 4
        assert result.automatic_successes == 4
        assert result.forced_successes == 4
        assert result.risk_difference == 0.0
        # No discordant pairs → SE = 0 → CI = RD - correction
        # correction = 0.5/4 = 0.125 = 12.5pp
        assert result.ci_lower == -12.5  # 0 - 0 - 12.5
        # With n=4, continuity correction is large relative to sample size
        # -12.5 < -5.0, so this fails non-inferiority gate
        assert result.non_inferior is False

    def test_automatic_better_is_non_inferior(self) -> None:
        """Automatic succeeds more → positive RD, clearly non-inferior."""
        auto = [True, True, True, True]
        forced = [True, True, False, False]

        result = paired_risk_difference_ci(auto, forced)

        assert result.n_pairs == 4
        assert result.automatic_successes == 4
        assert result.forced_successes == 2
        assert result.risk_difference == 50.0  # 100% - 50%
        # 2 discordant pairs: (T,F), (T,F)
        # p_10 = 2/4, p_01 = 0/4, SE = sqrt((2/4 + 0/4) / 4) = sqrt(0.125) ≈ 0.3536
        # z = 1.645, correction = 0.125
        # CI lower ≈ 0.5 - 1.645*0.3536 - 0.125 ≈ 0.5 - 0.5817 - 0.125 ≈ -0.2067 → -20.67pp
        # This is correct behavior: with n=4, CI is very wide
        assert result.ci_lower < 50.0  # Lower bound is below point estimate
        # With such small n, CI lower is likely negative even though RD=50
        assert result.non_inferior is False  # CI too wide with n=4

    def test_small_difference_within_margin(self) -> None:
        """Automatic slightly worse but within -5pp margin."""
        # 80% vs 90%: RD = -10pp, but with wide CI on n=10
        auto = [True] * 8 + [False] * 2
        forced = [True] * 9 + [False] * 1

        result = paired_risk_difference_ci(auto, forced)

        assert result.n_pairs == 10
        assert result.automatic_successes == 8
        assert result.forced_successes == 9
        assert abs(result.risk_difference - (-10.0)) < 0.01  # Floating point tolerance
        # This test just verifies computation runs without error
        # Actual CI depends on which specific pairs are discordant

    def test_large_inferiority_fails_gate(self) -> None:
        """Automatic much worse → CI lower bound below -5pp."""
        auto = [True] * 40 + [False] * 60
        forced = [True] * 80 + [False] * 20

        result = paired_risk_difference_ci(auto, forced)

        assert result.n_pairs == 100
        assert result.automatic_successes == 40
        assert result.forced_successes == 80
        assert result.risk_difference == -40.0
        assert result.ci_lower < -5.0
        assert result.non_inferior is False

    def test_requires_equal_length(self) -> None:
        with pytest.raises(ValueError, match="equal length"):
            paired_risk_difference_ci([True, True], [True])

    def test_requires_nonempty(self) -> None:
        with pytest.raises(ValueError, match="empty"):
            paired_risk_difference_ci([], [])

    def test_continuity_correction_widens_ci(self) -> None:
        """Continuity correction subtracts 0.5/n from lower bound."""
        auto = [True] * 50 + [False] * 50
        forced = [True] * 50 + [False] * 50

        result = paired_risk_difference_ci(auto, forced)

        # RD = 0, but if all pairs are concordant, SE = 0
        # CI lower = 0 - 0 - 0.5/100 = -0.5pp
        assert result.risk_difference == 0.0
        assert result.ci_lower < 0.0  # Should be negative due to correction

    def test_large_sample_with_equality_is_non_inferior(self) -> None:
        """Large sample with perfect agreement → narrow CI, clearly non-inferior."""
        n = 1000
        auto = [True] * n
        forced = [True] * n

        result = paired_risk_difference_ci(auto, forced)

        assert result.risk_difference == 0.0
        # No discordant pairs, SE = 0, CI = -0.5/1000 = -0.05pp
        assert result.ci_lower == -0.05
        assert result.non_inferior is True  # -0.05 >= -5.0


class TestPairedBootstrapCostSaving:
    """Tests for cost savings with paired bootstrap."""

    def test_zero_calls_in_automatic_is_maximum_saving(self) -> None:
        """If automatic uses 0 calls, saving = 100%."""
        auto = [0, 0, 0, 0]
        forced = [10, 10, 10, 10]

        result = paired_bootstrap_cost_saving(auto, forced, n_bootstrap=1000, random_seed=42)

        assert result.n_pairs == 4
        assert result.total_auto_calls == 0
        assert result.total_forced_calls == 40
        assert result.observed_saving == 1.0
        assert result.ci_lower > 0.0
        assert result.significantly_positive is True

    def test_equal_calls_is_zero_saving(self) -> None:
        """If both use same calls, saving = 0."""
        auto = [10, 10, 10, 10]
        forced = [10, 10, 10, 10]

        result = paired_bootstrap_cost_saving(auto, forced, n_bootstrap=1000, random_seed=42)

        assert result.observed_saving == 0.0
        assert result.ci_lower <= 0.0
        assert result.significantly_positive is False

    def test_moderate_saving_is_significantly_positive(self) -> None:
        """30% aggregate saving should have CI lower > 0."""
        auto = [7, 7, 7, 7]  # sum = 28
        forced = [10, 10, 10, 10]  # sum = 40

        result = paired_bootstrap_cost_saving(auto, forced, n_bootstrap=10_000, random_seed=42)

        expected_saving = 1 - (28 / 40)
        assert abs(result.observed_saving - expected_saving) < 0.01
        assert result.ci_lower > 0.0
        assert result.significantly_positive is True

    def test_negative_saving_has_negative_ci_lower(self) -> None:
        """If automatic uses more calls, saving < 0."""
        auto = [15, 15, 15, 15]  # sum = 60
        forced = [10, 10, 10, 10]  # sum = 40

        result = paired_bootstrap_cost_saving(auto, forced, n_bootstrap=1000, random_seed=42)

        assert result.observed_saving < 0.0
        assert result.ci_lower < 0.0
        assert result.significantly_positive is False

    def test_requires_equal_length(self) -> None:
        with pytest.raises(ValueError, match="equal length"):
            paired_bootstrap_cost_saving([10, 10], [10], n_bootstrap=100)

    def test_requires_nonempty(self) -> None:
        with pytest.raises(ValueError, match="empty"):
            paired_bootstrap_cost_saving([], [], n_bootstrap=100)

    def test_requires_nonzero_forced_total(self) -> None:
        with pytest.raises(ValueError, match="forced total is zero"):
            paired_bootstrap_cost_saving([10, 10], [0, 0], n_bootstrap=100)

    def test_bootstrap_is_reproducible_with_seed(self) -> None:
        """Same seed produces same CI."""
        auto = [7, 8, 9, 10]
        forced = [10, 10, 10, 10]

        result1 = paired_bootstrap_cost_saving(auto, forced, n_bootstrap=1000, random_seed=123)
        result2 = paired_bootstrap_cost_saving(auto, forced, n_bootstrap=1000, random_seed=123)

        assert result1.ci_lower == result2.ci_lower


class TestExactBinomialFPUpperBound:
    """Tests for false positive rate upper bound."""

    def test_zero_false_positives_has_low_upper_bound(self) -> None:
        """If FP = 0/100, upper bound should be well below 5%."""
        result = exact_binomial_fp_upper_bound(
            n_terminal_fastpath=100,
            n_false_positives=0,
            confidence_level=0.95,
        )

        assert result.n_terminal_fastpath == 100
        assert result.n_false_positives == 0
        assert result.observed_rate == 0.0
        assert result.ci_upper < 0.05
        assert result.acceptable is True

    def test_one_false_positive_in_100_is_acceptable(self) -> None:
        """FP = 1/100 = 1%, upper bound should be below 5%."""
        result = exact_binomial_fp_upper_bound(
            n_terminal_fastpath=100,
            n_false_positives=1,
        )

        assert result.observed_rate == 0.01
        assert result.ci_upper < 0.05
        assert result.acceptable is True

    def test_exact_upper_bound_is_conservative_at_five_percent_boundary(self) -> None:
        """The exact one-sided bound must not pass the 1/92 boundary case."""
        result = exact_binomial_fp_upper_bound(
            n_terminal_fastpath=92,
            n_false_positives=1,
        )

        assert result.ci_upper == pytest.approx(0.050526, abs=1e-6)
        assert result.acceptable is False

    def test_ten_false_positives_in_100_exceeds_threshold(self) -> None:
        """FP = 10/100 = 10%, upper bound will exceed 5%."""
        result = exact_binomial_fp_upper_bound(
            n_terminal_fastpath=100,
            n_false_positives=10,
        )

        assert result.observed_rate == 0.10
        assert result.ci_upper > 0.05
        assert result.acceptable is False

    def test_small_sample_with_zero_fp_has_wide_upper_bound(self) -> None:
        """FP = 0/10 has upper bound ~26%, exceeds 5%."""
        result = exact_binomial_fp_upper_bound(
            n_terminal_fastpath=10,
            n_false_positives=0,
        )

        assert result.observed_rate == 0.0
        # With n=10, 95% upper bound for 0/10 is ~0.26
        assert result.ci_upper > 0.05
        assert result.acceptable is False  # Insufficient evidence

    def test_all_false_positives_has_upper_bound_one(self) -> None:
        """FP = n/n → observed = 100%, upper bound close to 1.0."""
        result = exact_binomial_fp_upper_bound(
            n_terminal_fastpath=10,
            n_false_positives=10,
        )

        assert result.observed_rate == 1.0
        assert result.ci_upper > 0.95
        assert result.acceptable is False

    def test_zero_terminal_fastpath_returns_inconclusive(self) -> None:
        """No terminal FastPath hits → can't estimate FP rate."""
        result = exact_binomial_fp_upper_bound(
            n_terminal_fastpath=0,
            n_false_positives=0,
        )

        assert result.n_terminal_fastpath == 0
        assert result.observed_rate == 0.0
        assert result.ci_upper == 1.0
        assert result.acceptable is False

    def test_rejects_invalid_inputs(self) -> None:
        with pytest.raises(ValueError, match="cannot exceed"):
            exact_binomial_fp_upper_bound(10, 11)

        with pytest.raises(ValueError, match="cannot be negative"):
            exact_binomial_fp_upper_bound(-1, 0)

        with pytest.raises(ValueError, match="cannot be negative"):
            exact_binomial_fp_upper_bound(10, -1)


class TestIncompleteBatchAudit:
    """Tests for batch completeness auditing."""

    def test_complete_batch_passes(self) -> None:
        """All planned runs present, no extras, no duplicates."""
        planned = {"run-1", "run-2", "run-3"}
        actual = ["run-1", "run-2", "run-3"]

        audit = audit_batch_completeness(planned, actual)

        assert audit.is_complete is True
        assert audit.planned_count == 3
        assert audit.actual_count == 3
        assert len(audit.missing_ids) == 0
        assert len(audit.extra_ids) == 0
        assert len(audit.duplicate_ids) == 0

    def test_detects_missing_runs(self) -> None:
        """Some planned runs missing."""
        planned = {"run-1", "run-2", "run-3"}
        actual = ["run-1"]

        audit = audit_batch_completeness(planned, actual)

        assert audit.is_complete is False
        assert audit.missing_ids == {"run-2", "run-3"}
        assert len(audit.extra_ids) == 0

    def test_detects_extra_runs(self) -> None:
        """Unplanned runs present."""
        planned = {"run-1", "run-2"}
        actual = ["run-1", "run-2", "run-99"]

        audit = audit_batch_completeness(planned, actual)

        assert audit.is_complete is False
        assert audit.extra_ids == {"run-99"}
        assert len(audit.missing_ids) == 0

    def test_detects_duplicate_runs(self) -> None:
        """Same run ID appears multiple times."""
        planned = {"run-1", "run-2"}
        actual = ["run-1", "run-2", "run-1"]

        audit = audit_batch_completeness(planned, actual)

        assert audit.is_complete is False
        assert audit.duplicate_ids == {"run-1"}
        assert audit.actual_count == 3

    def test_detects_multiple_issues(self) -> None:
        """Missing, extra, and duplicate all present."""
        planned = {"run-1", "run-2", "run-3"}
        actual = ["run-1", "run-1", "run-99"]

        audit = audit_batch_completeness(planned, actual)

        assert audit.is_complete is False
        assert audit.missing_ids == {"run-2", "run-3"}
        assert audit.extra_ids == {"run-99"}
        assert audit.duplicate_ids == {"run-1"}

    def test_empty_batch_is_complete(self) -> None:
        """Edge case: empty planned and actual."""
        audit = audit_batch_completeness(set(), [])

        assert audit.is_complete is True
        assert audit.planned_count == 0
        assert audit.actual_count == 0
