"""Immutable benchmark plans and structural receipt audits.

The audit is deliberately model-agnostic: it checks that the requested source,
inputs, schedule, and usage receipts are complete.  It never changes an agent
outcome or decides whether a task was solved.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any


def canonical_digest(value: object) -> str:
    """Return a stable SHA-256 digest for a JSON-compatible value."""
    payload = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _git(repo: Path, *args: str) -> bytes:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
    ).stdout


def capture_git_fingerprint(repo: Path) -> dict[str, object]:
    """Fingerprint the exact raw Git outputs used to freeze source state."""
    status = _git(repo, "status", "--porcelain=v1")
    binary_diff = _git(repo, "diff", "--binary", "HEAD")
    untracked = _git(repo, "ls-files", "--others", "--exclude-standard", "-z")
    untracked_digest = hashlib.sha256()
    for raw_path in filter(None, untracked.split(b"\0")):
        path = repo / os.fsdecode(raw_path)
        untracked_digest.update(raw_path)
        untracked_digest.update(b"\0")
        if path.is_symlink():
            untracked_digest.update(os.fsencode(os.readlink(path)))
        elif path.is_dir():
            for child in sorted(path.rglob("*"), key=lambda item: os.fsencode(item)):
                relative = child.relative_to(repo)
                untracked_digest.update(os.fsencode(relative))
                untracked_digest.update(b"\0")
                if child.is_symlink():
                    untracked_digest.update(os.fsencode(os.readlink(child)))
                elif child.is_file():
                    untracked_digest.update(child.read_bytes())
                untracked_digest.update(b"\0")
        else:
            untracked_digest.update(path.read_bytes())
        untracked_digest.update(b"\0")
    return {
        "head": _git(repo, "rev-parse", "HEAD").decode().strip(),
        "status_sha256": hashlib.sha256(status).hexdigest(),
        "binary_diff_sha256": hashlib.sha256(binary_diff).hexdigest(),
        "untracked_sha256": untracked_digest.hexdigest(),
        "dirty": bool(status),
    }


def file_receipt(path: Path) -> dict[str, object]:
    """Describe one immutable benchmark input, including symlink identity."""
    absolute = path.absolute()
    payload = absolute.read_bytes()
    receipt: dict[str, object] = {
        "path": str(absolute),
        "resolved_path": str(absolute.resolve()),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "size_bytes": len(payload),
    }
    if absolute.is_symlink():
        receipt["symlink_target"] = os.readlink(absolute)
    return receipt


def _schedule_entry(entry: dict[str, object]) -> dict[str, object]:
    frozen = dict(entry)
    frozen["key"] = _run_key(frozen)
    return frozen


def _run_key(entry: dict[str, object]) -> str:
    return ":".join(
        str(entry[field]) for field in ("task_id", "mode", "order", "cycle")
    )


def build_plan(
    *,
    batch_id: str,
    execute: bool,
    config: dict[str, object],
    schedule: list[dict[str, object]],
    repo: Path,
    task_files: list[Path],
    derivability_path: Path,
    argv: list[str],
) -> dict[str, object]:
    """Freeze all inputs that define a benchmark batch before network work."""
    return {
        "schema_version": 1,
        "batch_id": batch_id,
        "execute": execute,
        "config": dict(config),
        "source_pre": capture_git_fingerprint(repo),
        "schedule": [_schedule_entry(item) for item in schedule],
        "inputs": [file_receipt(path) for path in task_files],
        "derivability": file_receipt(derivability_path),
        "argv": list(argv),
        "runtime": {
            "python": sys.version,
            "platform": platform.platform(),
        },
    }


def audit_receipts(
    plan: dict[str, Any],
    runs_payload: dict[str, Any],
    *,
    source_post: object,
    current_inputs: list[dict[str, object]] | None = None,
    current_derivability: dict[str, object] | None = None,
) -> dict[str, object]:
    """Check schedule completeness, input identity, source drift, and usage."""
    issues: list[dict[str, object]] = []

    expected_digest = canonical_digest(plan)
    if runs_payload.get("plan_sha256") != expected_digest:
        issues.append({"kind": "plan_digest_mismatch"})

    expected_keys = [_run_key(item) for item in plan.get("schedule", [])]
    runs = list(runs_payload.get("runs", []))
    actual_keys = [_run_key(item) for item in runs]
    expected_counts = Counter(expected_keys)
    actual_counts = Counter(actual_keys)

    for key, count in sorted(actual_counts.items()):
        if count > 1:
            issues.append(
                {"kind": "duplicate_run_key", "key": key, "count": count}
            )
    for key in sorted(expected_counts.keys() - actual_counts.keys()):
        issues.append({"kind": "missing_run", "key": key})
    for key in sorted(actual_counts.keys() - expected_counts.keys()):
        issues.append({"kind": "unexpected_run", "key": key})

    if source_post != plan.get("source_pre"):
        issues.append({"kind": "source_drift"})

    if current_inputs is not None and current_inputs != plan.get("inputs"):
        issues.append({"kind": "input_drift"})
    if (
        current_derivability is not None
        and current_derivability != plan.get("derivability")
    ):
        issues.append({"kind": "derivability_drift"})

    if plan.get("execute"):
        for key, run in zip(actual_keys, runs, strict=True):
            if run.get("incident_type") is not None:
                continue
            if int(run.get("model_calls") or 0) <= 0:
                issues.append({"kind": "clean_run_without_model_calls", "key": key})
            if int(run.get("tokens_total") or 0) <= 0:
                issues.append({"kind": "clean_run_without_tokens", "key": key})

    unique_completed = sum(
        min(actual_counts[key], expected_counts[key]) for key in expected_counts
    )
    return {
        "schema_version": 1,
        "status": "complete" if not issues else "incomplete",
        "plan_sha256": expected_digest,
        "scheduled_runs": len(expected_keys),
        "completed_runs": unique_completed,
        "issues": issues,
    }


def write_json_atomic(path: Path, value: object) -> None:
    """Replace a JSON receipt atomically so interruptions cannot truncate it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _audit_directory(result_dir: Path) -> dict[str, object]:
    plan = json.loads((result_dir / "plan.json").read_text())
    runs = json.loads((result_dir / "runs.json").read_text())
    repo = Path(__file__).resolve().parents[1]
    inputs = [file_receipt(Path(item["path"])) for item in plan.get("inputs", [])]
    derivability = file_receipt(Path(plan["derivability"]["path"]))
    return audit_receipts(
        plan,
        runs,
        source_post=capture_git_fingerprint(repo),
        current_inputs=inputs,
        current_derivability=derivability,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit QQCode benchmark receipts")
    parser.add_argument("result_dir", type=Path)
    args = parser.parse_args(argv)
    audit = _audit_directory(args.result_dir)
    write_json_atomic(args.result_dir / "audit.json", audit)
    print(json.dumps(audit, indent=2, ensure_ascii=False))
    return 0 if audit["status"] == "complete" else 1


if __name__ == "__main__":
    raise SystemExit(main())
