"""Sealed experiment protocol: prevent post-hoc task modification.

A sealed manifest locks the task content before any model calls, so results
cannot be cherry-picked by editing tasks that produced unwanted outcomes.

Workflow:
  1. Author creates tasks and validates contracts
  2. `seal_suite(manifest_path)` generates a .sealed.json with SHA-256 digest
  3. Independent reviewer verifies pre-registration gates and approves
  4. `--execute` verifies digest matches before provisioning or model calls
  5. RunRecords embed the sealed manifest hash for audit trail

Sealed manifests do NOT lock runtime metadata (python version, packages,
environment variables), since those are legitimately platform-dependent.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

# Fields that must not change after sealing. Runtime overrides (python version,
# packages, environment) are deliberately excluded — those are platform config,
# not task content.
DEFAULT_IMMUTABLE_FIELDS = frozenset({
    "id",
    "statement",
    "source_statement",
    "files_hint",
    "allowed_paths",
    "test_patch",
    "source_patch",
    "category",
    "repository_url",
    "base_commit",
    "acceptance_command",
    "runtime_python",
    "runtime_packages",
    "runtime_environment",
    "prepare_commands",
    "fixture",
    "baseline_behavior",
    "target_behavior",
    "success_criteria",
})


@dataclass(frozen=True)
class PreRegisteredGates:
    """The three effectiveness gates that must hold before claiming FastPath works.

    Values here are baked into the sealed manifest before any run, so changing
    them after seeing results would require a new seal with a new SHA-256.
    """
    completion_non_inferiority_pp: float = -5.0
    cost_savings_ci_lower: float = 0.0
    false_positive_upper_pct: float = 5.0


@dataclass
class SealedManifest:
    """Immutable snapshot of a task suite manifest."""

    sealed_at: str  # ISO 8601 UTC timestamp
    suite_manifest: str  # Path relative to project root
    suite_sha256: str  # SHA-256 of canonical task content
    pre_registered_gates: PreRegisteredGates
    immutable_fields: list[str]
    approval_reviewer: str = ""
    approval_reviewed_at: str = ""
    approval_notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "sealed_at": self.sealed_at,
            "suite_manifest": self.suite_manifest,
            "suite_sha256": self.suite_sha256,
            "pre_registered_gates": {
                "completion_non_inferiority_pp": self.pre_registered_gates.completion_non_inferiority_pp,
                "cost_savings_ci_lower": self.pre_registered_gates.cost_savings_ci_lower,
                "false_positive_upper_pct": self.pre_registered_gates.false_positive_upper_pct,
            },
            "immutable_fields": self.immutable_fields,
            "approval": {
                "reviewer": self.approval_reviewer,
                "reviewed_at": self.approval_reviewed_at,
                "notes": self.approval_notes,
            },
        }


def compute_suite_digest(
    tasks: list[dict[str, Any]],
    immutable_fields: frozenset[str],
) -> str:
    """Canonical SHA-256 of task content that must not change post-seal.

    Only the immutable fields participate in the hash, so runtime overrides
    (python version, package pins) can vary across platforms without breaking
    the seal.

    Args:
        tasks: Task list from the manifest JSON
        immutable_fields: Which fields count as task content vs runtime config

    Returns:
        Hex SHA-256 digest of canonical JSON representation
    """
    # Extract only the immutable subset from each task
    filtered = []
    for task in tasks:
        entry = {k: v for k, v in task.items() if k in immutable_fields}
        filtered.append(entry)

    # Canonical JSON: sorted keys, no whitespace, consistent encoding
    canonical = json.dumps(filtered, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _manifest_tasks(manifest_path: Path) -> list[dict[str, Any]]:
    """Read a direct task manifest while retaining legacy list compatibility."""
    data = json.loads(manifest_path.read_text())
    if isinstance(data, list):
        return cast(list[dict[str, Any]], data)
    if isinstance(data, dict) and isinstance(data.get("tasks"), list):
        return cast(list[dict[str, Any]], data["tasks"])
    raise ValueError(
        f"{manifest_path}: seal_suite requires a direct tasks manifest; "
        "composed suites must seal their resolved task bundle"
    )


def seal_suite(
    manifest_path: Path,
    immutable_fields: frozenset[str] = DEFAULT_IMMUTABLE_FIELDS,
    gates: PreRegisteredGates | None = None,
) -> Path:
    """Create a sealed manifest for the given task suite.

    Writes a .sealed.json file alongside the manifest with:
    - SHA-256 digest of task content
    - Pre-registered effectiveness gates
    - Empty approval fields (to be filled by independent reviewer)

    Args:
        manifest_path: Path to the task manifest JSON
        immutable_fields: Which fields cannot change after sealing
        gates: Effectiveness thresholds; defaults to standard gates

    Returns:
        Path to the generated .sealed.json file

    Raises:
        FileNotFoundError: manifest does not exist
        json.JSONDecodeError: manifest is not valid JSON
    """
    if not manifest_path.exists():
        raise FileNotFoundError(f"Manifest not found: {manifest_path}")

    tasks = _manifest_tasks(manifest_path)
    digest = compute_suite_digest(tasks, immutable_fields)

    sealed = SealedManifest(
        sealed_at=datetime.now(UTC).isoformat(),
        suite_manifest=str(manifest_path),
        suite_sha256=digest,
        pre_registered_gates=gates or PreRegisteredGates(),
        immutable_fields=sorted(immutable_fields),
    )

    sealed_path = manifest_path.with_suffix(".sealed.json")
    sealed_path.write_text(
        json.dumps(sealed.to_dict(), indent=2, sort_keys=True) + "\n"
    )
    return sealed_path


def seal_tasks(
    manifest_path: Path,
    tasks: list[dict[str, Any]],
    immutable_fields: frozenset[str] = DEFAULT_IMMUTABLE_FIELDS,
    gates: PreRegisteredGates | None = None,
) -> Path:
    """Seal a task bundle already resolved from a composed manifest."""
    if not manifest_path.exists():
        raise FileNotFoundError(f"Manifest not found: {manifest_path}")
    sealed = SealedManifest(
        sealed_at=datetime.now(UTC).isoformat(),
        suite_manifest=str(manifest_path),
        suite_sha256=compute_suite_digest(tasks, immutable_fields),
        pre_registered_gates=gates or PreRegisteredGates(),
        immutable_fields=sorted(immutable_fields),
    )
    sealed_path = manifest_path.with_suffix(".sealed.json")
    sealed_path.write_text(
        json.dumps(sealed.to_dict(), indent=2, sort_keys=True) + "\n"
    )
    return sealed_path


def load_sealed_manifest(sealed_path: Path) -> SealedManifest:
    """Load and parse a .sealed.json file.

    Raises:
        FileNotFoundError: sealed manifest does not exist
        json.JSONDecodeError: sealed manifest is not valid JSON
        KeyError: required field missing
    """
    data = json.loads(sealed_path.read_text())
    gates_data = data["pre_registered_gates"]
    approval_data = data["approval"]

    return SealedManifest(
        sealed_at=data["sealed_at"],
        suite_manifest=data["suite_manifest"],
        suite_sha256=data["suite_sha256"],
        pre_registered_gates=PreRegisteredGates(
            completion_non_inferiority_pp=gates_data["completion_non_inferiority_pp"],
            cost_savings_ci_lower=gates_data["cost_savings_ci_lower"],
            false_positive_upper_pct=gates_data["false_positive_upper_pct"],
        ),
        immutable_fields=data["immutable_fields"],
        approval_reviewer=approval_data["reviewer"],
        approval_reviewed_at=approval_data["reviewed_at"],
        approval_notes=approval_data["notes"],
    )


@dataclass(frozen=True)
class VerificationOutcome:
    """Result of checking a sealed manifest against live task content."""

    sealed: SealedManifest
    current_digest: str
    digest_match: bool
    has_approval: bool
    warnings: list[str]

    def is_safe_to_execute(self) -> bool:
        """True when the seal is intact and approved (or approval waived)."""
        return self.digest_match and (self.has_approval or self.approval_waived())

    def approval_waived(self) -> bool:
        """True when approval is not required (internal testing)."""
        # For now, treat empty reviewer as "approval not required yet"
        # rather than "blocked". Production runs should enforce approval.
        return not self.sealed.approval_reviewer

    def format_warnings(self) -> str:
        if not self.warnings:
            return ""
        lines = ["[SEALED PROTOCOL WARNINGS]"] + self.warnings
        return "\n".join(lines)


def verify_sealed_manifest(
    manifest_path: Path,
    sealed: SealedManifest,
) -> VerificationOutcome:
    """Check whether current task content matches the sealed digest.

    Args:
        manifest_path: Path to the live manifest JSON
        sealed: Previously created seal to verify against

    Returns:
        Verification outcome with match status and warnings
    """
    tasks = _manifest_tasks(manifest_path)
    return verify_sealed_tasks(tasks, sealed)


def verify_sealed_tasks(
    tasks: list[dict[str, Any]],
    sealed: SealedManifest,
) -> VerificationOutcome:
    """Verify a resolved direct or composed task bundle against its seal."""
    immutable_fields = frozenset(sealed.immutable_fields)
    current_digest = compute_suite_digest(tasks, immutable_fields)

    digest_match = current_digest == sealed.suite_sha256
    has_approval = bool(sealed.approval_reviewer and sealed.approval_reviewed_at)

    warnings = []
    if not digest_match:
        warnings.append(
            f"Digest mismatch: sealed={sealed.suite_sha256[:16]}… "
            f"current={current_digest[:16]}…"
        )
        warnings.append(
            "Task content has changed since sealing. Refusing --execute to prevent "
            "post-hoc task modification."
        )

    if not has_approval:
        warnings.append(
            "Sealed manifest has no approval signature. This is allowed for internal "
            "testing but publishable results require independent review."
        )

    return VerificationOutcome(
        sealed=sealed,
        current_digest=current_digest,
        digest_match=digest_match,
        has_approval=has_approval,
        warnings=warnings,
    )
