"""Regression tests for immutable benchmark plans and receipt audits."""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

from benchmarks.qqcode_benchmark_audit import (
    audit_receipts,
    build_plan,
    canonical_digest,
    capture_git_fingerprint,
    file_receipt,
)


def _git(repo: Path, *args: str) -> bytes:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True
    ).stdout


def _init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.name", "Benchmark Test")
    _git(repo, "config", "user.email", "benchmark@example.invalid")
    (repo / "tracked.txt").write_text("baseline\n")
    _git(repo, "add", "tracked.txt")
    _git(repo, "commit", "-qm", "baseline")
    return repo


def test_git_fingerprint_hashes_exact_raw_command_output(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    (repo / "tracked.txt").write_text("changed\n")
    _git(repo, "add", "tracked.txt")
    (repo / "untracked.txt").write_text("new\n")

    got = capture_git_fingerprint(repo)
    status = _git(repo, "status", "--porcelain=v1")
    binary_diff = _git(repo, "diff", "--binary", "HEAD")
    untracked = _git(repo, "ls-files", "--others", "--exclude-standard", "-z")
    untracked_digest = hashlib.sha256()
    for raw_path in filter(None, untracked.split(b"\0")):
        untracked_digest.update(raw_path)
        untracked_digest.update(b"\0")
        untracked_digest.update((repo / raw_path.decode()).read_bytes())
        untracked_digest.update(b"\0")

    assert got == {
        "head": _git(repo, "rev-parse", "HEAD").decode().strip(),
        "status_sha256": hashlib.sha256(status).hexdigest(),
        "binary_diff_sha256": hashlib.sha256(binary_diff).hexdigest(),
        "untracked_sha256": untracked_digest.hexdigest(),
        "dirty": True,
    }


def test_git_fingerprint_hashes_untracked_directories(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    generated = repo / "generated"
    generated.mkdir()
    _git(generated, "init", "-q")
    _git(generated, "config", "user.name", "Generated Suite")
    _git(generated, "config", "user.email", "suite@example.invalid")
    payload = generated / "artifact.txt"
    payload.write_text("version = 1\n")
    _git(generated, "add", "artifact.txt")
    _git(generated, "commit", "-qm", "baseline")

    first = capture_git_fingerprint(repo)
    payload.write_text("version = 2\n")
    second = capture_git_fingerprint(repo)

    assert first["dirty"] is True
    assert first["untracked_sha256"] != second["untracked_sha256"]


def test_plan_freezes_schedule_configuration_and_input_hashes(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    tasks_file = tmp_path / "tasks.json"
    tasks_file.write_text('{"tasks": [{"id": "alpha"}]}')
    derivability = tmp_path / "derivability.json"
    derivability.write_text('{"verdicts": {"alpha": {"verdict": "derivable"}}}')

    plan = build_plan(
        batch_id="batch-1",
        execute=True,
        config={"provider": "openai", "model": "model-x", "cycles": 1},
        schedule=[
            {
                "task_id": "alpha",
                "mode": "automatic",
                "order": "AB",
                "cycle": 1,
            }
        ],
        repo=repo,
        task_files=[tasks_file],
        derivability_path=derivability,
        argv=["benchmarks/qqcode_benchmark.py", "--execute"],
    )

    assert plan["batch_id"] == "batch-1"
    assert plan["source_pre"] == capture_git_fingerprint(repo)
    assert plan["schedule"][0]["key"] == "alpha:automatic:AB:1"
    assert plan["inputs"][0]["sha256"] == hashlib.sha256(tasks_file.read_bytes()).hexdigest()
    assert plan["derivability"]["sha256"] == hashlib.sha256(
        derivability.read_bytes()
    ).hexdigest()
    assert plan["argv"] == ["benchmarks/qqcode_benchmark.py", "--execute"]


def test_local_test_patch_receipt_drift_invalidates_batch(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    tasks_file = tmp_path / "tasks.json"
    tasks_file.write_text('{"tasks": [{"id": "alpha"}]}')
    local_patch = tmp_path / "semantic.patch"
    local_patch.write_text("semantic v1\n")
    derivability = tmp_path / "derivability.json"
    derivability.write_text('{"verdicts": {"alpha": {"verdict": "derivable"}}}')
    plan = build_plan(
        batch_id="batch-1",
        execute=False,
        config={"provider": "", "model": ""},
        schedule=[
            {
                "task_id": "alpha",
                "mode": "automatic",
                "order": "preflight",
                "cycle": 1,
            }
        ],
        repo=repo,
        task_files=[tasks_file, local_patch],
        derivability_path=derivability,
        argv=["benchmarks/qqcode_benchmark.py", "--verify-fixtures"],
    )
    local_patch.write_text("semantic v2\n")
    payload = {
        "plan_sha256": canonical_digest(plan),
        "runs": [
            {
                "task_id": "alpha",
                "mode": "automatic",
                "order": "preflight",
                "cycle": 1,
                "incident_type": None,
                "model_calls": 0,
                "tokens_total": 0,
            }
        ],
    }

    audit = audit_receipts(
        plan,
        payload,
        source_post=plan["source_pre"],
        current_inputs=[file_receipt(tasks_file), file_receipt(local_patch)],
        current_derivability=file_receipt(derivability),
    )

    assert {issue["kind"] for issue in audit["issues"]} == {"input_drift"}


def _plan() -> dict[str, object]:
    fingerprint = {
        "head": "abc123",
        "status_sha256": "status",
        "binary_diff_sha256": "diff",
        "dirty": False,
    }
    return {
        "schema_version": 1,
        "batch_id": "batch-1",
        "execute": True,
        "config": {"provider": "openai", "model": "model-x"},
        "source_pre": fingerprint,
        "schedule": [
            {
                "key": "alpha:automatic:AB:1",
                "task_id": "alpha",
                "mode": "automatic",
                "order": "AB",
                "cycle": 1,
            },
            {
                "key": "alpha:full:AB:1",
                "task_id": "alpha",
                "mode": "full",
                "order": "AB",
                "cycle": 1,
            },
        ],
    }


def _run(mode: str) -> dict[str, object]:
    return {
        "task_id": "alpha",
        "mode": mode,
        "order": "AB",
        "cycle": 1,
        "incident_type": None,
        "model_calls": 1,
        "tokens_total": 10,
    }


def test_complete_receipts_pass_structural_audit() -> None:
    plan = _plan()
    payload = {
        "plan_sha256": canonical_digest(plan),
        "runs": [_run("automatic"), _run("full")],
    }

    audit = audit_receipts(plan, payload, source_post=plan["source_pre"])

    assert audit["status"] == "complete"
    assert audit["issues"] == []
    assert audit["scheduled_runs"] == audit["completed_runs"] == 2


def test_audit_reports_missing_duplicate_unexpected_and_source_drift() -> None:
    plan = _plan()
    duplicate = _run("automatic")
    unexpected = _run("full")
    unexpected["order"] = "BA"
    payload = {
        "plan_sha256": "wrong",
        "runs": [duplicate, duplicate.copy(), unexpected],
    }
    drifted = dict(plan["source_pre"])
    drifted["head"] = "different"

    audit = audit_receipts(plan, payload, source_post=drifted)

    assert audit["status"] == "incomplete"
    kinds = {issue["kind"] for issue in audit["issues"]}
    assert {
        "plan_digest_mismatch",
        "duplicate_run_key",
        "missing_run",
        "unexpected_run",
        "source_drift",
    } <= kinds


def test_clean_agent_run_without_usage_is_structurally_incomplete() -> None:
    plan = _plan()
    runs = [_run("automatic"), _run("full")]
    runs[0]["model_calls"] = 0
    runs[0]["tokens_total"] = 0
    payload = {"plan_sha256": canonical_digest(plan), "runs": runs}

    audit = audit_receipts(plan, payload, source_post=plan["source_pre"])

    kinds = {issue["kind"] for issue in audit["issues"]}
    assert "clean_run_without_model_calls" in kinds
    assert "clean_run_without_tokens" in kinds
