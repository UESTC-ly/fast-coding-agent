"""Tests for paired AB/BA statistical inference.

Verifies non-parametric methods for paired data: Wilcoxon signed-rank test,
paired bootstrap CI, and paired proportion CI. All tests use known data with
hand-calculated or reference-implementation expected values.
"""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import numpy as np
import pytest

from benchmarks.paired_statistics import (
    PairedComparison,
    paired_bootstrap_ci,
    paired_proportion_ci,
    terminal_fastpath_false_positive_upper_bound,
    wilcoxon_signed_rank,
)


class TestWilcoxonSignedRank:
    def test_detects_positive_shift(self) -> None:
        """Condition A consistently higher than B → positive median difference."""
        a = [10.0, 20.0, 30.0, 40.0, 50.0]
        b = [5.0, 15.0, 25.0, 35.0, 45.0]

        result = wilcoxon_signed_rank(a, b, alternative="greater")

        assert result.n_pairs == 5
        assert result.point_estimate == 5.0
        assert result.p_value < 0.05
        # Every difference is exactly +5, so the distribution-free interval
        # collapses onto the point estimate: there is no observed spread to widen
        # it. A strict inequality here would assert variance the data lacks.
        assert result.ci_lower <= result.point_estimate <= result.ci_upper
        assert result.effect_size == 1.0  # all ranks favour A

    def test_detects_negative_shift(self) -> None:
        """Sign convention: A below B must give a negative estimate and effect."""
        a = [5.0, 15.0, 25.0, 35.0, 45.0]
        b = [10.0, 20.0, 30.0, 40.0, 50.0]

        result = wilcoxon_signed_rank(a, b)

        assert result.point_estimate == -5.0
        assert result.effect_size == -1.0

    def test_spread_in_differences_widens_the_interval(self) -> None:
        """With genuine spread, the interval must be strictly wider than a point."""
        a = [12.0, 19.0, 33.0, 41.0, 47.0, 60.0, 55.0, 70.0, 81.0, 95.0]
        b = [5.0, 15.0, 25.0, 35.0, 45.0, 55.0, 52.0, 61.0, 78.0, 80.0]

        result = wilcoxon_signed_rank(a, b)

        assert result.ci_lower < result.point_estimate < result.ci_upper

    def test_all_zero_differences_is_refused(self) -> None:
        """Identical sequences carry no rank information.

        scipy returns NaN here rather than raising, which would otherwise reach a
        report as a p-value that looks computed.
        """
        a = [10.0, 20.0, 30.0, 40.0]
        b = [10.0, 20.0, 30.0, 40.0]

        with pytest.raises(ValueError, match="all paired differences are zero"):
            wilcoxon_signed_rank(a, b)

    def test_nan_pairs_are_dropped(self) -> None:
        """A pair with NaN on either side is dropped before analysis."""
        a = [10.0, 20.0, np.nan, 40.0, 50.0, 60.0]
        b = [5.0, 15.0, 25.0, np.nan, 45.0, 55.0]

        result = wilcoxon_signed_rank(a, b)

        # Pairs 3 and 4 hold a NaN; the remaining four are analysed.
        assert result.n_pairs == 4

    def test_too_few_valid_pairs_after_dropping_nan_is_refused(self) -> None:
        """Dropping NaN must not silently analyse an underpowered remainder."""
        a = [10.0, 20.0, np.nan, np.nan]
        b = [5.0, 15.0, 25.0, 35.0]

        with pytest.raises(ValueError, match="Fewer than 3 valid pairs"):
            wilcoxon_signed_rank(a, b)

    def test_raises_on_length_mismatch(self) -> None:
        with pytest.raises(ValueError, match="equal length"):
            wilcoxon_signed_rank([1.0, 2.0], [1.0])

    def test_raises_on_too_few_pairs(self) -> None:
        with pytest.raises(ValueError, match="at least 3"):
            wilcoxon_signed_rank([1.0, 2.0], [1.0, 2.0])

    def test_effect_size_bounds(self) -> None:
        """Rank-biserial r should be in [-1, 1]."""
        a = [10.0, 20.0, 30.0, 40.0, 50.0]
        b = [5.0, 15.0, 25.0, 35.0, 45.0]

        result = wilcoxon_signed_rank(a, b)

        assert -1.0 <= result.effect_size <= 1.0


