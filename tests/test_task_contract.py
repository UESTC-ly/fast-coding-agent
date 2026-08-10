"""Tests for schema v2 task contract validation.

The contract exists for one reason: a paired Automatic-versus-Forced-Full
comparison is only interpretable if acceptance failure means "the agent did not
produce the required behaviour". A task whose hidden test demands something the
statement never stated fails both arms for a reason unrelated to routing, and
silently shrinks the usable denominator.

These tests therefore lock structural admissibility only. Whether a criterion is
genuinely derivable from the statement is a human audit; a validator that claimed
to decide it would launder unaudited tasks into the experiment.
"""

from __future__ import annotations

from typing import Any

import pytest

from benchmarks.task_contract import (
    MIN_SUCCESS_CRITERIA,
    SCHEMA_V1,
    SCHEMA_V2,
    format_violations,
    task_schema_version,
    validate_task_contract,
    validate_task_contracts,
)


def _v2_task(**overrides: Any) -> dict[str, Any]:
    """A minimal admissible v2 task."""
    task: dict[str, Any] = {
        "id": "example-task",
        "category": "simple",
        "source_statement": "Support binary file mode when loading configuration.",
        "baseline_behavior": (
            "Loading a TOML config raises UnicodeDecodeError because the file is "
            "opened in text mode."
        ),
        "target_behavior": (
            "Loading a TOML config in binary mode returns the parsed key-value "
            "pairs; text mode keeps working."
        ),
        "success_criteria": [
            "Loading a valid TOML file in binary mode returns the parsed values.",
            "Loading a valid config in text mode still succeeds.",
        ],
    }
    task.update(overrides)
    return task


class TestSchemaVersionResolution:
    def test_task_inherits_suite_default(self) -> None:
        assert task_schema_version({"id": "t"}, suite_default=SCHEMA_V2) == SCHEMA_V2
        assert task_schema_version({"id": "t"}, suite_default=SCHEMA_V1) == SCHEMA_V1

    def test_task_may_override_suite_default(self) -> None:
        task = {"id": "t", "schema_version": SCHEMA_V1}

        assert task_schema_version(task, suite_default=SCHEMA_V2) == SCHEMA_V1

    def test_unknown_version_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="unknown schema_version 3"):
            task_schema_version(
                {"id": "t", "schema_version": 3}, suite_default=SCHEMA_V1
            )

    def test_non_integer_version_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="must be an integer"):
            task_schema_version(
                {"id": "t", "schema_version": "2"}, suite_default=SCHEMA_V1
            )

    def test_bool_is_not_accepted_as_version(self) -> None:
        """`True == 1` in Python; a boolean must not silently mean v1."""
        with pytest.raises(ValueError, match="must be an integer"):
            task_schema_version(
                {"id": "t", "schema_version": True}, suite_default=SCHEMA_V1
            )


class TestV1Exemption:
    def test_v1_task_without_contract_is_admissible(self) -> None:
        """Retired cohorts must stay loadable and auditable offline."""
        task = {"id": "legacy", "category": "simple", "acceptance_command": ["true"]}

        assert validate_task_contract(task, suite_default=SCHEMA_V1) == []

    def test_v1_task_is_not_checked_even_with_partial_contract(self) -> None:
        task = {"id": "legacy", "baseline_behavior": ""}

        assert validate_task_contract(task, suite_default=SCHEMA_V1) == []


class TestV2RequiresContract:
    def test_admissible_task_has_no_violations(self) -> None:
        assert validate_task_contract(_v2_task(), suite_default=SCHEMA_V2) == []

    @pytest.mark.parametrize(
        "missing", ["baseline_behavior", "target_behavior", "success_criteria"]
    )
    def test_missing_contract_field_is_reported(self, missing: str) -> None:
        task = _v2_task()
        del task[missing]

        violations = validate_task_contract(task, suite_default=SCHEMA_V2)

        assert [item.field for item in violations] == [missing]
        assert "required by schema_version 2" in violations[0].problem

    def test_all_missing_fields_are_reported_together(self) -> None:
        """A task author should see every gap in one pass."""
        task = {"id": "bare", "schema_version": SCHEMA_V2}

        violations = validate_task_contract(task, suite_default=SCHEMA_V2)

        assert {item.field for item in violations} == {
            "baseline_behavior",
            "target_behavior",
            "success_criteria",
        }

    @pytest.mark.parametrize("blank", ["", "   ", "\n"])
    def test_blank_behaviour_text_is_rejected(self, blank: str) -> None:
        violations = validate_task_contract(
            _v2_task(target_behavior=blank), suite_default=SCHEMA_V2
        )

        assert any(item.field == "target_behavior" for item in violations)


