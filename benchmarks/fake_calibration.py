"""Run a three-task paired calibration without credentials or network access.

The generated suite is intentionally unsealed and disposable.  It exercises the
real fixture preflight, Automatic/Forced Full execution, candidate evidence,
hidden acceptance, JSONL receipts, and statistical analysis while the explicit
``fake`` provider supplies deterministic model responses.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchmarks.run_paired_experiment import (
    ExperimentConfig,
    PairedRun,
    _print_analysis,
    analyze_results,
    run_experiment,
)
from qqcode.models.fake_adapter import FAKE_TASK_PREFIX


@dataclass(frozen=True)
class CalibrationTask:
    """One behaviorally independent task in the three-path calibration."""

    task_id: str
    difficulty: str
    scenario: str
    source_path: str
    public_test_path: str
    hidden_test_path: str
    baseline_source: str
    correct_return: str
    public_only_return: str
    hidden_only_return: str
    public_test: str
    hidden_test: str
    statement: str
    baseline_behavior: str
    target_behavior: str
    success_criteria: tuple[str, ...]


_TASKS = (
    CalibrationTask(
        task_id="fake-fastpath",
        difficulty="simple",
        scenario="fastpath",
        source_path="terminal_slug.py",
        public_test_path="test_terminal_public.py",
        hidden_test_path="test_terminal_hidden.py",
        baseline_source="def slug(value: str) -> str:\n    return value\n",
        correct_return='return value.replace("/", "_").replace("\\\\", "_")',
        public_only_return='return value.replace("/", "_")',
        hidden_only_return='return value.replace("\\\\", "_")',
        public_test=(
            "import unittest\n\nimport terminal_slug\n\n\n"
            "class PublicSlashCheck(unittest.TestCase):\n"
            "    def test_forward_slash_is_replaced(self):\n"
            '        self.assertEqual(terminal_slug.slug("a/b"), "a_b")\n\n\n'
            'if __name__ == "__main__":\n    unittest.main()\n'
        ),
        hidden_test=(
            "import unittest\n\nimport terminal_slug\n\n\n"
            "class HiddenSlugAcceptance(unittest.TestCase):\n"
            "    def test_backslash_is_replaced(self):\n"
            '        self.assertEqual(terminal_slug.slug(r"a\\b"), "a_b")\n\n'
            "    def test_plain_text_is_preserved(self):\n"
            '        self.assertEqual(terminal_slug.slug("plain"), "plain")\n\n\n'
            'if __name__ == "__main__":\n    unittest.main()\n'
        ),
        statement=(
            "Update slug() so it replaces forward slashes and backslashes "
            "with underscores while preserving all other characters."
        ),
        baseline_behavior="slug() preserves both slash forms",
        target_behavior="slug() replaces both slash forms with underscores",
        success_criteria=(
            "forward slashes are replaced with underscores",
            "backslashes are replaced with underscores",
            "plain text remains unchanged",
        ),
    ),
    CalibrationTask(
        task_id="fake-direct-full",
        difficulty="medium",
        scenario="direct_full",
        source_path="direct_identifier.py",
        public_test_path="test_direct_public.py",
        hidden_test_path="test_direct_hidden.py",
        baseline_source="def identifier(value: str) -> str:\n    return value\n",
        correct_return='return value.strip().replace(":", "_")',
        public_only_return="return value.strip()",
        hidden_only_return='return value.replace(":", "_")',
        public_test=(
            "import unittest\n\nimport direct_identifier\n\n\n"
            "class PublicIdentifierCheck(unittest.TestCase):\n"
            "    def test_outer_space_is_removed(self):\n"
            '        self.assertEqual(direct_identifier.identifier(" padded "), "padded")\n\n\n'
            'if __name__ == "__main__":\n    unittest.main()\n'
        ),
        hidden_test=(
            "import unittest\n\nimport direct_identifier\n\n\n"
            "class HiddenIdentifierAcceptance(unittest.TestCase):\n"
            "    def test_colon_is_replaced(self):\n"
            '        self.assertEqual(direct_identifier.identifier("a:b"), "a_b")\n\n'
            "    def test_plain_text_is_preserved(self):\n"
            '        self.assertEqual(direct_identifier.identifier("plain"), "plain")\n\n\n'
            'if __name__ == "__main__":\n    unittest.main()\n'
        ),
        statement=(
            "Update identifier() so it strips outer whitespace and replaces "
            "colons with underscores while preserving other characters."
        ),
        baseline_behavior="identifier() preserves outer spaces and colons",
        target_behavior="identifier() strips outer spaces and replaces colons",
        success_criteria=(
            "leading and trailing whitespace is removed",
            "colons are replaced with underscores",
            "plain identifiers remain unchanged",
        ),
    ),
    CalibrationTask(
        task_id="fake-check-fail",
        difficulty="medium",
        scenario="check_fail",
        source_path="fallback_label.py",
        public_test_path="test_fallback_public.py",
        hidden_test_path="test_fallback_hidden.py",
        baseline_source="def label(value: str) -> str:\n    return value\n",
        correct_return='return value.lower().replace(" ", "-")',
        public_only_return="return value.lower()",
        hidden_only_return='return value.replace(" ", "-")',
        public_test=(
            "import unittest\n\nimport fallback_label\n\n\n"
            "class PublicLabelCheck(unittest.TestCase):\n"
            "    def test_uppercase_is_lowered(self):\n"
            '        self.assertEqual(fallback_label.label("HELLO"), "hello")\n\n\n'
            'if __name__ == "__main__":\n    unittest.main()\n'
        ),
        hidden_test=(
            "import unittest\n\nimport fallback_label\n\n\n"
            "class HiddenLabelAcceptance(unittest.TestCase):\n"
            "    def test_spaces_are_replaced(self):\n"
            '        self.assertEqual(fallback_label.label("two words"), "two-words")\n\n'
            "    def test_plain_text_is_preserved(self):\n"
            '        self.assertEqual(fallback_label.label("plain"), "plain")\n\n\n'
            'if __name__ == "__main__":\n    unittest.main()\n'
        ),
        statement=(
            "Update label() so it lowercases letters and replaces spaces with "
            "hyphens while preserving other characters."
        ),
        baseline_behavior="label() preserves uppercase letters and spaces",
        target_behavior="label() lowercases letters and replaces spaces with hyphens",
        success_criteria=(
            "uppercase letters are lowercased",
            "spaces are replaced with hyphens",
            "plain lowercase labels remain unchanged",
        ),
    ),
)


def _checks_text() -> str:
    chunks = ["version = 1\n"]
    for task in _TASKS:
        chunks.append(
            f'[[checks]]\nname = "{task.task_id}-public"\n'
            f'paths = ["{task.source_path}"]\n'
            'command = ["python", "-B", "-m", "unittest", "-q", '
            f'"{task.public_test_path}"]\ntimeout = 30\n'
        )
    return "".join(chunks)


def _run_git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    return result.stdout


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _diff_untracked_file(repo: Path, path: Path) -> str:
    relative = path.relative_to(repo)
    result = subprocess.run(
        [
            "git",
            "diff",
            "--no-index",
            "--binary",
            "--",
            "/dev/null",
            str(relative),
        ],
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode != 1:
        raise RuntimeError(f"failed to construct hidden patch: {result.stderr}")
    return result.stdout


def _source_with(task: CalibrationTask, return_expression: str) -> str:
    return task.baseline_source.replace("return value", return_expression)


def _write_fixture_repo(
    root: Path, artifacts: Path
) -> tuple[str, dict[str, tuple[Path, Path]]]:
    root.mkdir(parents=True)
    artifacts.mkdir(parents=True)
    checks = root / ".qqcode" / "checks.toml"
    checks.parent.mkdir()
    for task in _TASKS:
        (root / task.source_path).write_text(task.baseline_source)
        (root / task.public_test_path).write_text(task.public_test)
    checks.write_text(_checks_text())
    _run_git(root, "init", "-q")
    _run_git(root, "config", "user.email", "fake@example.invalid")
    _run_git(root, "config", "user.name", "Fake Calibration")
    _run_git(root, "add", ".")
    _run_git(root, "commit", "-qm", "baseline")
    baseline = _run_git(root, "rev-parse", "HEAD").strip()

    task_artifacts: dict[str, tuple[Path, Path]] = {}
    for task in _TASKS:
        source_path = root / task.source_path
        source_path.write_text(_source_with(task, task.correct_return))
        source_patch = _run_git(
            root, "diff", "--binary", "--", task.source_path
        )
        source_file = artifacts / f"{task.task_id}.reference.patch"
        source_file.write_text(source_patch)
        source_path.write_text(task.baseline_source)

        hidden_path = root / task.hidden_test_path
        hidden_path.write_text(task.hidden_test)
        hidden_patch = _diff_untracked_file(root, hidden_path)
        test_file = artifacts / f"{task.task_id}.hidden.patch"
        test_file.write_text(hidden_patch)
        hidden_path.unlink()
        task_artifacts[task.task_id] = (source_file, test_file)

    if _run_git(root, "status", "--porcelain"):
        raise RuntimeError("baseline-only calibration repository is dirty")
    return baseline, task_artifacts


def _task_statement(task: CalibrationTask) -> str:
    directive = json.dumps(
        {
            "scenario": task.scenario,
            "path": task.source_path,
            "old_string": "return value",
            "new_string": task.correct_return,
            "fastpath_new_string": (
                task.hidden_only_return
                if task.scenario == "check_fail"
                else task.correct_return
            ),
        },
        separators=(",", ":"),
        sort_keys=True,
    )
    return f"{task.statement} {FAKE_TASK_PREFIX}{directive}"


def _write_suite(
    path: Path,
    repository: Path,
    baseline: str,
    task_artifacts: dict[str, tuple[Path, Path]],
) -> None:
    tasks: list[dict[str, Any]] = []
    for task in _TASKS:
        source_patch_file, test_patch_file = task_artifacts[task.task_id]
        statement = _task_statement(task)
        tasks.append(
            {
                "id": task.task_id,
                "category": task.difficulty,
                "difficulty": task.difficulty,
                "calibration": True,
                "repository_url": str(repository),
                "base_commit": baseline,
                "source_statement": statement,
                "allowed_paths": [task.source_path],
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
                    "source_patch_file": str(
                        source_patch_file.relative_to(path.parent)
                    ),
                    "test_patch_file": str(
                        test_patch_file.relative_to(path.parent)
                    ),
                    "agent_statement": statement,
                    "source_patch_sha256": _sha256(source_patch_file.read_text()),
                    "test_patch_sha256": _sha256(test_patch_file.read_text()),
                    "baseline_failure_pattern": "FAILED",
                    "runtime_key": "fake-calibration",
                    "runtime_packages": [],
                },
            }
        )
    path.write_text(
        json.dumps(
            {
                "schema_version": 2,
                "lifecycle": {"status": "active"},
                "tasks": tasks,
            },
            indent=2,
        )
    )


def _run_fixture_case(
    root: Path, task: CalibrationTask, source: str
) -> dict[str, bool]:
    case = root / "case"
    shutil.rmtree(case, ignore_errors=True)
    (case / ".qqcode").mkdir(parents=True)
    (case / task.source_path).write_text(source)
    (case / task.public_test_path).write_text(task.public_test)
    (case / task.hidden_test_path).write_text(task.hidden_test)
    (case / ".qqcode" / "checks.toml").write_text(_checks_text())
    public = subprocess.run(
        [sys.executable, "-B", "-m", "unittest", "-q", task.public_test_path],
        cwd=case,
        capture_output=True,
        text=True,
        timeout=30,
    )
    hidden = subprocess.run(
        [sys.executable, "-B", "-m", "unittest", "-q", task.hidden_test_path],
        cwd=case,
        capture_output=True,
        text=True,
        timeout=30,
    )
    return {"public": public.returncode == 0, "hidden": hidden.returncode == 0}


def _write_fixture_audit(output_dir: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="qqcode_fake_audit_") as tmp:
        root = Path(tmp)
        audit = {
            task.task_id: {
                "baseline": _run_fixture_case(
                    root, task, task.baseline_source
                ),
                "reference": _run_fixture_case(
                    root, task, _source_with(task, task.correct_return)
                ),
                "public_only_mutant": _run_fixture_case(
                    root, task, _source_with(task, task.public_only_return)
                ),
                "hidden_only_mutant": _run_fixture_case(
                    root, task, _source_with(task, task.hidden_only_return)
                ),
            }
            for task in _TASKS
        }
    expected = {
        "baseline": {"public": False, "hidden": False},
        "reference": {"public": True, "hidden": True},
        "public_only_mutant": {"public": True, "hidden": False},
        "hidden_only_mutant": {"public": False, "hidden": True},
    }
    expected_by_task = {task.task_id: expected for task in _TASKS}
    if audit != expected_by_task:
        raise RuntimeError(f"independent fixture audit failed: {audit}")
    (output_dir / "fixture_audit.json").write_text(json.dumps(audit, indent=2))


def _require_fresh_output(output_dir: Path) -> None:
    if output_dir.exists() and any(output_dir.iterdir()):
        raise FileExistsError(
            f"refusing to overwrite non-empty fake calibration directory: {output_dir}"
        )
    output_dir.mkdir(parents=True, exist_ok=True)


def run_fake_calibration(
    output_dir: Path,
) -> tuple[ExperimentConfig, list[PairedRun], dict[str, Any]]:
    """Execute the disposable three-path paired calibration and save receipts."""
    output_dir = output_dir.resolve()
    _require_fresh_output(output_dir)
    repository = output_dir / "fixture-source"
    artifacts = output_dir / "artifacts"
    baseline, task_artifacts = _write_fixture_repo(repository, artifacts)
    _write_fixture_audit(output_dir)
    suite = output_dir / "fake_suite.json"
    _write_suite(suite, repository, baseline, task_artifacts)

    config = ExperimentConfig(
        suite_path=suite,
        output_dir=output_dir,
        provider="fake",
        model="fake-model",
        reasoning_effort="none",
        order_seed=42,
        allow_unsealed=True,
    )
    runs = run_experiment(config)
    analysis = analyze_results(config, runs)
    (output_dir / "analysis.json").write_text(json.dumps(analysis, indent=2))
    return config, runs, analysis


def main() -> int:
    parser = argparse.ArgumentParser(description="Run deterministic offline paired calibration")
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()

    try:
        _, runs, analysis = run_fake_calibration(args.output_dir)
    except Exception as exc:
        print(f"Fake calibration failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    print(f"\nCompleted {len(runs)} offline paired calibration runs")
    _print_analysis(analysis)
    print(f"\nReceipts saved to: {args.output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