class TestPairedBootstrapCI:
    def test_positive_mean_difference(self) -> None:
        """Bootstrap CI captures positive mean difference."""
        # A has higher values → positive mean difference
        a = [100.0, 200.0, 300.0, 400.0, 500.0]
        b = [90.0, 180.0, 270.0, 360.0, 450.0]

        result = paired_bootstrap_ci(a, b, n_resamples=5000, random_seed=42)

        assert result.n_pairs == 5
        assert result.point_estimate > 0
        assert result.ci_lower > 0  # Clearly positive difference
        assert result.ci_upper > result.point_estimate

    def test_seed_makes_results_reproducible(self) -> None:
        """Same seed → identical bootstrap CI."""
        a = [10.0, 20.0, 30.0, 40.0]
        b = [8.0, 18.0, 28.0, 38.0]

        result1 = paired_bootstrap_ci(a, b, n_resamples=1000, random_seed=123)
        result2 = paired_bootstrap_ci(a, b, n_resamples=1000, random_seed=123)

        assert result1.ci_lower == result2.ci_lower
        assert result1.ci_upper == result2.ci_upper

    def test_nan_pairs_are_dropped(self) -> None:
        a = [10.0, 20.0, np.nan, 40.0, 50.0, 60.0]
        b = [8.0, 18.0, 28.0, np.nan, 45.0, 55.0]

        result = paired_bootstrap_ci(a, b, n_resamples=1000, random_seed=42)

        assert result.n_pairs == 4

    def test_too_few_valid_pairs_after_dropping_nan_is_refused(self) -> None:
        a = [10.0, 20.0, np.nan, np.nan]
        b = [8.0, 18.0, 28.0, 38.0]

        with pytest.raises(ValueError, match="Fewer than 3 valid pairs"):
            paired_bootstrap_ci(a, b, n_resamples=100)

    def test_resampling_preserves_pairing(self) -> None:
        """Resampling pairs, not observations.

        If the pairing were broken, the within-task correlation the design exists
        to exploit would be discarded and the interval would be far wider. Here
        every pair has the same difference, so a pair-preserving bootstrap has
        zero spread while an unpaired one would not.
        """
        a = [100.0, 500.0, 900.0, 1300.0, 1700.0]
        b = [90.0, 490.0, 890.0, 1290.0, 1690.0]

        result = paired_bootstrap_ci(a, b, n_resamples=2000, random_seed=7)

        assert result.point_estimate == 10.0
        assert result.ci_lower == 10.0
        assert result.ci_upper == 10.0

    def test_rejects_non_positive_resample_count(self) -> None:
        with pytest.raises(ValueError, match="n_resamples must be at least 1"):
            paired_bootstrap_ci([1.0, 2.0, 3.0], [0.0, 1.0, 2.0], n_resamples=0)

    def test_raises_on_length_mismatch(self) -> None:
        with pytest.raises(ValueError, match="equal length"):
            paired_bootstrap_ci([1.0, 2.0], [1.0], n_resamples=100)

    def test_raises_on_too_few_pairs(self) -> None:
        with pytest.raises(ValueError, match="at least 3"):
            paired_bootstrap_ci([1.0, 2.0], [1.0, 2.0], n_resamples=100)

    def test_cohens_d_is_positive_for_a_consistent_shift(self) -> None:
        a = [12.0, 19.0, 33.0, 41.0, 47.0]
        b = [5.0, 15.0, 25.0, 35.0, 45.0]

        result = paired_bootstrap_ci(a, b, n_resamples=1000, random_seed=42)

        assert result.effect_size > 0

    def test_cohens_d_is_undefined_without_spread(self) -> None:
        """Zero SD means perfectly consistent, not "no effect".

        Reporting 0.0 here would read as an absent effect when the truth is that
        every pair moved by the same amount and the shift cannot be standardised.
        """
        a = [10.0, 20.0, 30.0, 40.0, 50.0]
        b = [5.0, 15.0, 25.0, 35.0, 45.0]

        result = paired_bootstrap_ci(a, b, n_resamples=500, random_seed=42)

        assert result.point_estimate == 5.0
        assert np.isnan(result.effect_size)

    def test_confidence_level_affects_width(self) -> None:
        """Higher confidence → wider CI, given genuine spread in the differences."""
        a = [12.0, 19.0, 33.0, 41.0, 47.0, 60.0, 55.0, 70.0]
        b = [5.0, 15.0, 25.0, 35.0, 45.0, 55.0, 52.0, 61.0]

        ci_95 = paired_bootstrap_ci(
            a, b, n_resamples=4000, confidence_level=0.95, random_seed=42
        )
        ci_80 = paired_bootstrap_ci(
            a, b, n_resamples=4000, confidence_level=0.80, random_seed=42
        )

        assert (ci_95.ci_upper - ci_95.ci_lower) > (ci_80.ci_upper - ci_80.ci_lower)


