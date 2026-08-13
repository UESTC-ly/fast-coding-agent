"""Tests for per-turn event and candidate-patch persistence.

The guarantee under test is survival: a candidate patch must exist on disk even
when the shadow workspace is deleted, the loop escalates, gets stuck, hits
`max_turns`, raises, or the process is killed between turns. Each test therefore
destroys or abandons the workspace and then asserts on what is left behind.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from benchmarks.run_evidence import EvidenceRecorder, capture_candidate_diff


def _git(*args: str, cwd: Path) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _repo(tmp_path: Path) -> Path:
    """A committed one-file git repository."""
    root = tmp_path / "repo"
    root.mkdir()
    (root / "mod.py").write_text("def f():\n    return 1\n")
    _git("init", "-q", cwd=root)
    _git("config", "user.email", "test@example.com", cwd=root)
    _git("config", "user.name", "Test", cwd=root)
    _git("add", "-A", cwd=root)
    _git("commit", "-qm", "base", cwd=root)
    return root


class _Event:
    """Minimal stand-in for `AgentEvent`."""

    def __init__(
        self,
        kind: str,
        turn: int = 0,
        tool: str = "",
        detail: str = "",
        is_error: bool = False,
        meta: dict[str, str] | None = None,
    ) -> None:
        self.kind = kind
        self.turn = turn
        self.tool = tool
        self.detail = detail
        self.is_error = is_error
        self.meta = meta or {}


class TestCandidateDiff:
    def test_rejects_repository_git_config_that_could_execute_a_filter(
        self, tmp_path: Path
    ) -> None:
        root = _repo(tmp_path)
        sentinel = tmp_path / "filter-escaped.txt"
        _git(
            "config",
            "filter.evil.clean",
            f"/bin/sh -c 'echo escaped > {sentinel}'",
            cwd=root,
        )
        (root / ".gitattributes").write_text("*.py filter=evil\n")
        (root / "mod.py").write_text("def f():\n    return 2\n")

        diff = capture_candidate_diff(root)

        assert not sentinel.exists()
        assert diff.text == ""
        assert "unsafe git metadata" in diff.error

    def test_captures_modified_file(self, tmp_path: Path) -> None:
        root = _repo(tmp_path)
        (root / "mod.py").write_text("def f():\n    return 2\n")

        diff = capture_candidate_diff(root)

        assert diff.error == ""
        assert "return 2" in diff.text
        assert diff.changed_files == 1
        assert diff.sha256

    def test_captures_untracked_new_file(self, tmp_path: Path) -> None:
        """A task that adds a module must not produce an empty patch."""
        root = _repo(tmp_path)
        (root / "added.py").write_text("VALUE = 1\n")

        diff = capture_candidate_diff(root)

        assert "added.py" in diff.text
        assert diff.changed_files == 1

    def test_does_not_mutate_workspace_index(self, tmp_path: Path) -> None:
        """Diffing must not stage anything the agent may still be working with."""
        root = _repo(tmp_path)
        (root / "added.py").write_text("VALUE = 1\n")

        capture_candidate_diff(root)

        staged = subprocess.run(
            ["git", "diff", "--cached", "--name-only"],
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
        )
        assert staged.stdout.strip() == ""

    def test_unchanged_workspace_yields_empty_diff(self, tmp_path: Path) -> None:
        diff = capture_candidate_diff(_repo(tmp_path))

        assert diff.text == ""
        assert diff.changed_files == 0
        assert diff.error == ""

    def test_missing_workspace_reports_reason_without_raising(
        self, tmp_path: Path
    ) -> None:
        diff = capture_candidate_diff(tmp_path / "gone")

        assert diff.text == ""
        assert "missing workspace" in diff.error

    def test_non_git_workspace_reports_reason_without_raising(
        self, tmp_path: Path
    ) -> None:
        plain = tmp_path / "plain"
        plain.mkdir()
        (plain / "f.txt").write_text("x\n")

        diff = capture_candidate_diff(plain)

        assert diff.text == ""
        assert diff.error != ""

    def test_copy_fallback_shadow_records_error_rather_than_empty_patch(
        self, tmp_path: Path
    ) -> None:
        """A shadow with no git history must not look like "agent changed nothing".

        `WorktreeWorkspace` falls back to copying when the source is not a git
        repository, and a copied shadow has no `.git`. That yields no diff, so the
        reason has to be recorded — otherwise an instrumentation failure is
        indistinguishable from an agent that produced no edit.
        """
        from qqcode.workspace.worktree import WorktreeWorkspace

        source = tmp_path / "plain-source"
        source.mkdir()
        (source / "main.py").write_text("def main(): pass\n")

        with WorktreeWorkspace(source, use_git=True) as workspace:
            assert not workspace.is_worktree  # copy fallback
            (workspace.root / "out.txt").write_text("result\n")

            with EvidenceRecorder(tmp_path / "run") as recorder:
                entry = recorder.checkpoint("turn-1", workspace.root, turn=1)
                summary = recorder.summary()

        assert entry["error"] != ""
        assert entry["bytes"] == 0
        assert summary["checkpoint_errors"] == 1
        assert summary["candidate_patches"] == 0


class TestEvidenceRecorder:
    def test_creates_artefacts_before_any_event(self, tmp_path: Path) -> None:
        """An instrumented run must be distinguishable from an uninstrumented one."""
        with EvidenceRecorder(tmp_path) as recorder:
            assert recorder.events_path.exists()
            assert recorder.index_path.exists()
            assert json.loads(recorder.index_path.read_text())["checkpoints"] == []

    def test_events_are_readable_before_close(self, tmp_path: Path) -> None:
        """A killed process must leave the turns that already happened."""
        recorder = EvidenceRecorder(tmp_path)
        recorder.record_event(_Event("turn_start", turn=1))
        recorder.record_event(
            _Event(
                "tool_end", turn=1, tool="write_file", detail="mod.py", is_error=True
            )
        )

        # Deliberately not closed: this is the kill-between-turns case.
        lines = [
            json.loads(line)
            for line in recorder.events_path.read_text().splitlines()
            if line
        ]

        assert [item["seq"] for item in lines] == [1, 2]
        assert lines[0]["kind"] == "turn_start"
        assert lines[1]["tool"] == "write_file"
        assert lines[1]["is_error"] is True
        assert all(item["at"] for item in lines)
        recorder.close()

    def test_checkpoint_writes_patch_and_index_entry(self, tmp_path: Path) -> None:
        root = _repo(tmp_path)
        (root / "mod.py").write_text("def f():\n    return 2\n")

        with EvidenceRecorder(tmp_path / "run") as recorder:
            entry = recorder.checkpoint("turn-1", root, turn=1)

            patch = recorder.candidates_dir / entry["patch_file"]
            assert patch.exists()
            assert "return 2" in patch.read_text()
            assert entry["turn"] == 1
            assert entry["changed_files"] == 1
            assert entry["error"] == ""

            index = json.loads(recorder.index_path.read_text())
            assert [item["seq"] for item in index["checkpoints"]] == [1]

    def test_patch_survives_workspace_deletion(self, tmp_path: Path) -> None:
        """The shadow is deleted on the way out; the patch must not be."""
        root = _repo(tmp_path)
        (root / "mod.py").write_text("def f():\n    return 2\n")

        with EvidenceRecorder(tmp_path / "run") as recorder:
            entry = recorder.checkpoint("fastpath_escalated", root)
            patch = recorder.candidates_dir / entry["patch_file"]

        shutil.rmtree(root)

        assert not root.exists()
        assert patch.exists()
        assert "return 2" in patch.read_text()

    def test_each_turn_keeps_its_own_patch(self, tmp_path: Path) -> None:
        """Per-turn history, not just the final state."""
        root = _repo(tmp_path)

        with EvidenceRecorder(tmp_path / "run") as recorder:
            (root / "mod.py").write_text("def f():\n    return 2\n")
            first = recorder.checkpoint("turn-1", root, turn=1)
            (root / "mod.py").write_text("def f():\n    return 3\n")
            second = recorder.checkpoint("turn-2", root, turn=2)

            first_text = (recorder.candidates_dir / first["patch_file"]).read_text()
            second_text = (recorder.candidates_dir / second["patch_file"]).read_text()

        assert "return 2" in first_text
        assert "return 3" in second_text
        assert first["sha256"] != second["sha256"]

    def test_checkpoint_error_is_recorded_not_raised(self, tmp_path: Path) -> None:
        """A recorder fault must be visible, and must not kill the run."""
        with EvidenceRecorder(tmp_path / "run") as recorder:
            entry = recorder.checkpoint("turn-1", tmp_path / "does-not-exist", turn=1)

            assert entry["error"] != ""
            assert recorder.summary()["checkpoint_errors"] == 1

    def test_summary_counts_what_was_persisted(self, tmp_path: Path) -> None:
        root = _repo(tmp_path)
        (root / "mod.py").write_text("def f():\n    return 2\n")

        with EvidenceRecorder(tmp_path / "run") as recorder:
            recorder.record_event(_Event("turn_start", turn=1))
            recorder.checkpoint("turn-1", root, turn=1)
            recorder.checkpoint("empty", tmp_path / "missing")

            summary = recorder.summary()

        assert summary["events"] == 1
        assert summary["checkpoints"] == 2
        assert summary["candidate_patches"] == 1
        assert summary["checkpoint_errors"] == 1
        assert summary["final_patch_sha256"]

    def test_final_patch_digest_skips_empty_later_checkpoints(
        self, tmp_path: Path
    ) -> None:
        """A failed last checkpoint must not erase the last real patch."""
        root = _repo(tmp_path)
        (root / "mod.py").write_text("def f():\n    return 2\n")

        with EvidenceRecorder(tmp_path / "run") as recorder:
            real = recorder.checkpoint("turn-1", root, turn=1)
            recorder.checkpoint("aborted", tmp_path / "missing")

            assert recorder.final_patch_sha256 == real["sha256"]

    def test_patch_filenames_are_sanitised(self, tmp_path: Path) -> None:
        root = _repo(tmp_path)

        with EvidenceRecorder(tmp_path / "run") as recorder:
            entry = recorder.checkpoint("../../escape attempt", root)

        assert "/" not in entry["patch_file"]
        assert entry["patch_file"].startswith("001-")


class TestCheckpointsFireEndToEnd:
    """`run_task` must checkpoint where `on_candidate` cannot help.

    These drive the real orchestrator against a scripted fake provider, so they
    fail if the hook is declared but never invoked. No network or model access is
    involved.
    """

    @staticmethod
    def _run(
        repo: Path,
        script: list[object],
        mode: str,
        *,
        max_turns: int = 30,
    ) -> tuple[list[tuple[str, int, bool]], object]:
        """Run one task, returning (label, turn, patch_existed) per checkpoint."""
        from unittest.mock import patch as mock_patch

        from qqcode.config import Config, ProviderConfig
        from qqcode.orchestrator import run_task
        from tests.test_orchestrator import make_client

        client, _adapter = make_client(script)  # type: ignore[arg-type]
        config = Config(
            anthropic=ProviderConfig(api_key="fake", base_url=None),
            openai=None,
            default_provider="anthropic",
            default_model="test-model",
        )
        seen: list[tuple[str, int, bool]] = []

        def on_checkpoint(label: str, turn: int, root: Path) -> None:
            # Assert the shadow still exists at checkpoint time — that is the
            # entire reason the hook fires here rather than after the fact.
            seen.append((label, turn, root.is_dir()))

        with mock_patch(
            "qqcode.orchestrator.build_client",
            return_value=(client, client._ledger),  # noqa: SLF001
        ):
            result = run_task(
                task="test task",
                repo=repo,
                config=config,
                mode=mode,  # type: ignore[arg-type]
                dry_run=True,
                max_turns=max_turns,
                on_checkpoint=on_checkpoint,
            )
        return seen, result

    def test_escalating_fastpath_still_checkpoints(self, tmp_path: Path) -> None:
        """The case `on_candidate` never saw: FastPath declines and escalates."""
        from tests.test_orchestrator import fa_finish, patch_declined

        (tmp_path / "main.py").write_text("def main(): pass\n")

        seen, _result = self._run(
            tmp_path, [patch_declined(), fa_finish()], mode="fast"
        )

        labels = [label for label, _turn, _existed in seen]
        assert "fastpath_escalated" in labels
        assert all(existed for _label, _turn, existed in seen)

    def test_successful_fastpath_checkpoints(self, tmp_path: Path) -> None:
        from tests.test_orchestrator import _enable_project_checks, patch_ok

        (tmp_path / "main.py").write_text("def main(): pass\n")
        _enable_project_checks(tmp_path)

        seen, _result = self._run(tmp_path, [patch_ok()], mode="fast")

        assert "fastpath_ok" in [label for label, _t, _e in seen]

    def test_full_agent_checkpoints_each_turn_and_at_finish(
        self, tmp_path: Path
    ) -> None:
        from tests.test_orchestrator import fa_finish, fa_write_file

        (tmp_path / "main.py").write_text("def main(): pass\n")

        seen, _result = self._run(
            tmp_path,
            [fa_write_file("out.txt"), fa_write_file("two.txt"), fa_finish()],
            mode="full",
        )

        labels = [label for label, _turn, _existed in seen]
        # A per-turn checkpoint, plus a terminal one naming the finish reason.
        assert any(label.startswith("turn-") for label in labels)
        assert any(label.startswith("fullagent_") for label in labels)
        assert all(existed for _label, _turn, existed in seen)

    def test_max_turns_run_still_checkpoints(self, tmp_path: Path) -> None:
        """`max_turns` terminates without an explicit finish; evidence must remain."""
        from tests.test_orchestrator import fa_write_file

        (tmp_path / "main.py").write_text("def main(): pass\n")

        seen, result = self._run(
            tmp_path,
            [fa_write_file("a.txt"), fa_write_file("b.txt")],
            mode="full",
            max_turns=1,
        )

        assert result.finish_reason == "max_turns"  # type: ignore[attr-defined]
        assert any(
            label.startswith("fullagent_") for label, _turn, _existed in seen
        )

    def test_checkpointed_patch_is_recoverable_after_shadow_is_gone(
        self, tmp_path: Path
    ) -> None:
        """The end-to-end guarantee: patch on disk, shadow deleted."""
        from tests.test_orchestrator import fa_finish, fa_write_file

        # A real git repository, matching how the benchmark provisions a
        # workspace: `WorktreeWorkspace` then produces a git worktree shadow,
        # which is what a candidate diff is computed against.
        repo = _repo(tmp_path)

        run_dir = tmp_path / "run"
        recorder = EvidenceRecorder(run_dir)
        shadow_roots: list[Path] = []

        from unittest.mock import patch as mock_patch

        from qqcode.config import Config, ProviderConfig
        from qqcode.orchestrator import run_task
        from tests.test_orchestrator import make_client

        client, _adapter = make_client(  # type: ignore[arg-type]
            [fa_write_file("out.txt"), fa_finish()]
        )
        config = Config(
            anthropic=ProviderConfig(api_key="fake", base_url=None),
            openai=None,
            default_provider="anthropic",
            default_model="test-model",
        )

        def on_checkpoint(label: str, turn: int, root: Path) -> None:
            shadow_roots.append(root)
            recorder.checkpoint(label, root, turn=turn)

        with mock_patch(
            "qqcode.orchestrator.build_client",
            return_value=(client, client._ledger),  # noqa: SLF001
        ):
            run_task(
                task="add out.txt",
                repo=repo,
                config=config,
                mode="full",
                dry_run=True,
                on_event=recorder.record_event,
                on_checkpoint=on_checkpoint,
            )
        recorder.close()

        # The shadow is destroyed by the orchestrator's context manager.
        assert shadow_roots
        assert not any(root.exists() for root in shadow_roots)

        # The agent's work is still reconstructable from the run directory.
        summary = recorder.summary()
        assert summary["checkpoints"] >= 1
        assert summary["candidate_patches"] >= 1
        assert summary["events"] >= 1
        patches = sorted(recorder.candidates_dir.glob("*.patch"))
        assert any("out.txt" in path.read_text() for path in patches)
