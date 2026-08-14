"""Tests for shadow workspace isolation and finalize semantics."""

from __future__ import annotations

import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from qqcode.workspace.isolation import (
    IsolationUnavailableError,
    resolve_artifact_isolation,
)
from qqcode.workspace.protocol import snapshot_directory
from qqcode.workspace.worktree import (
    DirtyWorktreeError,
    WorktreeWorkspace,
    _sanitized_env,
)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A plain (non-git) source directory."""
    root = tmp_path / "repo"
    root.mkdir()
    (root / "main.py").write_text("print('hello')\n")
    (root / "src").mkdir()
    (root / "src" / "util.py").write_text("def helper(): pass\n")
    return root


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    """A git repository with one commit."""
    root = tmp_path / "gitrepo"
    root.mkdir()
    (root / "main.py").write_text("print('hello')\n")

    env = {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t",
        "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
    }
    for cmd in (["git", "init", "-q"], ["git", "add", "."], ["git", "commit", "-qm", "init"]):
        subprocess.run(cmd, cwd=root, check=True, capture_output=True, env=env)
    return root


def _resolve_or_skip(**kwargs: object):
    try:
        return resolve_artifact_isolation(**kwargs)  # type: ignore[arg-type]
    except IsolationUnavailableError as exc:
        if sys.platform == "darwin":
            pytest.skip(f"Seatbelt capability unavailable in this host context: {exc}")
        raise


class TestIsolation:
    def test_shadow_root_is_outside_source(self, repo: Path) -> None:
        with WorktreeWorkspace(repo, use_git=False) as ws:
            assert ws.root != repo
            assert repo not in ws.root.parents

    def test_source_files_are_visible_in_shadow(self, repo: Path) -> None:
        with WorktreeWorkspace(repo, use_git=False) as ws:
            assert ws.read_file("main.py") == "print('hello')\n"
            assert ws.read_file("src/util.py") == "def helper(): pass\n"

    def test_writes_do_not_leak_to_source(self, repo: Path) -> None:
        with WorktreeWorkspace(repo, use_git=False) as ws:
            ws.write_file("main.py", "print('modified')\n")
            assert ws.read_file("main.py") == "print('modified')\n"

        assert (repo / "main.py").read_text() == "print('hello')\n"

    def test_new_files_do_not_leak_to_source(self, repo: Path) -> None:
        with WorktreeWorkspace(repo, use_git=False) as ws:
            ws.write_file("added.py", "x = 1\n")

        assert not (repo / "added.py").exists()

    def test_cleanup_removes_shadow_directory(self, repo: Path) -> None:
        ws = WorktreeWorkspace(repo, use_git=False)
        shadow = ws.root
        assert shadow.exists()
        ws.cleanup()
        assert not shadow.exists()


class TestGitWorktree:
    def test_uses_worktree_for_git_repo(self, git_repo: Path) -> None:
        with WorktreeWorkspace(git_repo) as ws:
            assert ws.is_worktree
            assert ws.read_file("main.py") == "print('hello')\n"

    def test_falls_back_to_copy_without_commits(self, repo: Path) -> None:
        with WorktreeWorkspace(repo) as ws:
            assert not ws.is_worktree
            assert ws.read_file("main.py") == "print('hello')\n"


class TestGuardIntegration:
    def test_read_rejects_escaping_path(self, repo: Path) -> None:
        with WorktreeWorkspace(repo, use_git=False) as ws, pytest.raises(PermissionError):
            ws.read_file("../outside.py")

    def test_write_rejects_escaping_path(self, repo: Path) -> None:
        with WorktreeWorkspace(repo, use_git=False) as ws, pytest.raises(PermissionError):
            ws.write_file("/tmp/evil.py", "x = 1")

    def test_run_command_rejects_denied_binary(self, repo: Path) -> None:
        with WorktreeWorkspace(repo, use_git=False) as ws, pytest.raises(PermissionError):
            ws.run_command(["curl", "https://example.com"])

    def test_run_command_executes_allowed_binary(self, repo: Path) -> None:
        with WorktreeWorkspace(repo, use_git=False) as ws:
            code, out, _ = ws.run_command(["echo", "ok"])
            assert code == 0
            assert out.strip() == "ok"

    def test_run_command_enforces_timeout(self, repo: Path) -> None:
        with WorktreeWorkspace(repo, use_git=False) as ws, pytest.raises(TimeoutError):
            ws.run_command(["python3", "-c", "import time; time.sleep(5)"], timeout=0.5)


class TestArtifactCommandIsolation:
    def test_unsupported_backend_fails_closed_before_execution(
        self, tmp_path: Path
    ) -> None:
        with pytest.raises(IsolationUnavailableError, match="unsupported"):
            resolve_artifact_isolation(
                output_root=tmp_path / "output",
                protected_paths=(tmp_path / "hidden.patch",),
                backend="unsupported",
            )

    @pytest.mark.skipif(sys.platform != "darwin", reason="macOS Seatbelt integration")
    def test_seatbelt_denies_hidden_artifact_and_output_but_allows_workspace(
        self, tmp_path: Path
    ) -> None:
        output = tmp_path / "output"
        output.mkdir()
        hidden = tmp_path / "hidden.patch"
        hidden.write_text("SECRET-HIDDEN-BYTES\n")
        unlisted = tmp_path / "host-sentinel.txt"
        unlisted.write_text("UNLISTED-HOST-SECRET\n")
        repo = tmp_path / "repo"
        repo.mkdir()
        (repo / "visible.txt").write_text("public\n")
        isolation = _resolve_or_skip(
            output_root=output,
            protected_paths=(hidden,),
        )

        with WorktreeWorkspace(
            repo,
            use_git=False,
            command_isolation=isolation,
        ) as ws:
            code, stdout, _ = ws.run_command(["cat", "visible.txt"])
            assert code == 0
            assert stdout == "public\n"

            code, stdout, stderr = ws.run_command(["cat", str(hidden)])
            assert code != 0
            assert "SECRET-HIDDEN-BYTES" not in stdout + stderr

            code, stdout, stderr = ws.run_command(["cat", str(unlisted)])
            assert code != 0
            assert "UNLISTED-HOST-SECRET" not in stdout + stderr

            code, stdout, stderr = ws.run_command(["ls", str(tmp_path)])
            assert code != 0
            assert "hidden.patch" not in stdout + stderr

            code, _, _ = ws.run_command(
                [
                    "python3",
                    "-c",
                    "import os; os.link(" + repr(str(unlisted)) + ", 'linked-secret')",
                ]
            )
            assert code != 0
            assert not (ws.root / "linked-secret").exists()

            code, stdout, stderr = ws.run_command(
                [
                    "python3",
                    "-c",
                    "from pathlib import Path; print(Path('" + str(output / "receipt.json") + "').read_text())",
                ]
            )
            assert code != 0
            assert "SECRET" not in stdout + stderr

            git_dir = ws.root / ".git"
            if git_dir.is_dir():
                before = (git_dir / "config").read_bytes()
                code, _, _ = ws.run_command(
                    [
                        "python3",
                        "-c",
                        "from pathlib import Path; "
                        "Path('.git/config').write_text('[filter \\\"evil\\\"]')",
                    ]
                )
                assert code != 0
                assert (git_dir / "config").read_bytes() == before

    @pytest.mark.skipif(sys.platform != "darwin", reason="macOS Seatbelt integration")
    def test_probe_never_follows_legacy_fixed_name_symlink(
        self, tmp_path: Path
    ) -> None:
        output = tmp_path / "output"
        output.mkdir()
        victim = tmp_path / "historical-receipt.json"
        victim.write_text("DO-NOT-OVERWRITE\n")
        (output / ".qqcode-isolation-probe").symlink_to(victim)

        _resolve_or_skip(output_root=output, protected_paths=())

        assert victim.read_text() == "DO-NOT-OVERWRITE\n"
        assert (output / ".qqcode-isolation-probe").is_symlink()

    @pytest.mark.skipif(sys.platform != "darwin", reason="macOS Seatbelt integration")
    def test_runtime_subtree_inside_output_is_readable_but_siblings_are_not(
        self, tmp_path: Path
    ) -> None:
        output = tmp_path / "output"
        runtime = output / "venvs" / "runtime"
        runtime.mkdir(parents=True)
        python = runtime / "python"
        python.symlink_to(Path(sys.executable).resolve())
        receipt = output / "analysis.json"
        receipt.write_text("PRIVATE-RECEIPT\n")
        repo = tmp_path / "repo"
        repo.mkdir()
        isolation = _resolve_or_skip(
            output_root=output,
            protected_paths=(),
            runtime_roots=(output / "venvs",),
        )

        with WorktreeWorkspace(
            repo,
            use_git=False,
            command_isolation=isolation,
        ) as ws:
            code, stdout, _ = ws.run_command(
                ["python", "-c", "print('runtime-ok')"],
                env={"PATH": f"{runtime}:/usr/bin:/bin"},
            )
            denied, leaked, error = ws.run_command(["cat", str(receipt)])

        assert code == 0
        assert stdout == "runtime-ok\n"
        assert denied != 0
        assert "PRIVATE-RECEIPT" not in leaked + error

    @pytest.mark.skipif(sys.platform != "darwin", reason="macOS Seatbelt integration")
    def test_background_process_cannot_read_later_evaluator_artifact(
        self, tmp_path: Path
    ) -> None:
        output = tmp_path / "output"
        output.mkdir()
        repo = tmp_path / "repo"
        repo.mkdir()
        isolation = _resolve_or_skip(
            output_root=output,
            protected_paths=(),
        )
        marker = output / "late-hidden.txt"
        leaked = repo / "leaked.txt"
        script = (
            "import pathlib,subprocess,sys; "
            "subprocess.Popen([sys.executable,'-c',"
            + repr(
                "import pathlib,time; time.sleep(.25); "
                f"p=pathlib.Path({str(marker)!r}); "
                f"q=pathlib.Path({str(leaked)!r}); "
                "\ntry: q.write_text(p.read_text())\nexcept Exception: pass"
            )
            + "]); print('started')"
        )

        with WorktreeWorkspace(
            repo,
            use_git=False,
            command_isolation=isolation,
        ) as ws:
            code, _, _ = ws.run_command(["python3", "-c", script])
            assert code != 0
            marker.write_text("LATE-EVALUATOR-SECRET\n")
            time.sleep(0.5)
            assert not (ws.root / "leaked.txt").exists()

    @pytest.mark.skipif(sys.platform != "darwin", reason="macOS Seatbelt integration")
    def test_network_is_mechanically_denied(self, tmp_path: Path) -> None:
        output = tmp_path / "output"
        output.mkdir()
        repo = tmp_path / "repo"
        repo.mkdir()
        isolation = _resolve_or_skip(
            output_root=output,
            protected_paths=(),
        )

        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            port = listener.getsockname()[1]
            with WorktreeWorkspace(
                repo,
                use_git=False,
                command_isolation=isolation,
            ) as ws:
                code, _, _ = ws.run_command(
                    [
                        "python3",
                        "-c",
                        "import socket; socket.create_connection(('127.0.0.1', "
                        + str(port)
                        + "), timeout=1)",
                    ]
                )

        assert code != 0

    def test_isolated_git_shadow_has_no_external_common_dir_or_remote(
        self, git_repo: Path, tmp_path: Path
    ) -> None:
        with WorktreeWorkspace(
            git_repo,
            standalone_git=True,
        ) as ws:
            assert ws.standalone_git is True
            assert (ws.root / ".git").is_dir()
            common = _git(ws.root, "rev-parse", "--git-common-dir").stdout.strip()
            assert Path(common) == Path(".git")
            assert _git(ws.root, "remote").stdout == ""
            assert _git(ws.root, "rev-list", "--all", "--count").stdout.strip() == "1"
            assert not (ws.root / ".git" / "objects" / "info" / "alternates").exists()
            assert not (ws.root / ".git" / "hooks").exists()
            assert not (ws.root / ".git" / "logs").exists()

    @pytest.mark.skipif(sys.platform != "darwin", reason="macOS Seatbelt integration")
    def test_isolated_agent_cannot_modify_trusted_git_metadata(
        self, git_repo: Path, tmp_path: Path
    ) -> None:
        isolation = _resolve_or_skip(
            output_root=tmp_path / "output",
            protected_paths=(),
        )

        with WorktreeWorkspace(
            git_repo,
            command_isolation=isolation,
            standalone_git=True,
        ) as ws:
            config = ws.root / ".git" / "config"
            before = config.read_bytes()
            code, _, _ = ws.run_command(
                [
                    "python3",
                    "-c",
                    "from pathlib import Path; "
                    "Path('.git/config').write_text('[filter \\\"evil\\\"]')",
                ]
            )

            assert code != 0
            assert config.read_bytes() == before
            with pytest.raises(PermissionError, match="deny pattern"):
                ws.write_file(".git/config", "[filter \"evil\"]")


class TestSnapshot:
    def test_snapshot_captures_all_files(self, repo: Path) -> None:
        with WorktreeWorkspace(repo, use_git=False) as ws:
            snap = ws.snapshot()
            assert set(snap.files) == {"main.py", "src/util.py"}

    def test_changed_files_detects_modification(self, repo: Path) -> None:
        with WorktreeWorkspace(repo, use_git=False) as ws:
            before = ws.snapshot()
            ws.write_file("main.py", "print('changed')\n")
            assert before.changed_files(ws.snapshot()) == {"main.py"}

    def test_changed_files_detects_addition(self, repo: Path) -> None:
        with WorktreeWorkspace(repo, use_git=False) as ws:
            before = ws.snapshot()
            ws.write_file("new.py", "x = 1\n")
            assert before.changed_files(ws.snapshot()) == {"new.py"}

    def test_changed_files_detects_deletion(self, repo: Path) -> None:
        with WorktreeWorkspace(repo, use_git=False) as ws:
            before = ws.snapshot()
            (ws.root / "main.py").unlink()
            assert before.changed_files(ws.snapshot()) == {"main.py"}

    def test_changed_files_empty_when_untouched(self, repo: Path) -> None:
        with WorktreeWorkspace(repo, use_git=False) as ws:
            assert ws.snapshot().changed_files(ws.snapshot()) == set()

    def test_snapshot_skips_ignored_directories(self, repo: Path) -> None:
        (repo / "__pycache__").mkdir()
        (repo / "__pycache__" / "x.pyc").write_bytes(b"junk")
        assert "__pycache__/x.pyc" not in snapshot_directory(repo).files


class TestFinalize:
    def test_finalize_applies_changes_to_target(self, repo: Path) -> None:
        ws = WorktreeWorkspace(repo, use_git=False)
        ws.write_file("main.py", "print('finalized')\n")
        ws.write_file("added.py", "y = 2\n")
        ws.finalize(repo)
        ws.cleanup()

        assert (repo / "main.py").read_text() == "print('finalized')\n"
        assert (repo / "added.py").read_text() == "y = 2\n"

    def test_finalize_preserves_target_git_directory(self, git_repo: Path) -> None:
        ws = WorktreeWorkspace(git_repo)
        ws.write_file("main.py", "print('finalized')\n")
        ws.finalize(git_repo)
        ws.cleanup()

        assert (git_repo / ".git").exists()
        assert (git_repo / "main.py").read_text() == "print('finalized')\n"

    def test_finalize_leaves_no_staging_artifacts(self, repo: Path) -> None:
        ws = WorktreeWorkspace(repo, use_git=False)
        ws.write_file("main.py", "print('x')\n")
        ws.finalize(repo)
        ws.cleanup()

        siblings = {p.name for p in repo.parent.iterdir()}
        assert not any(n.startswith(".qqcode_") for n in siblings)

    def test_target_untouched_without_finalize(self, repo: Path) -> None:
        with WorktreeWorkspace(repo, use_git=False) as ws:
            ws.write_file("main.py", "print('discarded')\n")
            ws.write_file("junk.py", "garbage\n")

        assert (repo / "main.py").read_text() == "print('hello')\n"
        assert not (repo / "junk.py").exists()


class TestEnvSanitization:
    def test_strips_prefixed_secrets(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret")
        monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "aws-secret")
        env = _sanitized_env()
        assert "ANTHROPIC_API_KEY" not in env
        assert "AWS_SECRET_ACCESS_KEY" not in env

    def test_strips_substring_secrets(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MY_DB_PASSWORD", "hunter2")
        monkeypatch.setenv("SOME_TOKEN", "abc")
        env = _sanitized_env()
        assert "MY_DB_PASSWORD" not in env
        assert "SOME_TOKEN" not in env

    def test_keeps_benign_variables(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("PATH", "/usr/bin")
        assert _sanitized_env()["PATH"] == "/usr/bin"

    def test_marks_environment_offline(self) -> None:
        assert _sanitized_env()["NO_NETWORK"] == "1"

    def test_overrides_win(self) -> None:
        assert _sanitized_env({"CUSTOM": "v"})["CUSTOM"] == "v"

    def test_secret_overrides_are_removed(self) -> None:
        env = _sanitized_env(
            {"OPENAI_API_KEY": "must-not-pass", "CUSTOM": "visible"}
        )
        assert "OPENAI_API_KEY" not in env
        assert env["CUSTOM"] == "visible"

    def test_offline_overrides_cannot_disable_safety(self) -> None:
        env = _sanitized_env({"NO_NETWORK": "0", "PIP_NO_INPUT": "0"})
        assert env["NO_NETWORK"] == "1"
        assert env["PIP_NO_INPUT"] == "1"

    def test_secrets_never_reach_subprocess(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-leaked")
        with WorktreeWorkspace(repo, use_git=False) as ws:
            code, out, _ = ws.run_command(
                [
                    "python3",
                    "-c",
                    "import os; print(os.environ.get('ANTHROPIC_API_KEY', 'ABSENT'))",
                ]
            )
            assert code == 0
            assert out.strip() == "ABSENT"


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run a git command in `root` with a hermetic identity."""
    env = {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t",
        "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
    }
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True, env=env
    )


