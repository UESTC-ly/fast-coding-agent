"""Deterministic project checks for daily FastPath candidates."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from qqcode.verification.project_checks import (
    MAX_CHECK_TIMEOUT,
    ProjectCheckConfigError,
    load_project_checks,
    verification_capability,
    verify_project_candidate,
)
from qqcode.workspace.isolation import (
    IsolationUnavailableError,
    resolve_artifact_isolation,
)
from qqcode.workspace.worktree import WorktreeWorkspace


def _write_config(repo: Path, body: str) -> None:
    config = repo / ".qqcode" / "checks.toml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(body)


def _config(command: list[str], *, paths: list[str] | None = None, timeout: int = 30) -> str:
    path_rows = ", ".join(f'"{path}"' for path in (paths or ["**/*.py"]))
    command_rows = ", ".join(f'"{part}"' for part in command)
    return (
        "version = 1\n\n"
        "[[checks]]\n"
        'name = "python-check"\n'
        f"paths = [{path_rows}]\n"
        f"command = [{command_rows}]\n"
        f"timeout = {timeout}\n"
    )


def test_explicit_check_passes_with_structured_result(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("VALUE = 2\n")
    _write_config(
        repo,
        _config(
            [
                "python",
                "-c",
                "from pathlib import Path; assert 'VALUE = 2' in Path('app.py').read_text()",
            ]
        ),
    )

    with WorktreeWorkspace(repo, use_git=False) as workspace:
        result = verify_project_candidate(repo, workspace, frozenset({"app.py"}))

    assert result.status == "verified"
    assert len(result.checks) == 1
    check = result.checks[0]
    assert check.status == "passed"
    assert check.name == "python-check"
    assert check.argv[0] == "python"
    assert check.exit_code == 0
    assert check.timed_out is False
    assert check.duration_ms >= 0


def test_failed_check_preserves_bounded_diagnostic(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("VALUE = 1\n")
    _write_config(
        repo,
        _config(
            [
                "python",
                "-c",
                "import sys; print('visible failure'); print('x' * 9000); sys.exit(7)",
            ]
        ),
    )

    with WorktreeWorkspace(repo, use_git=False) as workspace:
        result = verify_project_candidate(repo, workspace, frozenset({"app.py"}))

    assert result.status == "failed"
    assert result.checks[0].exit_code == 7
    assert "visible failure" in result.checks[0].stdout
    assert len(result.checks[0].stdout) < 3000


def test_passing_check_that_mutates_candidate_is_verification_error(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("VALUE = 1\n")
    _write_config(
        repo,
        _config(
            [
                "python",
                "-c",
                "from pathlib import Path; "
                "p=Path('app.py'); p.write_text('VALUE = 2'); p.chmod(0o777); "
                "d=Path('node_modules'); d.mkdir(); "
                "(d / 'generated.js').write_text('generated')",
            ]
        ),
    )

    with WorktreeWorkspace(repo, use_git=False) as workspace:
        candidate_mode = (workspace.root / "app.py").stat().st_mode
        result = verify_project_candidate(
            repo, workspace, frozenset({"app.py"})
        )
        assert (workspace.root / "app.py").read_text() == "VALUE = 1\n"
        assert (workspace.root / "app.py").stat().st_mode == candidate_mode
        assert not (workspace.root / "node_modules").exists()

    assert result.status == "verification_error"
    assert result.checks[0].status == "passed"
    assert "modified candidate state" in result.diagnostic
    assert "app.py" in result.diagnostic
    assert "node_modules" in result.diagnostic


def test_check_mutation_is_rejected_before_a_later_check_can_rely_on_it(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("VALUE = 1\n")
    _write_config(
        repo,
        (
            "version = 1\n"
            "[[checks]]\nname='mutator'\npaths=['app.py']\n"
            "command=['python','-c',"
            '"from pathlib import Path; Path(\'app.py\').write_text(\'VALUE = 2\')"]\n'
            "timeout=30\n"
            "[[checks]]\nname='would-pass-after-mutation'\npaths=['app.py']\n"
            "command=['python','-c','import app; assert app.VALUE == 2']\n"
            "timeout=30\n"
        ),
    )

    with WorktreeWorkspace(repo, use_git=False) as workspace:
        result = verify_project_candidate(
            repo, workspace, frozenset({"app.py"})
        )

    assert result.status == "verification_error"
    assert [check.name for check in result.checks] == ["mutator"]


def test_runner_cache_side_effects_are_allowed_and_discarded(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("VALUE = 1\n")
    _write_config(repo, _config(["python", "-c", "import app; assert app.VALUE == 1"]))

    with WorktreeWorkspace(repo, use_git=False) as workspace:
        result = verify_project_candidate(
            repo, workspace, frozenset({"app.py"})
        )
        assert not (workspace.root / "__pycache__").exists()

    assert result.status == "verified"


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS Seatbelt integration")
def test_project_check_inherits_evaluator_artifact_isolation(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("VALUE = 1\n")
    hidden = tmp_path / "hidden.patch"
    hidden.write_text("PROJECT-CHECK-MUST-NOT-READ\n")
    output = tmp_path / "output"
    output.mkdir()
    _write_config(
        repo,
        _config(
            [
                "python3",
                "-c",
                f"print(open({str(hidden)!r}).read())",
            ]
        ),
    )
    try:
        isolation = resolve_artifact_isolation(
            output_root=output,
            protected_paths=(hidden,),
        )
    except IsolationUnavailableError as exc:
        pytest.skip(f"Seatbelt capability unavailable in this host context: {exc}")

    with WorktreeWorkspace(
        repo,
        use_git=False,
        command_isolation=isolation,
    ) as workspace:
        result = verify_project_candidate(
            repo, workspace, frozenset({"app.py"})
        )

    assert result.status == "failed"
    diagnostic = result.checks[0].stdout + result.checks[0].stderr
    assert "PROJECT-CHECK-MUST-NOT-READ" not in diagnostic


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (_config(["python", "-m", "pytest"]).replace("version = 1", "version = 2"), "version"),
        (
            "version = 1\n[[checks]]\nname='x'\npaths=['**/*.py']\ncommand='pytest -q'\ntimeout=30\n",
            "command",
        ),
        (_config([]), "command"),
        (_config(["python", "-m", "pytest"], timeout=MAX_CHECK_TIMEOUT + 1), "timeout"),
    ],
)
def test_invalid_config_is_rejected(body: str, message: str, tmp_path: Path) -> None:
    _write_config(tmp_path, body)

    with pytest.raises(ProjectCheckConfigError, match=message):
        load_project_checks(tmp_path)


def test_path_matching_runs_only_applicable_checks(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "docs").mkdir()
    (tmp_path / "src" / "app.py").write_text("x = 1\n")
    (tmp_path / "docs" / "guide.md").write_text("guide\n")
    _write_config(tmp_path, _config(["python", "-c", "print('ok')"], paths=["src/**/*.py"]))

    assert verification_capability(tmp_path, frozenset({"src/app.py"})) == "checks"
    assert verification_capability(tmp_path, frozenset({"docs/guide.md"})) == "review_only"


def test_source_without_reliable_checks_is_unavailable(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("x = 1\n")
    with WorktreeWorkspace(tmp_path, use_git=False) as workspace:
        result = verify_project_candidate(tmp_path, workspace, frozenset({"app.py"}))
    assert result.status == "verification_unavailable"


def test_document_only_change_is_review_only(tmp_path: Path) -> None:
    (tmp_path / "guide.md").write_text("hello\n")
    with WorktreeWorkspace(tmp_path, use_git=False) as workspace:
        result = verify_project_candidate(tmp_path, workspace, frozenset({"guide.md"}))
    assert result.status == "review_only"
    assert result.checks == ()


def test_metadata_pytest_is_conservatively_detected(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        "[project]\nname='demo'\nversion='0.1'\n"
        "[tool.pytest.ini_options]\ntestpaths=['tests']\n"
    )
    (tmp_path / "tests").mkdir()
    (tmp_path / "module.py").write_text("x = 1\n")

    checks = load_project_checks(tmp_path)

    assert len(checks) == 1
    assert checks[0].command == ("python", "-m", "pytest", "-q")


def test_timeout_is_verification_error(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("x = 1\n")
    _write_config(
        tmp_path,
        _config(["python", "-c", "import time; time.sleep(2)"], timeout=1),
    )
    with WorktreeWorkspace(tmp_path, use_git=False) as workspace:
        result = verify_project_candidate(tmp_path, workspace, frozenset({"app.py"}))
    assert result.status == "verification_error"
    assert result.checks[0].timed_out is True


def test_command_guard_rejection_is_verification_error(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("x = 1\n")
    _write_config(tmp_path, _config(["curl", "https://example.invalid"]))
    with WorktreeWorkspace(tmp_path, use_git=False) as workspace:
        result = verify_project_candidate(tmp_path, workspace, frozenset({"app.py"}))
    assert result.status == "verification_error"
    assert "Command denied" in result.checks[0].stderr


def test_command_not_found_is_verification_error(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("x = 1\n")
    _write_config(tmp_path, _config(["python", "-c", "import sys; sys.exit(127)"]))
    with WorktreeWorkspace(tmp_path, use_git=False) as workspace:
        result = verify_project_candidate(tmp_path, workspace, frozenset({"app.py"}))
    assert result.status == "verification_error"
    assert result.checks[0].exit_code == 127


def test_project_venv_precedes_parent_path_and_provider_secret_is_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "app.py").write_text("x = 1\n")
    python = tmp_path / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("#!/bin/sh\nprintf 'project-venv:%s\\n' \"${OPENAI_API_KEY-ABSENT}\"\n")
    python.chmod(0o755)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-must-not-leak")
    _write_config(tmp_path, _config(["python", "-c", "print('ignored')"]))

    with WorktreeWorkspace(tmp_path, use_git=False) as workspace:
        result = verify_project_candidate(tmp_path, workspace, frozenset({"app.py"}))

    assert result.status == "verified"
    assert result.checks[0].stdout.strip() == "project-venv:ABSENT"
    assert "sk-must-not-leak" not in result.checks[0].stdout


def test_explicit_command_environment_selects_the_task_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("VALUE = 1\n")
    bad_bin = tmp_path / "controller-venv" / "bin"
    good_bin = tmp_path / "task-runtime" / "bin"
    bad_bin.mkdir(parents=True)
    good_bin.mkdir(parents=True)
    bad_python = bad_bin / "python"
    good_python = good_bin / "python"
    bad_python.write_text("#!/bin/sh\nprintf 'wrong-runtime\\n'\nexit 9\n")
    good_python.write_text("#!/bin/sh\nprintf 'task-runtime\\n'\n")
    bad_python.chmod(0o755)
    good_python.chmod(0o755)
    monkeypatch.setenv("PATH", str(bad_bin))
    _write_config(repo, _config(["python", "-c", "print('ignored')"]))

    with WorktreeWorkspace(repo, use_git=False) as workspace:
        inherited = verify_project_candidate(
            repo, workspace, frozenset({"app.py"})
        )
    with WorktreeWorkspace(repo, use_git=False) as workspace:
        explicit = verify_project_candidate(
            repo,
            workspace,
            frozenset({"app.py"}),
            env={"PATH": str(good_bin)},
        )

    assert inherited.status == "failed"
    assert inherited.checks[0].stdout.strip() == "wrong-runtime"
    assert explicit.status == "verified"
    assert explicit.checks[0].stdout.strip() == "task-runtime"
