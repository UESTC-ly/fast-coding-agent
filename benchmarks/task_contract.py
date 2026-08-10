"""Task contract validation for sealed FastPath experiments.

A task can only measure routing policy if its hidden acceptance checks behaviour
the statement actually implies. v1 tasks carry only an `acceptance_command`, so
whether the test asks for something the statement never stated is invisible until
a model fails and someone reads the diff — which is exactly when changing the
task would bias the result.

Schema v2 makes the contract explicit and machine-checkable at load time:

    baseline_behavior  what the unmodified code observably does
    target_behavior    what the fixed code must observably do
    success_criteria   the individual assertions acceptance is allowed to make

These are declared per task, audited by someone other than the author, and frozen
with the suite hash before any model runs.

What this module checks is structural: presence, type, and shape. It deliberately
does not judge whether a criterion is *derivable* from the statement — that is a
human audit, and a validator that pretended to do it would launder unaudited
tasks into the denominator. Nothing here branches on a task id, model, or
difficulty.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

SCHEMA_V1: Final = 1
SCHEMA_V2: Final = 2
KNOWN_SCHEMA_VERSIONS: Final = frozenset({SCHEMA_V1, SCHEMA_V2})

# Behavioural contract fields required by v2.
CONTRACT_FIELDS: Final = ("baseline_behavior", "target_behavior", "success_criteria")

# One assertion cannot express both "the new behaviour works" and "the old
# behaviour still works", and a contract that cannot express regression is how a
# passing patch silently breaks a neighbouring case.
MIN_SUCCESS_CRITERIA: Final = 2

# Phrases that describe source shape rather than observable behaviour. A contract
# written in these terms cannot distinguish two legitimate implementations, so it
# scores implementation style instead of task completion.
_IMPLEMENTATION_MARKERS: Final = (
    "line number",
    "lineno",
    "source code contains",
    "must call",
    "calls the method",
    "variable named",
    "function named",
    "method named",
    "exactly the string",
)


@dataclass(frozen=True)
class ContractViolation:
    """One reason a task is not admissible."""

    task_id: str
    field: str
    problem: str

    def __str__(self) -> str:
        return f"{self.task_id}: {self.field}: {self.problem}"


def task_schema_version(task: dict[str, Any], *, suite_default: int) -> int:
    """Resolve one task's schema version, falling back to its suite's."""
    raw = task.get("schema_version", suite_default)
    if not isinstance(raw, int) or isinstance(raw, bool):
        raise ValueError(
            f"{task.get('id', '<unknown>')}: schema_version must be an integer"
        )
    if raw not in KNOWN_SCHEMA_VERSIONS:
        raise ValueError(
            f"{task.get('id', '<unknown>')}: unknown schema_version {raw} "
            f"(known: {sorted(KNOWN_SCHEMA_VERSIONS)})"
        )
    return raw


def _check_text_field(
    task_id: str, field: str, value: Any
) -> list[ContractViolation]:
    if not isinstance(value, str) or not value.strip():
        return [ContractViolation(task_id, field, "must be a non-empty string")]
    lowered = value.lower()
    return [
        ContractViolation(
            task_id,
            field,
            f"describes source shape rather than observable behaviour: {marker!r}",
        )
        for marker in _IMPLEMENTATION_MARKERS
        if marker in lowered
    ]


def _check_success_criteria(task_id: str, value: Any) -> list[ContractViolation]:
    if not isinstance(value, list):
        return [ContractViolation(task_id, "success_criteria", "must be a list")]
    if len(value) < MIN_SUCCESS_CRITERIA:
        return [
            ContractViolation(
                task_id,
                "success_criteria",
                f"needs at least {MIN_SUCCESS_CRITERIA} assertions, got {len(value)}",
            )
        ]

    violations: list[ContractViolation] = []
    seen: set[str] = set()
    for index, item in enumerate(value):
        label = f"success_criteria[{index}]"
        if not isinstance(item, str) or not item.strip():
            violations.append(
                ContractViolation(task_id, label, "must be a non-empty string")
            )
            continue
        normalised = " ".join(item.lower().split())
        if normalised in seen:
            # A duplicated assertion inflates apparent coverage without testing
            # anything more.
            violations.append(
                ContractViolation(task_id, label, "duplicates an earlier assertion")
            )
        seen.add(normalised)
        violations.extend(_check_text_field(task_id, label, item))
    return violations


def validate_task_contract(
    task: dict[str, Any], *, suite_default: int
) -> list[ContractViolation]:
    """Structural admissibility of one task. v1 tasks are exempt.

    v1 predates the contract fields and is retained so retired cohorts stay
    loadable and auditable offline. New experiment suites declare v2, which makes
    the omission of a contract a load-time failure rather than a silent gap.
    """
    task_id = str(task.get("id", "<unknown>"))
    if task_schema_version(task, suite_default=suite_default) == SCHEMA_V1:
        return []

    violations: list[ContractViolation] = []
    for field in CONTRACT_FIELDS:
        if field not in task:
            violations.append(
                ContractViolation(task_id, field, "required by schema_version 2")
            )
    if violations:
        return violations

    violations.extend(
        _check_text_field(task_id, "baseline_behavior", task["baseline_behavior"])
    )
    violations.extend(
        _check_text_field(task_id, "target_behavior", task["target_behavior"])
    )
    violations.extend(_check_success_criteria(task_id, task["success_criteria"]))

    # A contract whose baseline and target read identically cannot distinguish a
    # fixed repository from an untouched one.
    if not violations:
        baseline = " ".join(str(task["baseline_behavior"]).lower().split())
        target = " ".join(str(task["target_behavior"]).lower().split())
        if baseline == target:
            violations.append(
                ContractViolation(
                    task_id,
                    "target_behavior",
                    "is identical to baseline_behavior, so no change is specified",
                )
            )
    return violations


def validate_task_contracts(
    tasks: list[dict[str, Any]], *, suite_default: int
) -> list[ContractViolation]:
    """Every violation across a bundle, ordered by task then field."""
    violations: list[ContractViolation] = []
    for task in tasks:
        violations.extend(validate_task_contract(task, suite_default=suite_default))
    return violations


def format_violations(violations: list[ContractViolation]) -> str:
    """A refusal listing every inadmissible task, not just the first."""
    affected = sorted({item.task_id for item in violations})
    lines = [
        f"Task contract audit failed: {len(violations)} violation(s) "
        f"across {len(affected)} task(s)."
    ]
    lines.extend(f"  {item}" for item in violations)
    lines.append("No fixture was provisioned and no model call was made.")
    return "\n".join(lines)
