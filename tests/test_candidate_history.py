"""Tests that candidate_history links receipts to per-turn patches.

Stage 2 proved that patches survive workspace deletion; stage 4 must prove
that `runs.json` remembers where they are so an offline audit can find them.
"""

from __future__ import annotations

import json
from pathlib import Path

from benchmarks import qqcode_benchmark as bench
from benchmarks.run_evidence import EvidenceRecorder


class TestCandidateHistoryReceipt:
    """The receipt must link to the per-turn patches that survived the run."""

    def test_apply_evidence_populates_candidate_history(
        self, tmp_path: Path
    ) -> None:
        """_apply_evidence must copy the checkpoint list from the recorder."""
        run_dir = tmp_path / "run"
        recorder = EvidenceRecorder(run_dir)
        recorder.record_event(
            type("Event", (), {"kind": "turn_start", "turn": 1, "tool": "", "detail": "", "is_error": False, "meta": {}})()
        )

        # Simulate a workspace with a change
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        (workspace / ".git").mkdir()
        (workspace / "out.txt").write_text("result\n")

        recorder.checkpoint("turn-1", workspace, turn=1)
        recorder.checkpoint("turn-2", workspace, turn=2)
        recorder.close()

        record = bench.RunRecord(
            task_id="test",
            category="simple",
            mode="automatic",
            order="AB",
            cycle=1,
            agent_success=True,
            mode_used="fastpath",
            finish_reason="complete",
            fastpath_attempted=True,
            fastpath_success=True,
            turns_used=2,
            tokens_total=100,
            tokens_routing=10,
            tokens_fastpath=90,
            tokens_fullagent=0,
            tokens_subagent=0,
            duration_ms=1000.0,
            behavioral_complete=True,
            acceptance_output="",
        )

        bench._apply_evidence(record, recorder)

        assert len(record.candidate_history) == 2
        assert record.candidate_history[0]["label"] == "turn-1"
        assert record.candidate_history[0]["turn"] == 1
        assert record.candidate_history[0]["patch_file"]
        assert record.candidate_history[0]["sha256"]
        assert record.candidate_history[1]["label"] == "turn-2"
        assert record.candidate_history[1]["turn"] == 2

    def test_candidate_history_omits_internal_fields(
        self, tmp_path: Path
    ) -> None:
        """The receipt must not leak internal recorder fields like 'truncated'."""
        run_dir = tmp_path / "run"
        recorder = EvidenceRecorder(run_dir)

        workspace = tmp_path / "workspace"
        workspace.mkdir()
        (workspace / ".git").mkdir()
        (workspace / "out.txt").write_text("x\n")

        recorder.checkpoint("test", workspace, turn=1)
        recorder.close()

        record = bench.RunRecord(
            task_id="test",
            category="simple",
            mode="automatic",
            order="AB",
            cycle=1,
            agent_success=True,
            mode_used="fastpath",
            finish_reason="complete",
            fastpath_attempted=True,
            fastpath_success=True,
            turns_used=1,
            tokens_total=100,
            tokens_routing=10,
            tokens_fastpath=90,
            tokens_fullagent=0,
            tokens_subagent=0,
            duration_ms=1000.0,
            behavioral_complete=True,
            acceptance_output="",
        )

        bench._apply_evidence(record, recorder)

        for cp in record.candidate_history:
            assert "truncated" not in cp

    def test_empty_history_when_no_checkpoints(
        self, tmp_path: Path
    ) -> None:
        """A run with no checkpoints must have an empty history, not null."""
        run_dir = tmp_path / "run"
        recorder = EvidenceRecorder(run_dir)
        recorder.close()

        record = bench.RunRecord(
            task_id="test",
            category="simple",
            mode="automatic",
            order="AB",
            cycle=1,
            agent_success=True,
            mode_used="fastpath",
            finish_reason="complete",
            fastpath_attempted=True,
            fastpath_success=True,
            turns_used=0,
            tokens_total=100,
            tokens_routing=10,
            tokens_fastpath=90,
            tokens_fullagent=0,
            tokens_subagent=0,
            duration_ms=1000.0,
            behavioral_complete=True,
            acceptance_output="",
        )

        bench._apply_evidence(record, recorder)

        assert record.candidate_history == []

    def test_candidate_history_serializes_to_json(
        self, tmp_path: Path
    ) -> None:
        """RunRecord.to_dict() must include candidate_history."""
        run_dir = tmp_path / "run"
        recorder = EvidenceRecorder(run_dir)

        workspace = tmp_path / "workspace"
        workspace.mkdir()
        (workspace / ".git").mkdir()
        (workspace / "out.txt").write_text("x\n")

        recorder.checkpoint("test", workspace, turn=1)
        recorder.close()

        record = bench.RunRecord(
            task_id="test",
            category="simple",
            mode="automatic",
            order="AB",
            cycle=1,
            agent_success=True,
            mode_used="fastpath",
            finish_reason="complete",
            fastpath_attempted=True,
            fastpath_success=True,
            turns_used=1,
            tokens_total=100,
            tokens_routing=10,
            tokens_fastpath=90,
            tokens_fullagent=0,
            tokens_subagent=0,
            duration_ms=1000.0,
            behavioral_complete=True,
            acceptance_output="",
        )

        bench._apply_evidence(record, recorder)

        serialized = record.to_dict()
        assert "candidate_history" in serialized
        assert isinstance(serialized["candidate_history"], list)
        assert len(serialized["candidate_history"]) == 1

        # Must be JSON-serializable
        json.dumps(serialized)

