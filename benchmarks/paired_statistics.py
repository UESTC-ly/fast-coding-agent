"""Paired statistics for FastPath effectiveness validation.

Implements three pre-registered statistical tests:
1. Completion rate non-inferiority (paired risk difference)
2. Cost savings confidence interval (paired bootstrap)
3. False positive rate upper bound (exact binomial)

All methods are locked by unit tests before any model experiment runs.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy import stats


# Compatibility aliases for fastpath_report.py
@dataclass(frozen=True)
class PairedComparison:
    """Result from paired comparison test (legacy interface for fastpath_report)."""

    n_pairs: int
    point_estimate: float
    ci_lower: float
    ci_upper: float
    p_value: float
    effect_size: float
    method: str



@dataclass(frozen=True)
class PairedCompletionResult:
    """Result of paired completion rate non-inferiority test.

    Tests H0: RD < -5pp vs H1: RD ≥ -5pp where RD = P(auto) - P(forced).
    """

    n_pairs: int
    automatic_successes: int
    forced_successes: int
    risk_difference: float  # percentage points
    ci_lower: float  # single-sided 95% lower bound (percentage points)
    non_inferior: bool  # True if ci_lower ≥ -5.0

    def summary(self) -> str:
        return (
            f"Paired RD: {self.risk_difference:.1f}pp "
            f"[95% CI lower: {self.ci_lower:.1f}pp], "
            f"{'✓ non-inferior' if self.non_inferior else '✗ inferior'}"
        )


@dataclass(frozen=True)
class PairedCostSavingResult:
    """Result of paired cost savings bootstrap test.

    Tests whether aggregate call saving > 0 with paired bootstrap CI.
    """

    n_pairs: int
    observed_saving: float  # 1 - sum(auto) / sum(forced)
    ci_lower: float  # single-sided 95% lower bound
    significantly_positive: bool  # True if ci_lower > 0
    total_auto_calls: int
    total_forced_calls: int

    def summary(self) -> str:
        pct = self.observed_saving * 100
        ci_pct = self.ci_lower * 100
        return (
            f"Cost saving: {pct:.1f}% "
            f"[95% CI lower: {ci_pct:.1f}%], "
            f"{'✓ significant' if self.significantly_positive else '✗ not significant'}"
        )


@dataclass(frozen=True)
class FalsePositiveRateResult:
    """Result of exact binomial false positive rate upper bound test.

    Tests whether FP rate upper bound ≤ 5%.
    """

    n_terminal_fastpath: int
    n_false_positives: int
    observed_rate: float  # proportion
    ci_upper: float  # single-sided 95% upper bound
    acceptable: bool  # True if ci_upper ≤ 0.05

    def summary(self) -> str:
        obs_pct = self.observed_rate * 100
        ci_pct = self.ci_upper * 100
        return (
            f"FP rate: {obs_pct:.1f}% ({self.n_false_positives}/{self.n_terminal_fastpath}), "
            f"[95% CI upper: {ci_pct:.1f}%], "
            f"{'✓ acceptable' if self.acceptable else '✗ unacceptable'}"
        )


def paired_risk_difference_ci(
    automatic_successes: list[bool],
    forced_successes: list[bool],
    confidence_level: float = 0.95,
    non_inferiority_margin: float = -5.0,
) -> PairedCompletionResult:
    """Compute paired risk difference with Wald CI and continuity correction.

    For paired binary data, the SE is based on discordant pairs:
    SE = sqrt( (p10 + p01) / n ) where p10 = P(auto=1, forced=0) and p01 = P(auto=0, forced=1)

    Args:
        automatic_successes: Boolean list (True = acceptance passed)
        forced_successes: Boolean list, same length and pairing
        confidence_level: CI level (default 0.95)
        non_inferiority_margin: Threshold in percentage points (default -5.0)

    Returns:
        PairedCompletionResult with single-sided lower bound

    Raises:
        ValueError: If lists have different lengths or are empty
    """
    if len(automatic_successes) != len(forced_successes):
        raise ValueError("Lists must have equal length for paired analysis")
    if len(automatic_successes) == 0:
        raise ValueError("Cannot compute CI on empty data")

    n = len(automatic_successes)
    auto_sum = sum(automatic_successes)
    forced_sum = sum(forced_successes)

    # Risk difference in proportion
    p_auto = auto_sum / n
    p_forced = forced_sum / n
    rd_prop = p_auto - p_forced

    # Count discordant pairs for paired SE
    # p10 = auto=1, forced=0; p01 = auto=0, forced=1
    n_10 = sum(
        1
        for a, f in zip(automatic_successes, forced_successes, strict=True)
        if a and not f
    )
    n_01 = sum(
        1
        for a, f in zip(automatic_successes, forced_successes, strict=True)
        if not a and f
    )

    p_10 = n_10 / n
    p_01 = n_01 / n

    # Paired SE based on discordant pairs
    se = math.sqrt((p_10 + p_01) / n) if (p_10 + p_01) > 0 else 0.0

    # Single-sided lower bound: RD - z * SE
    # For 95% single-sided, z = 1.645
    z = stats.norm.ppf(confidence_level)

    # Continuity correction: subtract 0.5/n from the lower bound
    correction = 0.5 / n
    ci_lower_prop = rd_prop - z * se - correction

    # Convert to percentage points
    rd_pp = rd_prop * 100
    ci_lower_pp = ci_lower_prop * 100

    non_inferior = bool(ci_lower_pp >= non_inferiority_margin)

    return PairedCompletionResult(
        n_pairs=n,
        automatic_successes=auto_sum,
        forced_successes=forced_sum,
        risk_difference=rd_pp,
        ci_lower=ci_lower_pp,
        non_inferior=non_inferior,
    )


def paired_bootstrap_cost_saving(
    automatic_calls: list[int],
    forced_calls: list[int],
    n_bootstrap: int = 10_000,
    confidence_level: float = 0.95,
    random_seed: int = 42,
) -> PairedCostSavingResult:
    """Compute aggregate cost saving with paired bootstrap CI.

    Cost saving = 1 - sum(automatic_calls) / sum(forced_calls)

    Bootstrap resamples task pairs with replacement, computes saving
    for each resample, then takes percentile CI.

    Args:
        automatic_calls: Model call counts for automatic mode
        forced_calls: Model call counts for forced full mode, same pairing
        n_bootstrap: Number of bootstrap iterations
        confidence_level: CI level (default 0.95)
        random_seed: Seed for reproducibility

    Returns:
        PairedCostSavingResult with single-sided lower bound

    Raises:
        ValueError: If lists have different lengths, are empty, or forced sum is zero
    """
    if len(automatic_calls) != len(forced_calls):
        raise ValueError("Lists must have equal length for paired analysis")
    if len(automatic_calls) == 0:
        raise ValueError("Cannot compute bootstrap on empty data")

    n = len(automatic_calls)
    auto_array = np.array(automatic_calls)
    forced_array = np.array(forced_calls)

    total_forced = forced_array.sum()
    if total_forced == 0:
        raise ValueError("Cannot compute cost saving when forced total is zero")

    # Observed saving
    total_auto = auto_array.sum()
    observed_saving = 1.0 - (total_auto / total_forced)

    # Bootstrap
    rng = np.random.default_rng(random_seed)
    bootstrap_savings = np.zeros(n_bootstrap)

    for i in range(n_bootstrap):
        # Resample task pairs with replacement
        indices = rng.choice(n, size=n, replace=True)
        boot_auto = auto_array[indices].sum()
        boot_forced = forced_array[indices].sum()

        if boot_forced == 0:
            # Rare edge case: resampled all zero-forced tasks
            bootstrap_savings[i] = 0.0
        else:
            bootstrap_savings[i] = 1.0 - (boot_auto / boot_forced)

    # Single-sided lower bound: alpha percentile
    alpha = 1 - confidence_level
    ci_lower = float(np.percentile(bootstrap_savings, alpha * 100))

    significantly_positive = ci_lower > 0.0

    return PairedCostSavingResult(
        n_pairs=n,
        observed_saving=observed_saving,
        ci_lower=ci_lower,
        total_auto_calls=int(total_auto),
        total_forced_calls=int(total_forced),
        significantly_positive=significantly_positive,
    )


def exact_binomial_fp_upper_bound(
    n_terminal_fastpath: int,
    n_false_positives: int,
    confidence_level: float = 0.95,
    acceptable_threshold: float = 0.05,
) -> FalsePositiveRateResult:
    """Compute exact binomial false positive rate upper bound (Clopper-Pearson).

    Args:
        n_terminal_fastpath: Total clean terminal FastPath hits
        n_false_positives: Number that failed acceptance
        confidence_level: CI level (default 0.95)
        acceptable_threshold: Upper bound threshold (default 0.05)

    Returns:
        FalsePositiveRateResult with single-sided upper bound

    Raises:
        ValueError: If n_false_positives > n_terminal_fastpath or n_terminal_fastpath < 0
    """
    if n_terminal_fastpath < 0:
        raise ValueError("n_terminal_fastpath cannot be negative")
    if n_false_positives > n_terminal_fastpath:
        raise ValueError("n_false_positives cannot exceed n_terminal_fastpath")
    if n_false_positives < 0:
        raise ValueError("n_false_positives cannot be negative")

    if n_terminal_fastpath == 0:
        # No terminal FastPath hits: can't estimate FP rate
        # Return placeholder with ci_upper = 1.0 (maximally conservative)
        return FalsePositiveRateResult(
            n_terminal_fastpath=0,
            n_false_positives=0,
            observed_rate=0.0,
            ci_upper=1.0,
            acceptable=False,  # Insufficient evidence
        )

    observed_rate = n_false_positives / n_terminal_fastpath

    # Clopper-Pearson upper bound: single-sided
    # Use beta distribution: upper = Beta_inv(1 - alpha; k+1, n-k)
    # where k = n_false_positives, n = n_terminal_fastpath
    #
    # scipy.stats.beta.ppf(1 - alpha, a=k+1, b=n-k)
    alpha = 1 - confidence_level
    if n_false_positives == n_terminal_fastpath:
        ci_upper = 1.0
    else:
        ci_upper = stats.beta.ppf(
            1 - alpha,
            a=n_false_positives + 1,
            b=n_terminal_fastpath - n_false_positives,
        )

    # Edge case: if all succeed (k=0), beta.ppf can return NaN; use alternative formula
    if n_false_positives == 0:
        # Wilson score upper bound for 0 successes: 1 - alpha^(1/n)
        ci_upper = 1.0 - alpha ** (1 / n_terminal_fastpath)

    acceptable = bool(ci_upper <= acceptable_threshold)

    return FalsePositiveRateResult(
        n_terminal_fastpath=n_terminal_fastpath,
        n_false_positives=n_false_positives,
        observed_rate=observed_rate,
        ci_upper=float(ci_upper),
        acceptable=acceptable,
    )


@dataclass(frozen=True)
class IncompleteBatchAudit:
    """Audit result for incomplete batch detection."""

    planned_count: int
    actual_count: int
    missing_ids: frozenset[str]
    extra_ids: frozenset[str]
    duplicate_ids: frozenset[str]
    is_complete: bool

    def summary(self) -> str:
        if self.is_complete:
            return f"✓ Complete: {self.actual_count}/{self.planned_count} runs"

        issues = []
        if self.missing_ids:
            issues.append(f"{len(self.missing_ids)} missing")
        if self.extra_ids:
            issues.append(f"{len(self.extra_ids)} extra")
        if self.duplicate_ids:
            issues.append(f"{len(self.duplicate_ids)} duplicates")

        return f"✗ Incomplete: {self.actual_count}/{self.planned_count} runs ({', '.join(issues)})"


def audit_batch_completeness(
    planned_run_ids: set[str],
    actual_run_ids: list[str],
) -> IncompleteBatchAudit:
    """Detect missing, extra, or duplicate runs in a batch.

    Args:
        planned_run_ids: Set of expected run IDs from schedule
        actual_run_ids: List of run IDs from actual receipts (may contain duplicates)

    Returns:
        IncompleteBatchAudit with detected inconsistencies
    """
    planned_set = frozenset(planned_run_ids)
    actual_set = set(actual_run_ids)

    # Detect duplicates
    seen = set()
    duplicates = set()
    for run_id in actual_run_ids:
        if run_id in seen:
            duplicates.add(run_id)
        seen.add(run_id)

    missing = planned_set - actual_set
    extra = actual_set - planned_set

    is_complete = (
        len(missing) == 0
        and len(extra) == 0
        and len(duplicates) == 0
        and len(actual_run_ids) == len(planned_set)
    )

    return IncompleteBatchAudit(
        planned_count=len(planned_set),
        actual_count=len(actual_run_ids),
        missing_ids=frozenset(missing),
        extra_ids=frozenset(extra),
        duplicate_ids=frozenset(duplicates),
        is_complete=is_complete,
    )


# ============================================================================
# Compatibility functions for fastpath_report.py (legacy interface)
# ============================================================================


def paired_proportion_ci(
    n_discordant_favoring_a: int,
    n_discordant_favoring_b: int,
    confidence_level: float = 0.95,
) -> PairedComparison:
    """McNemar test for paired proportions (legacy interface).

    Args:
        n_discordant_favoring_a: Count where A succeeded but B failed
        n_discordant_favoring_b: Count where B succeeded but A failed
        confidence_level: CI level (default 0.95)

    Returns:
        PairedComparison with risk difference and CI
    """
    n_discordant = n_discordant_favoring_a + n_discordant_favoring_b
    if n_discordant == 0:
        # No discordant pairs → RD = 0, but wide CI due to zero information
        return PairedComparison(
            n_pairs=0,
            point_estimate=0.0,
            ci_lower=-1.0,
            ci_upper=1.0,
            p_value=1.0,
            effect_size=0.0,
            method="McNemar (no discordant pairs)",
        )

    # McNemar point estimate: (n_A - n_B) / (n_A + n_B)
    rd = (n_discordant_favoring_a - n_discordant_favoring_b) / n_discordant

    # Wald CI for discordant pairs
    # SE = sqrt((n_A + n_B) / (n_A + n_B)^2) = 1 / sqrt(n_A + n_B)
    se = 1.0 / math.sqrt(n_discordant)
    z = stats.norm.ppf((1 + confidence_level) / 2)
    ci_lower = rd - z * se
    ci_upper = rd + z * se

    # McNemar p-value (two-sided)
    chi2 = (abs(n_discordant_favoring_a - n_discordant_favoring_b) - 1) ** 2 / n_discordant
    p_value = 1.0 - stats.chi2.cdf(chi2, df=1)

    return PairedComparison(
        n_pairs=n_discordant,
        point_estimate=rd,
        ci_lower=ci_lower,
        ci_upper=ci_upper,
        p_value=p_value,
        effect_size=rd,
        method="McNemar exact test",
    )


def paired_bootstrap_ci(
    condition_a: list[int | float],
    condition_b: list[int | float],
    n_resamples: int = 10_000,
    confidence_level: float = 0.95,
    random_seed: int | None = None,
) -> PairedComparison:
    """Paired bootstrap CI for cost savings (legacy interface).

    Computes: mean_A - mean_B as absolute difference (calls saved).

    Args:
        condition_a: Baseline condition (e.g., forced_full calls)
        condition_b: Treatment condition (e.g., automatic calls)
        n_resamples: Bootstrap iterations (default 10,000)
        confidence_level: CI level (default 0.95)
        random_seed: Random seed for reproducibility

    Returns:
        PairedComparison with absolute savings estimate and CI
    """
    if len(condition_a) != len(condition_b):
        raise ValueError("Conditions must have equal length for paired analysis")
    if len(condition_a) == 0:
        raise ValueError("Cannot compute CI on empty data")

    n = len(condition_a)
    a_arr = np.array(condition_a, dtype=float)
    b_arr = np.array(condition_b, dtype=float)

    # Observed absolute savings: A - B
    mean_a = a_arr.mean()
    mean_b = b_arr.mean()
    observed_savings = mean_a - mean_b

    # Paired bootstrap
    rng = np.random.default_rng(random_seed)
    bootstrap_savings = []
    for _ in range(n_resamples):
        indices = rng.choice(n, size=n, replace=True)
        a_sample = a_arr[indices]
        b_sample = b_arr[indices]
        savings = a_sample.mean() - b_sample.mean()
        bootstrap_savings.append(savings)

    # Percentile CI
    alpha = 1 - confidence_level
    ci_lower = float(np.percentile(bootstrap_savings, alpha / 2 * 100))
    ci_upper = float(np.percentile(bootstrap_savings, (1 - alpha / 2) * 100))

    return PairedComparison(
        n_pairs=n,
        point_estimate=observed_savings,
        ci_lower=ci_lower,
        ci_upper=ci_upper,
        p_value=float("nan"),  # Not computed in bootstrap
        effect_size=observed_savings,
        method=f"paired bootstrap ({n_resamples} resamples)",
    )


def terminal_fastpath_false_positive_upper_bound(
    n_false_positives: int,
    n_terminal_fastpath_hits: int,
    confidence_level: float = 0.95,
) -> float:
    """Exact binomial upper bound for terminal FastPath FP rate (legacy interface).

    Args:
        n_false_positives: Terminal FastPath hits that failed acceptance
        n_terminal_fastpath_hits: Total terminal FastPath hits
        confidence_level: CI level (default 0.95)

    Returns:
        Single-sided upper bound on FP rate
    """
    result = exact_binomial_fp_upper_bound(
        n_terminal_fastpath=n_terminal_fastpath_hits,
        n_false_positives=n_false_positives,
        confidence_level=confidence_level,
    )
    return result.ci_upper
