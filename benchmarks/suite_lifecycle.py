"""Generic lifecycle policy for benchmark task manifests.

A manifest may declare a lifecycle status. That status — never a task id, model
name, difficulty, or error string — decides which *live* operations the manifest
still authorises.

Offline use is deliberately outside this policy: loading, listing, and auditing
a manifest must keep working after its cohort is retired, otherwise historical
receipts stop being interpretable. Operations that provision fixtures or spend
model calls instead fail closed, so a retired cohort cannot be run again by
passing the old default arguments.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

# Live operations a manifest can authorise. Both provision repositories and
# execute code; `execute` additionally spends model calls.
OPERATION_EXECUTE: Final = "execute"
OPERATION_VERIFY_FIXTURES: Final = "verify_fixtures"
LIVE_OPERATIONS: Final = frozenset({OPERATION_EXECUTE, OPERATION_VERIFY_FIXTURES})

STATUS_ACTIVE: Final = "active"
STATUS_RETIRED: Final = "retired"

# Closed vocabulary. An unrecognised status is a load error rather than an
# implicit `active`, so a typo cannot silently re-authorise a retired cohort.
_POLICY: Final[dict[str, frozenset[str]]] = {
    STATUS_ACTIVE: LIVE_OPERATIONS,
    STATUS_RETIRED: frozenset(),
}

# Allowlisted lifecycle keys. Unknown keys are rejected so a misspelled
# `statuss` cannot leave a manifest silently active.
LIFECYCLE_FIELDS: Final = frozenset(
    {"status", "reason", "references", "effective_date"}
)

_LIFECYCLE_KEY: Final = "lifecycle"


@dataclass(frozen=True)
class SuiteLifecycle:
    """One manifest's declared lifecycle and the operations it authorises."""

    manifest: Path
    status: str
    reason: str = ""
    effective_date: str = ""
    references: tuple[str, ...] = field(default_factory=tuple)

    def permits(self, operation: str) -> bool:
        """Whether this manifest still authorises `operation`."""
        if operation not in LIVE_OPERATIONS:
            raise ValueError(f"unknown lifecycle operation: {operation!r}")
        return operation in _POLICY[self.status]


def parse_lifecycle(manifest: Path, data: dict[str, Any]) -> SuiteLifecycle:
    """Read one manifest's lifecycle block, defaulting to `active`.

    A manifest without a lifecycle block stays active. That default is required
    for shared read-only manifests, which cannot be annotated in place.
    """
    raw = data.get(_LIFECYCLE_KEY)
    if raw is None:
        return SuiteLifecycle(manifest=manifest, status=STATUS_ACTIVE)
    if not isinstance(raw, dict):
        raise ValueError(f"{manifest}: lifecycle must be an object")

    unsupported = sorted(set(raw) - LIFECYCLE_FIELDS)
    if unsupported:
        raise ValueError(f"{manifest}: unsupported lifecycle fields: {unsupported}")

    status = raw.get("status")
    if not isinstance(status, str) or status not in _POLICY:
        raise ValueError(
            f"{manifest}: unknown lifecycle status: {status!r} "
            f"(known: {sorted(_POLICY)})"
        )

    reason = raw.get("reason", "")
    if not isinstance(reason, str):
        raise ValueError(f"{manifest}: lifecycle reason must be a string")
    effective_date = raw.get("effective_date", "")
    if not isinstance(effective_date, str):
        raise ValueError(f"{manifest}: lifecycle effective_date must be a string")

    raw_references = raw.get("references", [])
    if not isinstance(raw_references, list) or not all(
        isinstance(item, str) for item in raw_references
    ):
        raise ValueError(f"{manifest}: lifecycle references must be a list of strings")

    # A non-active status without a stated reason would leave a refusal
    # unexplainable from the receipt alone.
    if status != STATUS_ACTIVE and not reason.strip():
        raise ValueError(f"{manifest}: lifecycle status {status!r} requires a reason")

    return SuiteLifecycle(
        manifest=manifest,
        status=status,
        reason=reason,
        effective_date=effective_date,
        references=tuple(raw_references),
    )


def refusals(
    lifecycles: list[SuiteLifecycle], operation: str
) -> list[SuiteLifecycle]:
    """Every manifest in the bundle that refuses `operation`.

    All manifests are checked, not only the entry point, so wrapping a retired
    manifest in a fresh suite cannot re-authorise it.
    """
    return [item for item in lifecycles if not item.permits(operation)]


def format_refusal(operation: str, refusing: list[SuiteLifecycle]) -> str:
    """A refusal explaining which manifest withheld authorisation, and why."""
    lines = [
        f"Refusing --{operation.replace('_', '-')}: "
        f"{len(refusing)} manifest(s) do not authorise it."
    ]
    for item in refusing:
        lines.append(f"  {item.manifest}")
        lines.append(f"    status: {item.status}")
        if item.effective_date:
            lines.append(f"    effective: {item.effective_date}")
        lines.append(f"    reason: {item.reason}")
        for reference in item.references:
            lines.append(f"    see: {reference}")
    lines.append("No fixture was provisioned and no model call was made.")
    return "\n".join(lines)
