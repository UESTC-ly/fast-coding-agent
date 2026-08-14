"""Worktree-based workspace: git worktree or plain file copy.

Provides isolation via a shadow directory. All writes land in the shadow;
finalize() atomically swaps it into the real workspace only after the
three-condition gate passes.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Literal

from qqcode.safety.guards import CommandGuard, PathGuard, WriteQuota
from qqcode.workspace.isolation import ArtifactCommandIsolation
from qqcode.workspace.protocol import WorkspaceSnapshot, snapshot_directory

# How the shadow is seeded from the source repository.
#
# "head"     — `git worktree add --detach HEAD`: the shadow reflects the last
#              commit. Uncommitted work in the source is NOT present.
# "worktree" — same, then modified and untracked files are overlaid so the
#              shadow reflects the source's *working tree*. Required for
#              multi-turn conversation, where turn N must build on turn N-1's
#              output, which lives in the working tree and may not be committed.
Seed = Literal["head", "worktree"]
_DEFAULT_COPY_IGNORES = (
    ".git",
    "__pycache__",
    "*.pyc",
    ".pytest_cache",
    ".venv",
    "node_modules",
)

# Environment variables stripped before running any command (secret hygiene).
SECRET_ENV_PREFIXES = (
    "ANTHROPIC_",
    "OPENAI_",
    "AWS_",
    "GITHUB_",
    "GH_",
    "GOOGLE_",
    "AZURE_",
)
SECRET_ENV_SUBSTRINGS = ("TOKEN", "SECRET", "PASSWORD", "API_KEY", "CREDENTIAL")


def _sanitized_env(overrides: dict[str, str] | None = None) -> dict[str, str]:
    """Build a command environment with secrets removed."""
    clean = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(SECRET_ENV_PREFIXES)
        and not any(s in k.upper() for s in SECRET_ENV_SUBSTRINGS)
    }
    # Force offline for tooling that respects these.
    clean["NO_NETWORK"] = "1"
    clean["PIP_NO_INPUT"] = "1"
    if overrides:
        clean.update(
            {
                k: v
                for k, v in overrides.items()
                if not k.startswith(SECRET_ENV_PREFIXES)
                and not any(s in k.upper() for s in SECRET_ENV_SUBSTRINGS)
            }
        )
    # These are controller-enforced invariants, not caller-configurable hints.
    clean["NO_NETWORK"] = "1"
    clean["PIP_NO_INPUT"] = "1"
    return clean


class DirtyWorktreeError(RuntimeError):
    """Finalizing would destroy uncommitted work in the target repository."""


def _has_uncommitted_changes(target: Path) -> bool:
    """Whether `target` is a git repo with uncommitted changes.

    Returns False when the path is not a git repository or git cannot be run:
    the dirty check is a safety net over git's own recovery guarantees, and
    without git there is nothing to compare against. Refusing to finalize in
    that case would break every non-git workspace instead of protecting it.
    """
    try:
        proc = subprocess.run(
            ["git", "-C", str(target), "status", "--porcelain", "--untracked-files=no"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (subprocess.SubprocessError, OSError):
        return False
    if proc.returncode != 0:
        return False  # not a git repository
    return bool(proc.stdout.strip())


def _parse_porcelain_paths(raw: str) -> list[str]:
    """Extract affected repo-relative paths from `git status --porcelain -z`.

    `-z` is used rather than line-based output because it is the only form that
    survives paths containing spaces, quotes, or newlines: entries are
    NUL-separated and paths are never quoted or escaped.

    Rename and copy entries (`R`/`C`) carry *two* NUL-separated paths — new then
    old. Both are returned: the new path must be copied in, and the old one must
    be deleted from the shadow, which the caller does by finding it absent in the
    source.
    """
    fields = [f for f in raw.split("\0") if f]
    paths: list[str] = []
    i = 0
    while i < len(fields):
        entry = fields[i]
        i += 1
        # Format: XY<space><path>. Status codes occupy exactly two columns.
        if len(entry) < 4:
            continue
        codes, path = entry[:2], entry[3:]
        paths.append(path)
        # Rename/copy entries carry a second field: the original path.
        if ("R" in codes or "C" in codes) and i < len(fields):
            paths.append(fields[i])
            i += 1
    return paths


class WorktreeWorkspace:
    """Isolated workspace backed by a shadow directory copy.

    Implements the Workspace protocol. Uses `git worktree` when the source is a
    git repository with at least one commit, otherwise falls back to a plain
    recursive copy. Both paths yield a directory that can be mutated freely and
    discarded without touching the original.
    """

    def __init__(
        self,
        source: Path,
        *,
        use_git: bool = True,
        quota: WriteQuota | None = None,
        seed: Seed = "head",
        copy_ignore_patterns: tuple[str, ...] | None = None,
        command_isolation: ArtifactCommandIsolation | None = None,
        standalone_git: bool = False,
    ):
        """
        Args:
            source: Real repository root to shadow.
            use_git: Attempt `git worktree add` before falling back to copy.
            quota: Write limits; a default quota is created when omitted.
            seed: Whether the shadow reflects the last commit ("head", the
                default) or the source's working tree ("worktree"). Only
                meaningful on the git path — the copy fallback always copies the
                working tree, so it already behaves as "worktree".
            copy_ignore_patterns: Names omitted by the copy fallback. The
                default excludes normal dependency and runner artifacts; a
                disposable verifier can pass only ``(".git",)`` to mirror every
                candidate path that finalization could otherwise copy.
            command_isolation: Verified OS policy applied to every command.
            standalone_git: Replace any linked worktree metadata with a local,
                single-baseline repository that has no external object store.
        """
        self.source = source.resolve()
        self._seed: Seed = seed
        self._shadow_parent = Path(tempfile.mkdtemp(prefix="qqcode_shadow_"))
        self._root = self._shadow_parent / self.source.name
        self._is_worktree = False
        self._standalone_git = False
        self.command_isolation = command_isolation

        if use_git and self._try_git_worktree():
            self._is_worktree = True
            if seed == "worktree":
                self._overlay_working_tree()
        else:
            shutil.copytree(
                self.source,
                self._root,
                symlinks=True,
                ignore=shutil.ignore_patterns(
                    *(copy_ignore_patterns or _DEFAULT_COPY_IGNORES)
                ),
            )

        if standalone_git:
            self._make_git_standalone()

        self.path_guard = PathGuard(self._root)
        self.command_guard = CommandGuard()
        self.quota = quota or WriteQuota()

    @property
    def root(self) -> Path:
        return self._root

    @property
    def is_worktree(self) -> bool:
        """True when backed by `git worktree`, False when a plain copy."""
        return self._is_worktree

    @property
    def standalone_git(self) -> bool:
        """Whether Git metadata is private and contains one public baseline."""
        return self._standalone_git

    def _try_git_worktree(self) -> bool:
        """Create a detached git worktree at the shadow root.

        Returns:
            True on success; False when the source is not a usable git repo.
        """
        try:
            head = subprocess.run(
                ["git", "-C", str(self.source), "rev-parse", "HEAD"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if head.returncode != 0:
                return False

            result = subprocess.run(
                [
                    "git",
                    "-C",
                    str(self.source),
                    "worktree",
                    "add",
                    "--detach",
                    str(self._root),
                    head.stdout.strip(),
                ],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            return result.returncode == 0
        except (subprocess.SubprocessError, OSError):
            return False

    def _overlay_working_tree(self) -> None:
        """Overlay the source's uncommitted state onto a HEAD-seeded shadow.

        `git worktree add` seeds from a commit, so a shadow built that way is
        missing everything not yet committed. Multi-turn conversation needs the
        opposite: turn N must see turn N-1's output, which may sit uncommitted in
        the working tree.

        Deletions are replayed too. Copying only modified and untracked files
        would resurrect a file the previous turn deleted, and the agent would
        then "fix" a file the user believes is gone.

        Raises:
            RuntimeError: `git status` failed, so the working tree state is
                unknown. Seeding from a partially-overlaid tree would silently
                give the agent a wrong view of the repository.
        """
        status = subprocess.run(
            ["git", "-C", str(self.source), "status", "--porcelain", "-z", "--untracked-files=all"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if status.returncode != 0:
            raise RuntimeError(
                f"cannot read working tree state of {self.source}: "
                f"git status failed ({status.returncode}): {status.stderr.strip()}"
            )

        for rel in _parse_porcelain_paths(status.stdout):
            src = self.source / rel
            dst = self._root / rel
            if src.is_symlink() or src.is_file():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst, follow_symlinks=False)
            elif not src.exists():
                # Deleted in the source: replay the deletion in the shadow.
                if dst.is_file() or dst.is_symlink():
                    dst.unlink()
                elif dst.is_dir():
                    shutil.rmtree(dst, ignore_errors=True)

    def _make_git_standalone(self) -> None:
        """Give the shadow a private object database containing one baseline.

        A normal linked worktree has a `.git` file pointing back into the
        benchmark's repository cache.  That pointer crosses the OS sandbox and
        may expose reference objects.  Reinitialising locally removes the
        common-dir, alternates, remotes, refs, and reflogs in one bounded step.
        """
        metadata = self._root / ".git"
        if metadata.is_dir():
            shutil.rmtree(metadata)
        elif metadata.exists() or metadata.is_symlink():
            metadata.unlink()
        env = {
            "GIT_AUTHOR_NAME": "QQCode baseline",
            "GIT_AUTHOR_EMAIL": "qqcode@invalid",
            "GIT_COMMITTER_NAME": "QQCode baseline",
            "GIT_COMMITTER_EMAIL": "qqcode@invalid",
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_SYSTEM": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        commands = (
            ["git", "init", "-q", "--template="],
            ["git", "config", "core.logAllRefUpdates", "false"],
            ["git", "add", "-A", "-f"],
            ["git", "commit", "-qm", "public baseline"],
        )
        for cmd in commands:
            result = subprocess.run(
                cmd,
                cwd=self._root,
                capture_output=True,
                text=True,
                timeout=60,
                env=env,
                check=False,
            )
            if result.returncode != 0:
                raise RuntimeError(
                    f"cannot create standalone candidate git repository: "
                    f"{result.stderr.strip()}"
                )
        logs = metadata / "logs"
        shutil.rmtree(logs, ignore_errors=True)
        prohibited = (
            metadata / "commondir",
            metadata / "objects" / "info" / "alternates",
            metadata / "worktrees",
            metadata / "hooks",
        )
        if any(path.exists() or path.is_symlink() for path in prohibited):
            raise RuntimeError("standalone candidate git repository has external metadata")
        audits = (
            (["git", "rev-parse", "--git-common-dir"], ".git"),
            (["git", "remote"], ""),
            (["git", "rev-list", "--all", "--count"], "1"),
            (["git", "fsck", "--unreachable", "--no-reflogs"], ""),
        )
        for cmd, expected in audits:
            result = subprocess.run(
                cmd,
                cwd=self._root,
                capture_output=True,
                text=True,
                timeout=60,
                env=env,
                check=False,
            )
            if result.returncode != 0 or result.stdout.strip() != expected:
                raise RuntimeError(
                    "standalone candidate git audit failed: "
                    f"{' '.join(cmd)}: {result.stderr.strip()}"
                )
        self._standalone_git = True

    def snapshot(self) -> WorkspaceSnapshot:
        return snapshot_directory(self._root)

    def read_file(self, path: str) -> str:
        abs_path = self.path_guard.validate(path)
        if not abs_path.is_file():
            raise FileNotFoundError(f"Not a file: {path}")
        return str(abs_path.read_text(encoding="utf-8"))

    def write_file(self, path: str, content: str) -> None:
        abs_path = self.path_guard.validate(path)
        self.quota.check(content)
        abs_path.parent.mkdir(parents=True, exist_ok=True)
        abs_path.write_text(content, encoding="utf-8")
        self.quota.record(content)

    def list_files(self, pattern: str = "*") -> list[str]:
        return sorted(
            str(p.relative_to(self._root))
            for p in self._root.rglob(pattern)
            if p.is_file() and ".git" not in p.parts and "__pycache__" not in p.parts
        )

    def run_command(
        self,
        cmd: list[str],
        cwd: str | None = None,
        timeout: float = 30.0,
        env: dict[str, str] | None = None,
        allow_unlisted: bool = False,
    ) -> tuple[int, str, str]:
        self.command_guard.validate(cmd, allow_unlisted=allow_unlisted)
        work_dir = self.path_guard.validate(cwd) if cwd else self._root

        if self.command_isolation is not None:
            isolated_result = self.command_isolation.run(
                cmd,
                cwd=work_dir,
                timeout=timeout,
                env=_sanitized_env(env),
            )
            return (
                int(isolated_result[0]),
                str(isolated_result[1]),
                str(isolated_result[2]),
            )

        try:
            process = subprocess.run(
                cmd,
                cwd=work_dir,
                capture_output=True,
                text=True,
                timeout=timeout,
                env=_sanitized_env(env),
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise TimeoutError(f"Command timed out after {timeout}s: {' '.join(cmd)}") from exc

        return process.returncode, process.stdout, process.stderr

    def finalize(self, target: Path) -> None:
        """Copy shadow content over target, preserving target's .git directory.

        Writes to a sibling staging directory first, then swaps directories so a
        crash mid-copy cannot leave the target half-updated.

        Raises:
            DirtyWorktreeError: The shadow was seeded from HEAD but the target
                has uncommitted changes, so finalizing would destroy them.
        """
        target = target.resolve()
        self._assert_safe_to_finalize(target)
        staging = target.parent / f".qqcode_staging_{target.name}"
        backup = target.parent / f".qqcode_backup_{target.name}"

        for stale in (staging, backup):
            if stale.exists():
                shutil.rmtree(stale)

        shutil.copytree(
            self._root,
            staging,
            ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc", ".pytest_cache"),
        )

        # Carry over version control state from the original target.
        target_git = target / ".git"
        if target_git.exists():
            if target_git.is_dir():
                shutil.copytree(target_git, staging / ".git", symlinks=True)
            else:
                shutil.copy2(target_git, staging / ".git")

        target.rename(backup)
        try:
            staging.rename(target)
        except OSError:
            backup.rename(target)
            raise
        shutil.rmtree(backup)

    def _assert_safe_to_finalize(self, target: Path) -> None:
        """Refuse to overwrite uncommitted work with a stale HEAD-seeded shadow.

        `finalize` replaces the target wholesale. When the shadow came from HEAD
        it never contained the target's uncommitted changes, so writing it back
        deletes them with no way to recover — the changes were never committed,
        so git cannot restore them either.

        A "worktree"-seeded shadow already contains those changes, so it is safe
        and this check does not apply.
        """
        if self._seed == "worktree":
            return
        if not _has_uncommitted_changes(target):
            return
        raise DirtyWorktreeError(
            f"{target} has uncommitted changes, and this workspace was seeded from HEAD "
            f"(so it does not contain them). Finalizing would destroy that work. "
            f"Commit or stash first, or use seed='worktree'."
        )

    def cleanup(self) -> None:
        """Remove the shadow directory and any git worktree registration."""
        if self._is_worktree:
            subprocess.run(
                ["git", "-C", str(self.source), "worktree", "remove", "--force", str(self._root)],
                capture_output=True,
                timeout=30,
                check=False,
            )
        shutil.rmtree(self._shadow_parent, ignore_errors=True)
        if self._is_worktree:
            subprocess.run(
                ["git", "-C", str(self.source), "worktree", "prune"],
                capture_output=True,
                timeout=30,
                check=False,
            )

    def __enter__(self) -> WorktreeWorkspace:
        return self

    def __exit__(self, *exc: object) -> None:
        self.cleanup()
