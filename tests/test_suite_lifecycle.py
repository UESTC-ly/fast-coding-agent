"""Tests for generic suite lifecycle policy and execute fail-closed guard.

The lifecycle mechanism must be generic: no task id, model name, difficulty, or
error string can override the policy table. A retired manifest refuses live
operations, but offline loading, listing, and auditing must keep working so
historical receipts stay interpretable.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from benchmarks import suite_lifecycle


class TestLifecycleParser:
    def test_manifest_without_lifecycle_defaults_to_active(self, tmp_path: Path) -> None:
        manifest = tmp_path / "suite.json"
        manifest.write_text('{"tasks": []}')

        lc = suite_lifecycle.parse_lifecycle(manifest, json.loads(manifest.read_text()))

        assert lc.status == suite_lifecycle.STATUS_ACTIVE
        assert lc.permits(suite_lifecycle.OPERATION_EXECUTE)
        assert lc.permits(suite_lifecycle.OPERATION_VERIFY_FIXTURES)

    def test_active_lifecycle_authorises_all_live_operations(self, tmp_path: Path) -> None:
        manifest = tmp_path / "suite.json"
        manifest.write_text('{"lifecycle": {"status": "active"}, "tasks": []}')

        lc = suite_lifecycle.parse_lifecycle(manifest, json.loads(manifest.read_text()))

        assert lc.status == suite_lifecycle.STATUS_ACTIVE
        assert lc.permits(suite_lifecycle.OPERATION_EXECUTE)
        assert lc.permits(suite_lifecycle.OPERATION_VERIFY_FIXTURES)

    def test_retired_lifecycle_refuses_all_live_operations(self, tmp_path: Path) -> None:
        manifest = tmp_path / "suite.json"
        manifest.write_text(
            json.dumps(
                {
                    "lifecycle": {
                        "status": "retired",
                        "reason": "Replaced by sealed contract suite",
                        "effective_date": "2026-08-10",
                    },
                    "tasks": [],
                }
            )
        )

        lc = suite_lifecycle.parse_lifecycle(manifest, json.loads(manifest.read_text()))

        assert lc.status == suite_lifecycle.STATUS_RETIRED
        assert not lc.permits(suite_lifecycle.OPERATION_EXECUTE)
        assert not lc.permits(suite_lifecycle.OPERATION_VERIFY_FIXTURES)

    def test_retired_status_requires_reason(self, tmp_path: Path) -> None:
        manifest = tmp_path / "suite.json"
        manifest.write_text('{"lifecycle": {"status": "retired"}, "tasks": []}')

        with pytest.raises(ValueError, match="requires a reason"):
            suite_lifecycle.parse_lifecycle(manifest, json.loads(manifest.read_text()))

    def test_retired_with_empty_reason_fails(self, tmp_path: Path) -> None:
        manifest = tmp_path / "suite.json"
        manifest.write_text(
            '{"lifecycle": {"status": "retired", "reason": "  "}, "tasks": []}'
        )

        with pytest.raises(ValueError, match="requires a reason"):
            suite_lifecycle.parse_lifecycle(manifest, json.loads(manifest.read_text()))

    def test_unknown_status_fails(self, tmp_path: Path) -> None:
        manifest = tmp_path / "suite.json"
        manifest.write_text(
            '{"lifecycle": {"status": "deprecated", "reason": "test"}, "tasks": []}'
        )

        with pytest.raises(ValueError, match="unknown lifecycle status.*deprecated"):
            suite_lifecycle.parse_lifecycle(manifest, json.loads(manifest.read_text()))

    def test_lifecycle_must_be_object(self, tmp_path: Path) -> None:
        manifest = tmp_path / "suite.json"
        manifest.write_text('{"lifecycle": "retired", "tasks": []}')

        with pytest.raises(ValueError, match="lifecycle must be an object"):
            suite_lifecycle.parse_lifecycle(manifest, json.loads(manifest.read_text()))

    def test_unsupported_lifecycle_field_fails(self, tmp_path: Path) -> None:
        manifest = tmp_path / "suite.json"
        manifest.write_text(
            json.dumps(
                {
                    "lifecycle": {
                        "status": "retired",
                        "reason": "test",
                        "statuss": "typo",
                    },
                    "tasks": [],
                }
            )
        )

        with pytest.raises(ValueError, match="unsupported lifecycle fields.*statuss"):
            suite_lifecycle.parse_lifecycle(manifest, json.loads(manifest.read_text()))

    def test_lifecycle_preserves_optional_metadata(self, tmp_path: Path) -> None:
        manifest = tmp_path / "suite.json"
        manifest.write_text(
            json.dumps(
                {
                    "lifecycle": {
                        "status": "retired",
                        "reason": "Experiment boundary",
                        "effective_date": "2026-08-10",
                        "references": ["docs/HANDOFF.md", "docs/TASKSET_REPORT.md"],
                    },
                    "tasks": [],
                }
            )
        )

        lc = suite_lifecycle.parse_lifecycle(manifest, json.loads(manifest.read_text()))

        assert lc.reason == "Experiment boundary"
        assert lc.effective_date == "2026-08-10"
        assert lc.references == ("docs/HANDOFF.md", "docs/TASKSET_REPORT.md")

    def test_unknown_operation_raises(self, tmp_path: Path) -> None:
        manifest = tmp_path / "suite.json"
        manifest.write_text('{"lifecycle": {"status": "active"}, "tasks": []}')
        lc = suite_lifecycle.parse_lifecycle(manifest, json.loads(manifest.read_text()))

        with pytest.raises(ValueError, match="unknown lifecycle operation"):
            lc.permits("deploy")


class TestRefusalLogic:
    def test_refusals_returns_empty_when_all_permit(self, tmp_path: Path) -> None:
        m1 = tmp_path / "active.json"
        m1.write_text('{"lifecycle": {"status": "active"}, "tasks": []}')
        m2 = tmp_path / "default.json"
        m2.write_text('{"tasks": []}')

        lc1 = suite_lifecycle.parse_lifecycle(m1, json.loads(m1.read_text()))
        lc2 = suite_lifecycle.parse_lifecycle(m2, json.loads(m2.read_text()))

        refusing = suite_lifecycle.refusals(
            [lc1, lc2], suite_lifecycle.OPERATION_EXECUTE
        )

        assert refusing == []

    def test_refusals_returns_all_refusing_manifests(self, tmp_path: Path) -> None:
        m1 = tmp_path / "retired1.json"
        m1.write_text(
            '{"lifecycle": {"status": "retired", "reason": "first"}, "tasks": []}'
        )
        m2 = tmp_path / "active.json"
        m2.write_text('{"lifecycle": {"status": "active"}, "tasks": []}')
        m3 = tmp_path / "retired2.json"
        m3.write_text(
            '{"lifecycle": {"status": "retired", "reason": "second"}, "tasks": []}'
        )

        lc1 = suite_lifecycle.parse_lifecycle(m1, json.loads(m1.read_text()))
        lc2 = suite_lifecycle.parse_lifecycle(m2, json.loads(m2.read_text()))
        lc3 = suite_lifecycle.parse_lifecycle(m3, json.loads(m3.read_text()))

        refusing = suite_lifecycle.refusals(
            [lc1, lc2, lc3], suite_lifecycle.OPERATION_EXECUTE
        )

        assert len(refusing) == 2
        assert lc1 in refusing
        assert lc3 in refusing
        assert lc2 not in refusing

    def test_format_refusal_includes_all_metadata(self, tmp_path: Path) -> None:
        manifest = tmp_path / "retired.json"
        manifest.write_text(
            json.dumps(
                {
                    "lifecycle": {
                        "status": "retired",
                        "reason": "Experiment boundary reached",
                        "effective_date": "2026-08-10",
                        "references": ["docs/HANDOFF.md"],
                    },
                    "tasks": [],
                }
            )
        )
        lc = suite_lifecycle.parse_lifecycle(manifest, json.loads(manifest.read_text()))

        message = suite_lifecycle.format_refusal(
            suite_lifecycle.OPERATION_EXECUTE, [lc]
        )

        assert "Refusing --execute" in message
        assert "1 manifest(s) do not authorise it" in message
        assert str(manifest) in message
        assert "status: retired" in message
        assert "effective: 2026-08-10" in message
        assert "reason: Experiment boundary reached" in message
        assert "see: docs/HANDOFF.md" in message
        assert "No fixture was provisioned and no model call was made" in message

    def test_format_refusal_pluralizes_correctly(self, tmp_path: Path) -> None:
        m1 = tmp_path / "r1.json"
        m1.write_text('{"lifecycle": {"status": "retired", "reason": "r1"}, "tasks": []}')
        m2 = tmp_path / "r2.json"
        m2.write_text('{"lifecycle": {"status": "retired", "reason": "r2"}, "tasks": []}')

        lc1 = suite_lifecycle.parse_lifecycle(m1, json.loads(m1.read_text()))
        lc2 = suite_lifecycle.parse_lifecycle(m2, json.loads(m2.read_text()))

        message = suite_lifecycle.format_refusal(
            suite_lifecycle.OPERATION_VERIFY_FIXTURES, [lc1, lc2]
        )

        assert "Refusing --verify-fixtures" in message
        assert "2 manifest(s) do not authorise it" in message
        assert str(m1) in message
        assert str(m2) in message