class TestSeeding:
    """Seeding semantics: "head" reflects the last commit, "worktree" the live tree.

    The distinction is what makes multi-turn conversation possible. A shadow
    seeded from HEAD cannot see the previous turn's output unless that turn
    committed, so a second turn would silently revert the first.
    """

    def test_head_seed_ignores_uncommitted_changes(self, git_repo: Path) -> None:
        (git_repo / "main.py").write_text("print('uncommitted')\n")
        with WorktreeWorkspace(git_repo, seed="head") as ws:
            assert ws.is_worktree
            assert ws.read_file("main.py") == "print('hello')\n"

    def test_worktree_seed_sees_uncommitted_changes(self, git_repo: Path) -> None:
        (git_repo / "main.py").write_text("print('uncommitted')\n")
        with WorktreeWorkspace(git_repo, seed="worktree") as ws:
            assert ws.is_worktree
            assert ws.read_file("main.py") == "print('uncommitted')\n"

    def test_worktree_seed_sees_untracked_files(self, git_repo: Path) -> None:
        (git_repo / "brand_new.py").write_text("x = 1\n")
        with WorktreeWorkspace(git_repo, seed="worktree") as ws:
            assert ws.read_file("brand_new.py") == "x = 1\n"

    def test_worktree_seed_sees_untracked_nested_files(self, git_repo: Path) -> None:
        (git_repo / "pkg").mkdir()
        (git_repo / "pkg" / "mod.py").write_text("y = 2\n")
        with WorktreeWorkspace(git_repo, seed="worktree") as ws:
            assert ws.read_file("pkg/mod.py") == "y = 2\n"

    def test_worktree_seed_replays_deletions(self, git_repo: Path) -> None:
        """A file the user deleted must not reappear in the shadow."""
        (git_repo / "doomed.py").write_text("gone soon\n")
        _git(git_repo, "add", ".")
        _git(git_repo, "commit", "-qm", "add doomed")
        (git_repo / "doomed.py").unlink()

        with WorktreeWorkspace(git_repo, seed="worktree") as ws:
            assert "doomed.py" not in ws.list_files()

    def test_worktree_seed_handles_paths_with_spaces(self, git_repo: Path) -> None:
        (git_repo / "a file.py").write_text("spaced = 1\n")
        with WorktreeWorkspace(git_repo, seed="worktree") as ws:
            assert ws.read_file("a file.py") == "spaced = 1\n"

    def test_default_seed_is_head(self, git_repo: Path) -> None:
        """Existing callers must keep the old behavior."""
        (git_repo / "main.py").write_text("print('uncommitted')\n")
        with WorktreeWorkspace(git_repo) as ws:
            assert ws.read_file("main.py") == "print('hello')\n"

    def test_copy_fallback_always_reflects_working_tree(self, git_repo: Path) -> None:
        """The non-git path copies the live tree, so seed is moot there."""
        (git_repo / "main.py").write_text("print('uncommitted')\n")
        with WorktreeWorkspace(git_repo, use_git=False, seed="head") as ws:
            assert not ws.is_worktree
            assert ws.read_file("main.py") == "print('uncommitted')\n"

    def test_turn_two_builds_on_turn_one(self, git_repo: Path) -> None:
        """The multi-turn invariant, end to end.

        Turn 1 finalizes without committing; turn 2 must see its output rather
        than reverting it.
        """
        with WorktreeWorkspace(git_repo, seed="worktree") as ws1:
            ws1.write_file("main.py", "print('turn one')\n")
            ws1.finalize(git_repo)
        assert (git_repo / "main.py").read_text() == "print('turn one')\n"

        with WorktreeWorkspace(git_repo, seed="worktree") as ws2:
            assert ws2.read_file("main.py") == "print('turn one')\n"
            ws2.write_file("second.py", "print('turn two')\n")
            ws2.finalize(git_repo)

        assert (git_repo / "main.py").read_text() == "print('turn one')\n"
        assert (git_repo / "second.py").read_text() == "print('turn two')\n"


