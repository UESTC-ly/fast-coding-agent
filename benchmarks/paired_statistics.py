"""Paired AB/BA statistical inference for benchmark comparison.

Non-parametric methods for paired data, suitable when each task runs under
both conditions (Automatic and Forced Full) in randomized order. Does not
assume normality.

Primary use cases:
- Token usage difference (Automatic - Forced Full) with bootstrap CI
- Duration difference with bootstrap CI
- Completion rate difference with exact binomial CI
- Effect size quantification

All functions accept paired observations: each index i corresponds to the
same task evaluated under both conditions.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from scipy import stats  # type: ignore[import-untyped]


@dataclass(frozen=True)
class PairedComparison:
    """Result of a paired statistical test.

    Attributes:
        n_pairs: Number of paired observations (after dropping ties/NaN)
        point_estimate: Hodges-Lehmann median difference or mean difference
        ci_lower: Lower bound of 95% confidence interval
        ci_upper: Upper bound of 95% confidence interval
        p_value: Two-sided p-value (Wilcoxon or permutation test)
        effect_size: Standardized effect size (rank-biserial or Cohen's d)
        method: Description of statistical method used
    """

    n_pairs: int
    point_estimate: float
    ci_lower: float
    ci_upper: float
    p_value: float
    effect_size: float
    method: str


def wilcoxon_signed_rank(
    condition_a: Sequence[float],
    condition_b: Sequence[float],
    alternative: str = "two-sided",
) -> PairedComparison:
    """Wilcoxon signed-rank test for paired data.

    Non-parametric test for paired differences. Does not assume normality.
    Drops pairs where both values are equal (ties at zero).

    Args:
        condition_a: Measurements under condition A (e.g., Automatic tokens)
        condition_b: Measurements under condition B (e.g., Forced Full tokens)
        alternative: "two-sided", "less", or "greater"

    Returns:
        PairedComparison with Hodges-Lehmann estimator and rank-biserial r

    Raises:
        ValueError: If sequences have different lengths or fewer than 3 pairs
    """
    a = np.asarray(condition_a, dtype=float)
    b = np.asarray(condition_b, dtype=float)

    if len(a) != len(b):
        raise ValueError(f"Sequences must have equal length: {len(a)} vs {len(b)}")
    if len(a) < 3:
        raise ValueError(f"Need at least 3 pairs, got {len(a)}")

    # Drop NaN pairs
    valid = ~(np.isnan(a) | np.isnan(b))
    a = a[valid]
    b = b[valid]

    if len(a) < 3:
        raise ValueError(f"Fewer than 3 valid pairs after dropping NaN: {len(a)}")

    diff = a - b

    # All-zero differences carry no rank information. scipy returns NaN rather
    # than raising, which would silently propagate into a report as a p-value.
    nonzero = diff[diff != 0]
    if nonzero.size == 0:
        raise ValueError(
            "all paired differences are zero; the signed-rank test is undefined"
        )

    # Wilcoxon test (scipy drops zero-diffs internally)
    result = stats.wilcoxon(diff, alternative=alternative, method="auto")

    # Hodges-Lehmann estimator: median of pairwise averages
    # For signed-rank test, this is the pseudomedian of differences
    hl_est = np.median(diff)

    # 95% CI via distribution-free method (Walsh averages)
    # Approximate CI using normal approximation when n >= 10
    n = len(diff[diff != 0])  # non-zero differences
    if n >= 10:
        # Normal approximation for Wilcoxon statistic
        # CI for median difference via Hodges-Lehmann estimator
        sorted_diff = np.sort(diff[diff != 0])
        # Compute all pairwise averages for Walsh CI
        walsh_avgs = np.array(
            [(sorted_diff[i] + sorted_diff[j]) / 2 for i in range(n) for j in range(i, n)]
        )
        walsh_avgs.sort()
        # Critical value for 95% CI
        k = int(np.floor(n * (n + 1) / 4 - 1.96 * np.sqrt(n * (n + 1) * (2 * n + 1) / 24)))
        k = max(0, k)
        ci_lower = walsh_avgs[k]
        ci_upper = walsh_avgs[len(walsh_avgs) - 1 - k]
    else:
        # For small n, use wider percentile-based CI
        ci_lower = np.percentile(diff, 2.5)
        ci_upper = np.percentile(diff, 97.5)

    # Matched-pairs rank-biserial correlation, computed from the ranks directly
    # rather than from `result.statistic`: scipy returns a different statistic
    # depending on `alternative`, so deriving the effect size from it would flip
    # sign with the hypothesis being tested.
    #
    # r = (R+ - R-) / (R+ + R-), positive when condition A tends to exceed B.
    ranks = stats.rankdata(np.abs(nonzero))
    r_plus = float(np.sum(ranks[nonzero > 0]))
    r_minus = float(np.sum(ranks[nonzero < 0]))
    rank_total = r_plus + r_minus
    r_rb = (r_plus - r_minus) / rank_total if rank_total > 0 else 0.0

    return PairedComparison(
        n_pairs=len(a),
        point_estimate=float(hl_est),
        ci_lower=float(ci_lower),
        ci_upper=float(ci_upper),
        p_value=float(result.pvalue),
        effect_size=r_rb,
        method="Wilcoxon signed-rank test with Hodges-Lehmann estimator",
    )


def paired_bootstrap_ci(
    condition_a: Sequence[float],
    condition_b: Sequence[float],
    n_resamples: int = 10000,
    confidence_level: float = 0.95,
    random_seed: int | None = None,
) -> PairedComparison:
    """Bootstrap confidence interval for paired mean difference.

    Resamples pairs (not individuals) to preserve pairing structure. Suitable
    for token counts, durations, or any continuous measurement.

    Args:
        condition_a: Measurements under condition A
        condition_b: Measurements under condition B
        n_resamples: Number of bootstrap resamples
        confidence_level: CI coverage probability (default 0.95)
        random_seed: RNG seed for reproducibility

    Returns:
        PairedComparison with bootstrap percentile CI and Cohen's d

    Raises:
        ValueError: If sequences differ in length or have fewer than 3 pairs
    """
    a = np.asarray(condition_a, dtype=float)
    b = np.asarray(condition_b, dtype=float)

    if len(a) != len(b):
        raise ValueError(f"Sequences must have equal length: {len(a)} vs {len(b)}")
    if len(a) < 3:
        raise ValueError(f"Need at least 3 pairs, got {len(a)}")

    # Drop NaN pairs
    valid = ~(np.isnan(a) | np.isnan(b))
    a = a[valid]
    b = b[valid]

    if len(a) < 3:
        raise ValueError(f"Fewer than 3 valid pairs after dropping NaN: {len(a)}")

    diff = a - b
    observed_mean_diff = float(np.mean(diff))

    if n_resamples < 1:
        raise ValueError(f"n_resamples must be at least 1, got {n_resamples}")

    # Resample pair indices, not individual observations: breaking the pairing
    # would discard the within-task correlation the design exists to exploit.
    rng = np.random.default_rng(random_seed)
    n = len(diff)
    indices = rng.integers(0, n, size=(n_resamples, n))
    boot_diffs = diff[indices].mean(axis=1)

    # Percentile CI
    alpha = 1.0 - confidence_level
    ci_lower = float(np.percentile(boot_diffs, 100 * alpha / 2))
    ci_upper = float(np.percentile(boot_diffs, 100 * (1 - alpha / 2)))

    # Cohen's d for paired data: mean difference / SD of differences.
    # Zero SD means every pair moved by the same amount; the difference is then
    # perfectly consistent but not standardisable, so `d` is left undefined
    # rather than reported as 0.0, which would read as "no effect".
    sd_diff = float(np.std(diff, ddof=1))
    cohens_d = observed_mean_diff / sd_diff if sd_diff > 0 else float("nan")

    # Two-sided permutation test p-value (approximate via bootstrap)
    # Under null, differences are symmetrically distributed around 0
    p_value = float(np.mean(np.abs(boot_diffs - observed_mean_diff) >= np.abs(observed_mean_diff)))
    p_value = max(p_value, 1.0 / n_resamples)  # floor at 1/n_resamples

    return PairedComparison(
        n_pairs=len(a),
        point_estimate=observed_mean_diff,
        ci_lower=ci_lower,
        ci_upper=ci_upper,
        p_value=p_value,
        effect_size=cohens_d,
        method=f"Paired bootstrap ({n_resamples} resamples, {confidence_level:.0%} CI)",
    )


def paired_proportion_ci(
    n_discordant_favoring_a: int,
    n_discordant_favoring_b: int,
    confidence_level: float = 0.95,
) -> PairedComparison:
    """McNemar test for paired binary outcomes (e.g., task success/failure).

    Uses only discordant pairs: those where one condition succeeded and the other
    failed. Concordant pairs (both succeed or both fail) carry no information about
    the difference, so they are excluded from the test.

    Args:
        n_discordant_favoring_a: Count of pairs where A succeeded and B failed
        n_discordant_favoring_b: Count of pairs where A failed and B succeeded
        confidence_level: CI coverage probability (default 0.95)

    Returns:
        PairedComparison with risk difference and exact binomial CI

    Raises:
        ValueError: If either count is negative

    Example:
        20 tasks, Automatic vs Forced Full:
        - 15 both succeed (concordant, ignored)
        - 3 Automatic succeeds, Forced fails (n_discordant_favoring_a=3)
        - 1 Automatic fails, Forced succeeds (n_discordant_favoring_b=1)
        - 1 both fail (concordant, ignored)

        paired_proportion_ci(3, 1) tests whether the 3:1 split is significant.
    """
    if n_discordant_favoring_a < 0 or n_discordant_favoring_b < 0:
        raise ValueError(
            f"Discordant counts must be non-negative: "
            f"{n_discordant_favoring_a}, {n_discordant_favoring_b}"
        )

    n_discordant = n_discordant_favoring_a + n_discordant_favoring_b
    if n_discordant == 0:
        # No discordant pairs: both conditions agree on every task.
        # Risk difference is exactly 0 with no uncertainty.
        return PairedComparison(
            n_pairs=0,
            point_estimate=0.0,
            ci_lower=0.0,
            ci_upper=0.0,
            p_value=1.0,
            effect_size=0.0,
            method="McNemar exact test (no discordant pairs)",
        )

    # Proportion of discordant pairs favoring A
    prop_favoring_a = n_discordant_favoring_a / n_discordant

    # Exact binomial test: under null, discordant pairs split 50-50
    p_value = float(
        2.0
        * min(
            stats.binom.cdf(n_discordant_favoring_a, n_discordant, 0.5),
            stats.binom.sf(n_discordant_favoring_a - 1, n_discordant, 0.5),
        )
    )

    # Clopper-Pearson exact binomial CI for the proportion
    ci_lower_prop, ci_upper_prop = stats.binom.interval(
        confidence_level, n_discordant, prop_favoring_a
    )
    ci_lower_prop = ci_lower_prop / n_discordant
    ci_upper_prop = ci_upper_prop / n_discordant

    # Transform to risk difference scale: prop=0.5 → diff=0, prop=1.0 → diff=1.0
    # Risk difference = (p_A - p_B). If prop of discordant favoring A is p,
    # then among discordant pairs, A wins p and B wins (1-p).
    # The contribution to overall risk difference from discordant pairs is p - (1-p) = 2p - 1.
    risk_diff = 2 * prop_favoring_a - 1
    ci_lower = 2 * ci_lower_prop - 1
    ci_upper = 2 * ci_upper_prop - 1

    # Effect size: risk difference itself (no standardization for binary outcomes)
    effect_size = risk_diff

    return PairedComparison(
        n_pairs=n_discordant,
        point_estimate=risk_diff,
        ci_lower=float(ci_lower),
        ci_upper=float(ci_upper),
        p_value=p_value,
        effect_size=effect_size,
        method=f"McNemar exact test with Clopper-Pearson CI ({confidence_level:.0%})",
    )


def terminal_fastpath_false_positive_upper_bound(
    n_false_positives: int,
    n_terminal_fastpath_hits: int,
    confidence_level: float = 0.95,
) -> float:
    """One-sided exact binomial upper bound for false positive rate.

    Used to verify that terminal FastPath false positives (agent claims success
    but hidden acceptance fails) occur at an acceptably low rate. The denominator
    is clean terminal FastPath hits only — runs where `mode_used == "fastpath"`,
    the finish reason is terminal (not escalated/stuck/error), and `incident_type`
    is empty (no fixture conflict or measurement fault).

    Args:
        n_false_positives: Count of terminal FastPath hits that failed acceptance
        n_terminal_fastpath_hits: Total count of clean terminal FastPath hits
        confidence_level: Coverage probability for the upper bound (default 0.95)

    Returns:
        Upper bound on the false positive rate (one-sided Clopper-Pearson)

    Raises:
        ValueError: If counts are invalid (negative or false positives exceed hits)

    Example:
        Out of 30 clean terminal FastPath hits, 1 failed acceptance.

        upper = terminal_fastpath_false_positive_upper_bound(1, 30, 0.95)
        # upper ≈ 0.116 (11.6%)

        If upper ≤ 0.05, the false positive rate gate passes.
    """
    if n_terminal_fastpath_hits < 0:
        raise ValueError(
            f"n_terminal_fastpath_hits must be non-negative, got {n_terminal_fastpath_hits}"
        )
    if n_false_positives < 0:
        raise ValueError(
            f"n_false_positives must be non-negative, got {n_false_positives}"
        )
    if n_false_positives > n_terminal_fastpath_hits:
        raise ValueError(
            f"n_false_positives ({n_false_positives}) cannot exceed "
            f"n_terminal_fastpath_hits ({n_terminal_fastpath_hits})"
        )

    if n_terminal_fastpath_hits == 0:
        # No hits: upper bound is undefined. Return 1.0 (maximally conservative).
        return 1.0

    if n_false_positives == n_terminal_fastpath_hits:
        # All hits were false positives: upper bound is exactly 1.0.
        return 1.0

    # Clopper-Pearson one-sided upper bound using the beta distribution.
    # For k successes out of n trials, the upper bound at confidence level α
    # is the α quantile of Beta(k+1, n-k).
    upper = stats.beta.ppf(
        confidence_level,
        n_false_positives + 1,
        n_terminal_fastpath_hits - n_false_positives,
    )

    return float(upper)
