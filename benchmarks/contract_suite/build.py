"""Build and audit the sealed contract suite.

Produces, under one output directory:

    baseline/                 one git repo holding every task's baseline module
    artifacts/<id>.reference.patch   author's fix, as a git diff
    artifacts/<id>.hidden.patch      hidden acceptance suite, as a git diff
    contract_tasks.json       task manifest consumable by run_paired_experiment
    fixture_audit.json        per-task admission evidence

The audit runs before the manifest is written and refuses to emit a task that
does not satisfy the admission contract. Nothing here branches on a task id,
model, or difficulty: a task passes on its own behavioural evidence or is
rejected with a reason.

Usage:
    python -m benchmarks.contract_suite.build --output-dir benchmarks/tasks/contract_v1
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchmarks.contract_suite.spec import ContractTask
from benchmarks.contract_suite.tasks_medium import MEDIUM_TASKS
from benchmarks.contract_suite.tasks_simple import SIMPLE_TASKS

ALL_TASKS: tuple[ContractTask, ...] = SIMPLE_TASKS + MEDIUM_TASKS

_CASE_TIMEOUT = 60


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    return result.stdout


@dataclass(frozen=True)
class CaseResult:
    """Whether one source variant passes the agent-visible and hidden suites."""

    public: bool
    hidden: bool

    def to_dict(self) -> dict[str, bool]:
        return {"public": self.public, "hidden": self.hidden}


def _write_package_dirs(root: Path, module_path: str) -> None:
    """Create parent packages for a dotted module location."""
    parent = (root / module_path).parent
    parent.mkdir(parents=True, exist_ok=True)
    # A package directory needs __init__.py for `from pkg import mod` to work
    # on the pinned interpreter without namespace-package subtleties.
    while parent != root:
        init = parent / "__init__.py"
        if not init.exists():
            init.write_text("")
        parent = parent.parent


def _run_case(task: ContractTask, source: str) -> CaseResult:
    """Run both suites against one source variant in a throwaway directory."""
    with tempfile.TemporaryDirectory(prefix="contract_case_") as tmp:
        root = Path(tmp)
        _write_package_dirs(root, task.module_path)
        (root / task.module_path).write_text(source)
        (root / task.public_test_path).write_text(task.public_test)
        (root / task.hidden_test_path).write_text(task.hidden_test)

        def passes(test_path: str) -> bool:
            result = subprocess.run(
                [sys.executable, "-B", "-m", "unittest", "-q", test_path],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=_CASE_TIMEOUT,
            )
            return result.returncode == 0

        return CaseResult(
            public=passes(task.public_test_path),
            hidden=passes(task.hidden_test_path),
        )


@dataclass(frozen=True)
class TaskAudit:
    """Admission evidence for one task."""

    task_id: str
    baseline: CaseResult
    reference: CaseResult
    alternates: tuple[CaseResult, ...]
    mutants: tuple[CaseResult, ...]

    def failures(self) -> list[str]:
        """Every admission clause this task violates."""
        problems: list[str] = []
        # Clause 3: the unmodified baseline must fail acceptance, otherwise the
        # task asks for nothing and both arms pass for free.
        if self.baseline.hidden:
            problems.append("baseline passes hidden acceptance (clause 3)")
        # The baseline must also fail its agent-visible check, so every task
        # ships a reproducer. This is not cosmetic: the visible check is what
        # FastPath runs to self-verify before committing. A baseline that
        # already passes it gives FastPath no signal to act on, and such a task
        # can never produce an honest terminal-FastPath false positive, which is
        # the denominator of the third pre-registered gate.
        if self.baseline.public:
            problems.append(
                "baseline passes its agent-visible check, so the task ships no "
                "reproducer and cannot exercise FastPath self-verification"
            )
        # Clause 4: reference and every alternate must pass both suites.
        if not (self.reference.public and self.reference.hidden):
            problems.append("reference patch does not pass both suites (clause 4)")
        for index, case in enumerate(self.alternates):
            if not (case.public and case.hidden):
                problems.append(
                    f"alternate[{index}] does not pass both suites (clause 4)"
                )
        # Clause 5: every near-miss mutant must fail acceptance.
        for index, case in enumerate(self.mutants):
            if case.hidden:
                problems.append(
                    f"mutant[{index}] passes hidden acceptance (clause 5)"
                )
        return problems

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "baseline": self.baseline.to_dict(),
            "reference": self.reference.to_dict(),
            "alternates": [case.to_dict() for case in self.alternates],
            "mutants": [case.to_dict() for case in self.mutants],
            "admitted": not self.failures(),
            "failures": self.failures(),
        }


def audit_task(task: ContractTask) -> TaskAudit:
    """Collect admission evidence by running every variant of one task."""
    return TaskAudit(
        task_id=task.task_id,
        baseline=_run_case(task, task.baseline),
        reference=_run_case(task, task.reference),
        alternates=tuple(_run_case(task, src) for src in task.alternates),
        mutants=tuple(_run_case(task, src) for src in task.mutants),
    )


def _build_baseline_repo(root: Path, tasks: tuple[ContractTask, ...]) -> str:
    """Create the shared baseline repository and return its commit sha."""
    root.mkdir(parents=True)
    for task in tasks:
        _write_package_dirs(root, task.module_path)
        (root / task.module_path).write_text(task.baseline)
        (root / task.public_test_path).write_text(task.public_test)

    # FastPath needs a deterministic, repository-owned check before it can
    # terminate. Keep this surface public and task-scoped: hidden acceptance
    # patches are evaluator material and must never be copied into the agent
    # workspace or referenced by the project checks.
    checks_dir = root / ".qqcode"
    checks_dir.mkdir()
    checks = ["version = 1"]
    for task in tasks:
        checks.extend(
            (
                "",
                "[[checks]]",
                f"name = {json.dumps(f'{task.task_id}-public')}",
                f"paths = [{json.dumps(task.module_path)}]",
                (
                    "command = [\"python\", \"-B\", \"-m\", \"unittest\", "
                    f"\"-q\", {json.dumps(task.public_test_path)}]"
                ),
                "timeout = 60",
            )
        )
    (checks_dir / "checks.toml").write_text("\n".join(checks) + "\n")

    _git(root, "init", "-q")
    _git(root, "config", "user.email", "suite@example.invalid")
    _git(root, "config", "user.name", "Contract Suite Builder")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "contract suite baseline")
    return _git(root, "rev-parse", "HEAD").strip()


def _diff_untracked(repo: Path, path: Path) -> str:
    """Produce an applyable patch that creates one untracked file."""
    relative = path.relative_to(repo)
    result = subprocess.run(
        ["git", "diff", "--no-index", "--binary", "--", "/dev/null", str(relative)],
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=60,
    )
    # `git diff --no-index` exits 1 when the files differ, which is the normal
    # outcome here; only anything else is a real failure.
    if result.returncode != 1:
        raise RuntimeError(f"failed to build hidden patch for {relative}: {result.stderr}")
    return result.stdout


def _write_artifacts(
    repo: Path, artifacts: Path, tasks: tuple[ContractTask, ...]
) -> dict[str, tuple[Path, Path]]:
    """Emit reference and hidden patches, leaving the repo back at baseline."""
    artifacts.mkdir(parents=True)
    produced: dict[str, tuple[Path, Path]] = {}

    for task in tasks:
        module = repo / task.module_path
        module.write_text(task.reference)
        reference_patch = _git(repo, "diff", "--binary", "--", task.module_path)
        if not reference_patch.strip():
            raise RuntimeError(f"{task.task_id}: empty reference patch")
        reference_file = artifacts / f"{task.task_id}.reference.patch"
        reference_file.write_text(reference_patch)
        module.write_text(task.baseline)

        hidden_path = repo / task.hidden_test_path
        hidden_path.write_text(task.hidden_test)
        hidden_patch = _diff_untracked(repo, hidden_path)
        hidden_file = artifacts / f"{task.task_id}.hidden.patch"
        hidden_file.write_text(hidden_patch)
        hidden_path.unlink()

        produced[task.task_id] = (reference_file, hidden_file)

    remaining = _git(repo, "status", "--porcelain").strip()
    if remaining:
        raise RuntimeError(f"baseline repository left dirty: {remaining}")
    return produced


def _task_entry(
    task: ContractTask,
    repository: Path,
    baseline_commit: str,
    reference_file: Path,
    hidden_file: Path,
    manifest_dir: Path,
) -> dict[str, Any]:
    """One manifest entry in the shape run_paired_experiment expects."""
    return {
        "id": task.task_id,
        # `category` is what the benchmark record carries; `difficulty` is what
        # the paired runner strata read. Both are written so neither path has to
        # guess.
        "category": task.difficulty,
        "difficulty": task.difficulty,
        "behaviour_family": task.behaviour_family,
        "repository_url": str(repository),
        "base_commit": baseline_commit,
        "source_statement": task.statement,
        "allowed_paths": [task.module_path],
        "acceptance_command": [
            "{python}",
            "-B",
            "-m",
            "unittest",
            "-q",
            task.hidden_test_path,
        ],
        "baseline_behavior": task.baseline_behavior,
        "target_behavior": task.target_behavior,
        "success_criteria": list(task.success_criteria),
        "fixture": {
            "type": "local_artifact",
            "source_patch_file": str(reference_file.relative_to(manifest_dir)),
            "test_patch_file": str(hidden_file.relative_to(manifest_dir)),
            "agent_statement": task.statement,
            "source_patch_sha256": _sha256(reference_file.read_text()),
            "test_patch_sha256": _sha256(hidden_file.read_text()),
            "baseline_failure_pattern": "FAILED",
            "runtime_key": "contract-suite-stdlib",
            "runtime_packages": list(task.runtime_packages),
        },
    }


def build_suite(output_dir: Path, tasks: tuple[ContractTask, ...] = ALL_TASKS) -> Path:
    """Audit every task, then write the baseline repo, patches, and manifest."""
    if output_dir.exists() and any(output_dir.iterdir()):
        raise FileExistsError(
            f"refusing to overwrite non-empty suite directory: {output_dir}. "
            "A rebuilt suite gets a new directory so an existing seal stays valid."
        )
    output_dir.mkdir(parents=True, exist_ok=True)
    # `repository_url` is handed to `git fetch`, which resolves a relative path
    # against the cache repository rather than the project root. Absolutising it
    # here is what makes provisioning work at all; the consequence is that the
    # manifest, and therefore its seal, is machine-local. Moving the checkout
    # requires a rebuild and a fresh seal.
    output_dir = output_dir.resolve()

    ids = [task.task_id for task in tasks]
    duplicates = sorted({task_id for task_id in ids if ids.count(task_id) > 1})
    if duplicates:
        raise ValueError(f"duplicate task ids: {duplicates}")

    print(f"Auditing {len(tasks)} task(s) …", flush=True)
    audits = []
    rejected: list[str] = []
    for task in tasks:
        audit = audit_task(task)
        audits.append(audit)
        problems = audit.failures()
        mark = "✓" if not problems else "✗"
        print(f"  {mark} {task.task_id}", flush=True)
        for problem in problems:
            print(f"      {problem}", flush=True)
            rejected.append(f"{task.task_id}: {problem}")

    (output_dir / "fixture_audit.json").write_text(
        json.dumps([audit.to_dict() for audit in audits], indent=2) + "\n"
    )

    if rejected:
        raise RuntimeError(
            f"{len(rejected)} admission violation(s); no manifest written.\n"
            + "\n".join(f"  {line}" for line in rejected)
        )

    repository = output_dir / "baseline"
    baseline_commit = _build_baseline_repo(repository, tasks)
    produced = _write_artifacts(repository, output_dir / "artifacts", tasks)

    manifest_path = output_dir / "contract_tasks.json"
    entries = [
        _task_entry(
            task,
            repository,
            baseline_commit,
            *produced[task.task_id],
            output_dir,
        )
        for task in tasks
    ]
    manifest_path.write_text(
        json.dumps(
            {
                "schema_version": 2,
                "suite_id": "fastpath-contract-v1",
                "lifecycle": {"status": "active"},
                "difficulty_rubric": {
                    "simple": (
                        "A bounded local behavior change with one primary invariant."
                    ),
                    "medium": (
                        "Several behavior branches or one subsystem-level "
                        "semantic change."
                    ),
                },
                "baseline_commit": baseline_commit,
                "tasks": entries,
            },
            indent=2,
        )
        + "\n"
    )
    return manifest_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build and audit the sealed contract task suite"
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        help="Where to write the suite; not needed with --audit-only",
    )
    parser.add_argument(
        "--audit-only",
        action="store_true",
        help="Run the admission audit without writing a suite",
    )
    args = parser.parse_args(argv)

    if not args.audit_only and args.output_dir is None:
        parser.error("--output-dir is required unless --audit-only is given")

    if args.audit_only:
        failures = 0
        print(f"Auditing {len(ALL_TASKS)} task(s) …")
        for task in ALL_TASKS:
            audit = audit_task(task)
            problems = audit.failures()
            print(f"  {'✓' if not problems else '✗'} {task.task_id}")
            for problem in problems:
                print(f"      {problem}")
            failures += len(problems)
        by_difficulty: dict[str, int] = {}
        for task in ALL_TASKS:
            by_difficulty[task.difficulty] = by_difficulty.get(task.difficulty, 0) + 1
        print(f"\nStrata: {by_difficulty}")
        if failures:
            print(f"{failures} admission violation(s)")
            return 1
        print("All tasks satisfy the admission contract")
        return 0

    try:
        manifest = build_suite(args.output_dir)
    except (FileExistsError, RuntimeError, ValueError) as exc:
        print(f"Build failed: {exc}", file=sys.stderr)
        return 1
    print(f"\nManifest: {manifest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