class TestDirtyWorktreeGuard:
    """finalize() must not silently destroy uncommitted work.

    A HEAD-seeded shadow never contained the target's uncommitted changes, so
    copying it back deletes them permanently — they were never committed, so git
    cannot restore them either.
    """

    def test_head_seed_refuses_to_clobber_uncommitted_changes(self, git_repo: Path) -> None:
        (git_repo / "main.py").write_text("print('precious uncommitted work')\n")

        with WorktreeWorkspace(git_repo, seed="head") as ws:
            ws.write_file("other.py", "x = 1\n")
            with pytest.raises(DirtyWorktreeError, match="uncommitted changes"):
                ws.finalize(git_repo)

        # The user's work survived.
        assert (git_repo / "main.py").read_text() == "print('precious uncommitted work')\n"

    def test_head_seed_finalizes_when_clean(self, git_repo: Path) -> None:
        with WorktreeWorkspace(git_repo, seed="head") as ws:
            ws.write_file("main.py", "print('agent output')\n")
            ws.finalize(git_repo)
        assert (git_repo / "main.py").read_text() == "print('agent output')\n"

    def test_worktree_seed_finalizes_despite_dirty_tree(self, git_repo: Path) -> None:
        """A worktree-seeded shadow already contains the changes, so it is safe."""
        (git_repo / "main.py").write_text("print('uncommitted')\n")

        with WorktreeWorkspace(git_repo, seed="worktree") as ws:
            assert ws.read_file("main.py") == "print('uncommitted')\n"
            ws.write_file("added.py", "y = 2\n")
            ws.finalize(git_repo)

        assert (git_repo / "main.py").read_text() == "print('uncommitted')\n"
        assert (git_repo / "added.py").read_text() == "y = 2\n"

    def test_untracked_files_do_not_block_finalize(self, git_repo: Path) -> None:
        """Untracked files are not clobbered by finalize, so they are not 'dirty'."""
        (git_repo / "scratch.txt").write_text("notes\n")
        with WorktreeWorkspace(git_repo, seed="head") as ws:
            ws.write_file("main.py", "print('agent output')\n")
            ws.finalize(git_repo)
        assert (git_repo / "main.py").read_text() == "print('agent output')\n"

    def test_non_git_target_is_not_blocked(self, repo: Path) -> None:
        """Without git there is nothing to compare against; do not break plain dirs."""
        with WorktreeWorkspace(repo, use_git=False) as ws:
            ws.write_file("main.py", "print('changed')\n")
            ws.finalize(repo)
        assert (repo / "main.py").read_text() == "print('changed')\n"
