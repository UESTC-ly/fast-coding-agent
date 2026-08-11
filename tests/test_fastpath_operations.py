"""Fail-closed local edit operations used by FastPath."""

from __future__ import annotations

from pathlib import Path

import pytest

from qqcode.routing.fastpath import PatchOperationError, apply_patch_operations
from qqcode.workspace.worktree import WorktreeWorkspace


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "app.py").write_text("VALUE = 1\nOTHER = 1\n")
    (tmp_path / "duplicate.py").write_text("same\nsame\n")
    return tmp_path


def test_replace_exact_requires_one_match(repo: Path) -> None:
    with WorktreeWorkspace(repo, use_git=False) as workspace:
        changed = apply_patch_operations(
            [
                {
                    "op": "replace_exact",
                    "path": "app.py",
                    "old_string": "VALUE = 1",
                    "new_string": "VALUE = 2",
                }
            ],
            workspace,
        )
        assert changed == frozenset({"app.py"})
        assert workspace.read_file("app.py") == "VALUE = 2\nOTHER = 1\n"


@pytest.mark.parametrize(
    ("path", "old"),
    [("app.py", "MISSING"), ("duplicate.py", "same")],
)
def test_replace_exact_rejects_zero_or_multiple_matches(repo: Path, path: str, old: str) -> None:
    with WorktreeWorkspace(repo, use_git=False) as workspace:
        before = workspace.read_file(path)
        with pytest.raises(PatchOperationError, match="exactly once"):
            apply_patch_operations(
                [
                    {
                        "op": "replace_exact",
                        "path": path,
                        "old_string": old,
                        "new_string": "new",
                    }
                ],
                workspace,
            )
        assert workspace.read_file(path) == before


def test_create_file_requires_missing_target(repo: Path) -> None:
    with WorktreeWorkspace(repo, use_git=False) as workspace:
        apply_patch_operations(
            [{"op": "create_file", "path": "new.py", "content": "NEW = 1\n"}], workspace
        )
        assert workspace.read_file("new.py") == "NEW = 1\n"
        with pytest.raises(PatchOperationError, match="already exists"):
            apply_patch_operations(
                [{"op": "create_file", "path": "app.py", "content": "bad\n"}], workspace
            )


def test_full_replace_rejects_large_existing_file(tmp_path: Path) -> None:
    (tmp_path / "large.py").write_text("x" * 5000)
    with WorktreeWorkspace(tmp_path, use_git=False) as workspace, pytest.raises(
        PatchOperationError, match="size limit"
    ):
        apply_patch_operations(
            [{"op": "full_replace", "path": "large.py", "content": "small\n"}], workspace
        )


@pytest.mark.parametrize(
    "path",
    [
        "../outside.py",
        "/tmp/outside.py",
        ".git/config",
        ".env",
        ".qqcode/checks.toml",
        "credentials.json",
    ],
)
def test_protected_targets_are_rejected(repo: Path, path: str) -> None:
    with WorktreeWorkspace(repo, use_git=False) as workspace, pytest.raises(PatchOperationError):
        apply_patch_operations(
            [{"op": "create_file", "path": path, "content": "bad\n"}], workspace
        )


def test_duplicate_target_operations_are_rejected_without_partial_write(repo: Path) -> None:
    with WorktreeWorkspace(repo, use_git=False) as workspace:
        before = workspace.read_file("app.py")
        with pytest.raises(PatchOperationError, match="conflicting operations"):
            apply_patch_operations(
                [
                    {
                        "op": "replace_exact",
                        "path": "app.py",
                        "old_string": "VALUE = 1",
                        "new_string": "VALUE = 2",
                    },
                    {
                        "op": "replace_exact",
                        "path": "app.py",
                        "old_string": "OTHER = 1",
                        "new_string": "OTHER = 2",
                    },
                ],
                workspace,
            )
        assert workspace.read_file("app.py") == before