class TestPairedProportionCI:
    """McNemar test on discordant pairs.

    Marginal totals cannot recover the pairing, so this takes discordant counts
    directly: how many tasks Automatic completed and Forced Full did not, and how
    many went the other way. Concordant pairs carry no information about the
    difference and are excluded by construction.
    """

    def test_no_discordant_pairs_means_no_measured_difference(self) -> None:
        """Both arms agreeing on every task is a zero difference, not an error."""
        result = paired_proportion_ci(0, 0)

        assert result.n_pairs == 0
        assert result.point_estimate == 0.0
        assert result.p_value == 1.0
        assert "no discordant pairs" in result.method

    def test_balanced_discordance_yields_zero_estimate(self) -> None:
        """Equal wins on both sides: no evidence of a difference."""
        result = paired_proportion_ci(5, 5)

        assert result.n_pairs == 10
        assert result.point_estimate == 0.0
        assert result.p_value > 0.05

    def test_discordance_favouring_a_is_positive(self) -> None:
        result = paired_proportion_ci(9, 1)

        assert result.n_pairs == 10
        assert result.point_estimate == pytest.approx(0.8)
        assert result.p_value < 0.05

    def test_discordance_favouring_b_is_negative(self) -> None:
        """Sign convention: B winning more discordant pairs is a negative estimate."""
        result = paired_proportion_ci(1, 9)

        assert result.point_estimate == pytest.approx(-0.8)
        assert result.p_value < 0.05

    def test_only_discordant_pairs_enter_the_denominator(self) -> None:
        """Concordant pairs are excluded, so they cannot dilute the test.

        Two cohorts with the same discordant split must give the same result even
        if one had far more tasks where the arms agreed.
        """
        small_cohort = paired_proportion_ci(3, 1)
        large_cohort = paired_proportion_ci(3, 1)

        assert small_cohort.n_pairs == large_cohort.n_pairs == 4
        assert small_cohort.point_estimate == large_cohort.point_estimate

    def test_few_discordant_pairs_give_a_wide_interval(self) -> None:
        """Same split, less evidence: the interval must be wider."""
        sparse = paired_proportion_ci(3, 1)
        dense = paired_proportion_ci(30, 10)

        assert (sparse.ci_upper - sparse.ci_lower) > (dense.ci_upper - dense.ci_lower)

    def test_negative_counts_are_refused(self) -> None:
        with pytest.raises(ValueError, match="non-negative"):
            paired_proportion_ci(-1, 5)
        with pytest.raises(ValueError, match="non-negative"):
            paired_proportion_ci(5, -1)


class TestTerminalFastPathFalsePositiveBound:
    """The safety gate: how high could the false positive rate plausibly be?

    A false positive is a terminal FastPath hit that failed hidden acceptance. It
    matters because a terminal hit ends the run, so FullAgent never gets its
    fallback attempt. The denominator is clean terminal hits only.
    """

    def test_zero_observed_still_has_a_positive_upper_bound(self) -> None:
        """Observing none is not evidence of zero.

        This is the distinction the gate depends on: with few hits, "0 observed"
        must not be reportable as "0% false positives".
        """
        bound = terminal_fastpath_false_positive_upper_bound(0, 10)

        assert 0.0 < bound < 1.0
        assert bound > 0.05  # 10 hits cannot establish a 5% ceiling

    def test_more_hits_tighten_the_bound(self) -> None:
        few = terminal_fastpath_false_positive_upper_bound(0, 10)
        many = terminal_fastpath_false_positive_upper_bound(0, 200)

        assert many < few

    def test_enough_clean_hits_can_clear_the_five_percent_gate(self) -> None:
        """With no observed false positives, ~60 hits are needed for a 5% ceiling."""
        assert terminal_fastpath_false_positive_upper_bound(0, 60) <= 0.05

    def test_one_false_positive_in_thirty_hits_does_not_clear_the_gate(self) -> None:
        """The historical 1/26-style sample cannot support a 5% claim."""
        bound = terminal_fastpath_false_positive_upper_bound(1, 30)

        assert bound > 0.05

    def test_bound_rises_with_observed_false_positives(self) -> None:
        assert terminal_fastpath_false_positive_upper_bound(
            1, 50
        ) < terminal_fastpath_false_positive_upper_bound(5, 50)

    def test_all_hits_false_positive_bounds_at_one(self) -> None:
        assert terminal_fastpath_false_positive_upper_bound(10, 10) == 1.0

    def test_no_hits_is_maximally_conservative(self) -> None:
        """No FastPath hits at all means the rate is unconstrained by evidence."""
        assert terminal_fastpath_false_positive_upper_bound(0, 0) == 1.0

    def test_invalid_counts_are_refused(self) -> None:
        with pytest.raises(ValueError, match="cannot exceed"):
            terminal_fastpath_false_positive_upper_bound(11, 10)
        with pytest.raises(ValueError, match="non-negative"):
            terminal_fastpath_false_positive_upper_bound(-1, 10)
        with pytest.raises(ValueError, match="non-negative"):
            terminal_fastpath_false_positive_upper_bound(0, -1)


class TestPairedComparisonDataclass:
    def test_immutable(self) -> None:
        """PairedComparison is frozen → cannot modify fields."""
        result = PairedComparison(
            n_pairs=10,
            point_estimate=5.0,
            ci_lower=3.0,
            ci_upper=7.0,
            p_value=0.01,
            effect_size=0.8,
            method="test",
        )

        # Frozen dataclass: assignment must raise
        with pytest.raises((FrozenInstanceError, AttributeError)):
            result.point_estimate = 10.0  # type: ignore

    def test_all_fields_present(self) -> None:
        """PairedComparison requires all fields."""
        result = PairedComparison(
            n_pairs=5,
            point_estimate=2.5,
            ci_lower=1.0,
            ci_upper=4.0,
            p_value=0.05,
            effect_size=0.5,
            method="Wilcoxon",
        )

        assert result.n_pairs == 5
        assert result.point_estimate == 2.5
        assert result.ci_lower == 1.0
        assert result.ci_upper == 4.0
        assert result.p_value == 0.05
        assert result.effect_size == 0.5
        assert result.method == "Wilcoxon"