class TestSuccessCriteria:
    def test_single_criterion_is_rejected(self) -> None:
        """One assertion cannot also express that nothing regressed."""
        violations = validate_task_contract(
            _v2_task(success_criteria=["Binary mode returns parsed values."]),
            suite_default=SCHEMA_V2,
        )

        assert any(
            f"at least {MIN_SUCCESS_CRITERIA}" in item.problem for item in violations
        )

    def test_criteria_must_be_a_list(self) -> None:
        violations = validate_task_contract(
            _v2_task(success_criteria="two things happen"), suite_default=SCHEMA_V2
        )

        assert any(item.problem == "must be a list" for item in violations)

    def test_duplicate_criteria_are_reported(self) -> None:
        """Repetition inflates apparent coverage without testing more."""
        repeated = (
            "Loading a valid TOML file in binary mode returns the parsed values."
        )
        violations = validate_task_contract(
            _v2_task(
                success_criteria=[
                    repeated,
                    "  LOADING a valid TOML file in binary mode returns THE parsed "
                    "values.  ",
                ]
            ),
            suite_default=SCHEMA_V2,
        )

        assert any(
            "duplicates an earlier assertion" in item.problem for item in violations
        )

    def test_blank_criterion_is_reported_with_its_index(self) -> None:
        violations = validate_task_contract(
            _v2_task(success_criteria=["Binary mode returns parsed values.", "  "]),
            suite_default=SCHEMA_V2,
        )

        assert any(item.field == "success_criteria[1]" for item in violations)


class TestImplementationLeakage:
    """A contract must not score implementation style as task completion."""

    @pytest.mark.parametrize(
        "text",
        [
            "The traceback reports line number 42.",
            "The output contains exactly the string '@foo'.",
            "The fix must call _resolve_path before returning.",
            "A helper function named _load_binary handles the new mode.",
        ],
    )
    def test_source_shape_in_target_behaviour_is_rejected(self, text: str) -> None:
        violations = validate_task_contract(
            _v2_task(target_behavior=text), suite_default=SCHEMA_V2
        )

        assert any(
            "source shape rather than observable behaviour" in item.problem
            for item in violations
        )

    def test_source_shape_in_a_criterion_is_rejected(self) -> None:
        violations = validate_task_contract(
            _v2_task(
                success_criteria=[
                    "Binary mode returns the parsed values.",
                    "The error message quotes exactly the string 'mode=rb'.",
                ]
            ),
            suite_default=SCHEMA_V2,
        )

        assert any(item.field == "success_criteria[1]" for item in violations)

    def test_behavioural_wording_is_accepted(self) -> None:
        """The check must not reject legitimate observable-behaviour wording."""
        task = _v2_task(
            target_behavior=(
                "Calling the loader with an unreadable path raises FileNotFoundError "
                "and leaves the existing configuration unchanged."
            ),
            success_criteria=[
                "An unreadable path raises FileNotFoundError.",
                "The previously loaded configuration is still readable afterwards.",
            ],
        )

        assert validate_task_contract(task, suite_default=SCHEMA_V2) == []


class TestBaselineTargetDistinction:
    def test_identical_baseline_and_target_is_rejected(self) -> None:
        """Without a stated change, acceptance cannot separate fixed from untouched."""
        same = "Loading a TOML config returns the parsed key-value pairs."
        violations = validate_task_contract(
            _v2_task(baseline_behavior=same, target_behavior=same),
            suite_default=SCHEMA_V2,
        )

        assert any(
            "identical to baseline_behavior" in item.problem for item in violations
        )

    def test_whitespace_and_case_differences_do_not_count_as_a_change(self) -> None:
        violations = validate_task_contract(
            _v2_task(
                baseline_behavior="Loading a TOML config fails.",
                target_behavior="  loading a   TOML CONFIG fails.  ",
            ),
            suite_default=SCHEMA_V2,
        )

        assert any(
            "identical to baseline_behavior" in item.problem for item in violations
        )


class TestBundleValidation:
    def test_mixed_bundle_reports_only_inadmissible_tasks(self) -> None:
        tasks = [
            _v2_task(id="good-1"),
            {"id": "legacy", "schema_version": SCHEMA_V1},
            _v2_task(id="bad-1", success_criteria=["only one"]),
        ]

        violations = validate_task_contracts(tasks, suite_default=SCHEMA_V2)

        assert {item.task_id for item in violations} == {"bad-1"}

    def test_clean_bundle_has_no_violations(self) -> None:
        tasks = [_v2_task(id="a"), _v2_task(id="b")]

        assert validate_task_contracts(tasks, suite_default=SCHEMA_V2) == []

    def test_format_lists_every_violation_and_states_no_model_call(self) -> None:
        tasks = [
            _v2_task(id="bad-1", success_criteria=["only one"]),
            _v2_task(id="bad-2", target_behavior=""),
        ]

        message = format_violations(
            validate_task_contracts(tasks, suite_default=SCHEMA_V2)
        )

        assert "2 task(s)" in message
        assert "bad-1" in message
        assert "bad-2" in message
        assert "no model call was made" in message
