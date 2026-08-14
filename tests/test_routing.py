"""Tests for routing: L0/L1/L2 classification and FastPath execution."""

from __future__ import annotations

from unittest.mock import Mock

import pytest

from qqcode.models.billing import BilledClient
from qqcode.models.protocol import (
    Completion,
    CostLedger,
    ModelTier,
    TextContent,
    ToolUseContent,
    Usage,
)
from qqcode.routing import RoutingDecision, route_task
from qqcode.skills import RoutingHint, Skill, SkillIndex


def test_l0_forces_fullagent_on_complex_keyword() -> None:
    """L0 detects complex keywords and routes to FullAgent."""
    index = SkillIndex()
    result = route_task("refactor the authentication module", index, client=None)

    assert result.decision == RoutingDecision.FULLAGENT
    assert result.confidence == 1.0
    assert "L0: Complex keyword" in result.reasoning


def test_l0_forces_fullagent_on_long_task() -> None:
    """L0 detects task length exceeding FastPath budget."""
    index = SkillIndex()
    long_task = "x" * 901
    result = route_task(long_task, index, client=None)

    assert result.decision == RoutingDecision.FULLAGENT
    assert result.confidence == 1.0
    assert "exceeds FastPath budget" in result.reasoning


def test_l0_allows_bounded_formal_task_length_to_reach_l1() -> None:
    """Task prose under the calibrated budget must be judged by semantics."""
    client = Mock(spec=BilledClient)
    client.invoke.return_value = Completion(
        content=[
            ToolUseContent(
                id="call_1",
                name="classify_task",
                input={
                    "decision": "fastpath",
                    "confidence": 0.95,
                    "files": ["bounded.py"],
                    "reasoning": "bounded local edit",
                },
            )
        ],
        stop_reason="tool_use",
        usage=Usage(input_tokens=100, output_tokens=50),
        raw={},
    )
    task = "Fix bounded.py. " + ("x" * 780)

    result = route_task(task, SkillIndex(), client=client)

    assert len(task) < 900
    assert client.invoke.called
    assert result.decision is RoutingDecision.FASTPATH


def test_l0_respects_skill_routing_hint_full() -> None:
    """L0 honors skill routing hint demanding FullAgent."""
    skill = Skill(
        name="test",
        description="test skill",
        body="test",
        keywords=("special",),
        routing_hint=RoutingHint.FULL,
    )
    index = SkillIndex([skill])
    result = route_task("do something special", index, client=None)

    assert result.decision == RoutingDecision.FULLAGENT
    assert result.confidence == 1.0
    assert "routing hint demands FullAgent" in result.reasoning


def test_l0_respects_skill_routing_hint_fast() -> None:
    """A FAST skill is a candidate hint, not authority to patch a question."""
    skill = Skill(
        name="test",
        description="test skill",
        body="test",
        keywords=("simple",),
        routing_hint=RoutingHint.FAST,
    )
    index = SkillIndex([skill])
    result = route_task("what does this simple feature do?", index, client=None)

    assert result.decision == RoutingDecision.FULLAGENT
    assert result.layer == "fallback"


def test_l1_classifier_called_when_l0_insufficient() -> None:
    """L1 classifier is invoked when L0 cannot decide."""
    index = SkillIndex()

    # Mock BilledClient returning L1 classification
    mock_client = Mock(spec=BilledClient)
    mock_client.invoke.return_value = Completion(
        content=[
            ToolUseContent(
                id="call_1",
                name="classify_task",
                input={
                    "decision": "fastpath",
                    "confidence": 0.9,
                    "files": ["foo.py"],
                    "reasoning": "Simple task",
                },
            )
        ],
        stop_reason="tool_use",
        usage=Usage(input_tokens=100, output_tokens=50),
        raw={},
    )

    result = route_task("fix typo in foo.py", index, client=mock_client)

    # L1 was called
    assert mock_client.invoke.called
    call_kwargs = mock_client.invoke.call_args.kwargs
    assert call_kwargs["phase"] == "routing"
    assert call_kwargs["tier"] == ModelTier.FAST
    system_text = " ".join(
        block.text
        for message in call_kwargs["messages"]
        for block in message.content
        if isinstance(block, TextContent)
        and message.role.value == "system"
    )
    assert "direct text response" in system_text
    assert "Unknown exact file names alone" in system_text
    assert "post-patch verification" in system_text
    assert "Do not choose FullAgent merely because code must be edited" in system_text
    assert "Do not include test files unless the request explicitly asks" in system_text

    # L2 accepted L1 decision
    assert result.decision == RoutingDecision.FASTPATH
    assert result.confidence == 0.9
    assert result.files_hint == ("foo.py",)


def test_l1_emits_a_visible_status_while_waiting() -> None:
    events = []
    client = _l1_naming(["foo.py"])

    route_task("fix typo in foo.py", SkillIndex(), client=client, on_event=events.append)

    assert [event.kind for event in events] == ["status"]
    assert events[0].detail == "routing · waiting for L1 classifier"


def test_l2_overrides_fastpath_when_too_many_files() -> None:
    """L2 gate overrides FastPath when file count exceeds limit."""
    index = SkillIndex()

    mock_client = Mock(spec=BilledClient)
    mock_client.invoke.return_value = Completion(
        content=[
            ToolUseContent(
                id="call_1",
                name="classify_task",
                input={
                    "decision": "fastpath",
                    "confidence": 0.95,
                    "files": ["a.py", "b.py", "c.py", "d.py"],  # 4 files > MAX (3)
                    "reasoning": "Looks simple",
                },
            )
        ],
        stop_reason="tool_use",
        usage=Usage(input_tokens=100, output_tokens=50),
        raw={},
    )

    result = route_task("update four files", index, client=mock_client)

    assert result.decision == RoutingDecision.FULLAGENT
    assert result.confidence == 1.0
    assert "exceed FastPath limit" in result.reasoning


def test_l2_overrides_fastpath_when_low_confidence() -> None:
    """L2 gate escalates to FullAgent when L1 confidence is low."""
    index = SkillIndex()

    mock_client = Mock(spec=BilledClient)
    mock_client.invoke.return_value = Completion(
        content=[
            ToolUseContent(
                id="call_1",
                name="classify_task",
                input={
                    "decision": "fastpath",
                    "confidence": 0.6,  # < 0.7 threshold
                    "files": ["foo.py"],
                    "reasoning": "Not sure",
                },
            )
        ],
        stop_reason="tool_use",
        usage=Usage(input_tokens=100, output_tokens=50),
        raw={},
    )

    result = route_task("ambiguous task", index, client=mock_client)

    assert result.decision == RoutingDecision.FULLAGENT
    assert result.confidence == 1.0
    assert "Low confidence" in result.reasoning


def test_fallback_to_fullagent_when_no_client() -> None:
    """Unknown requests need the general agent, not the patch-only optimizer."""
    index = SkillIndex()
    result = route_task("simple task without obvious signals", index, client=None)

    assert result.decision == RoutingDecision.FULLAGENT
    assert result.confidence == 0.5
    assert "general agent" in result.reasoning


def test_fallback_to_fullagent_when_l1_fails() -> None:
    """A classifier failure must not force an unknown request through FastPath."""
    index = SkillIndex()

    mock_client = Mock(spec=BilledClient)
    mock_client.invoke.side_effect = RuntimeError("API error")

    result = route_task("task with L1 error", index, client=mock_client)

    assert result.decision == RoutingDecision.FULLAGENT
    assert result.confidence == 0.5
    assert "general agent" in result.reasoning


@pytest.mark.parametrize("missing", ["decision", "confidence", "files", "reasoning"])
def test_l1_schema_violation_uses_the_existing_fallback_and_is_counted(
    missing: str,
) -> None:
    """Any required-field violation is a model-response anomaly, not a router crash."""
    payload = {
        "decision": "fastpath",
        "confidence": 0.9,
        "files": ["foo.py"],
        "reasoning": "Simple task",
    }
    del payload[missing]
    adapter = Mock()
    adapter.invoke.return_value = Completion(
        content=[
            ToolUseContent(
                id="call_1",
                name="classify_task",
                input=payload,
            )
        ],
        stop_reason="tool_use",
        usage=Usage(input_tokens=100, output_tokens=50),
        raw={},
    )
    ledger = CostLedger()
    client = BilledClient(adapter, ledger=ledger)

    result = route_task("ambiguous maintenance request", SkillIndex(), client=client)

    assert result.decision == RoutingDecision.FULLAGENT
    assert result.layer == "fallback"
    assert ledger.structured_output_errors == 1


# ---------------------------------------------------------------------------
# L0 → L1 prefetch-hint recovery (方案一)
#
# L0 decides *that* a task is simple without saying *which* files it touches, so
# FastPath arrived with nothing to inline. Recovering names from the task text
# only works when the text names one; measured on 5 SWE-bench statements, zero
# did, and all 4 such runs declined at 23k-44k tokens against 5.8k for the same
# task when a hint existed. L1 already names files as a by-product of
# classifying, and one L1 call is cheaper than one wasted FastPath call.
# ---------------------------------------------------------------------------


def _fast_skill_index() -> SkillIndex:
    """A skill whose FAST hint makes L0 propose a candidate for L1 confirmation."""
    return SkillIndex([
        Skill(
            name="test",
            description="test skill",
            body="test",
            keywords=("simple",),
            routing_hint=RoutingHint.FAST,
        )
    ])


def _l1_naming(
    files: list[str], decision: str = "fastpath", **overrides: object
) -> Mock:
    client = Mock(spec=BilledClient)
    payload: dict[str, object] = {
        "decision": decision,
        "confidence": 0.9,
        "files": files,
        "reasoning": "Simple task",
        "needs_exploration": False,
        "needs_iteration": False,
        "risk_level": "low",
        # Legacy semantic flags deliberately conflict with the primary
        # decision. L2 must use objective product verification instead of
        # giving these redundant judgments a second veto.
        "needs_execution": True,
        "verification_required": False,
    }
    payload.update(overrides)
    client.invoke.return_value = Completion(
        content=[
            ToolUseContent(
                id="call_1",
                name="classify_task",
                input=payload,
            )
        ],
        stop_reason="tool_use",
        usage=Usage(input_tokens=100, output_tokens=50),
        raw={},
    )
    return client


def test_l0_fastpath_hint_asks_l1_which_files_to_prefetch() -> None:
    client = _l1_naming(["src/thing.py"])
    result = route_task("do something simple", _fast_skill_index(), client=client)

    assert client.invoke.called, "L0 FastPath with no hint must consult L1 for files"
    assert result.prefetch_hint == ("src/thing.py",)
    assert result.l0_triggered is True
    assert result.l0_reason == "L0: Skill routing hint suggests FastPath"


def test_l0_fast_edit_is_not_rejected_by_redundant_semantic_flags() -> None:
    client = _l1_naming(["src/thing.py"])

    result = route_task(
        "Fix the simple formatter regression",
        _fast_skill_index(),
        client=client,
    )

    assert result.decision is RoutingDecision.FASTPATH
    assert result.l2_override is False
    assert result.prefetch_hint == ("src/thing.py",)


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"needs_exploration": True}, "exploration"),
        ({"needs_iteration": True}, "iterative"),
        ({"risk_level": "high"}, "high-impact"),
    ],
)
def test_l2_still_blocks_exploration_iteration_and_high_risk(
    overrides: dict[str, object], reason: str
) -> None:
    client = _l1_naming(["src/thing.py"], **overrides)

    result = route_task(
        "Fix the simple formatter regression",
        _fast_skill_index(),
        client=client,
    )

    assert result.decision is RoutingDecision.FULLAGENT
    assert result.l2_override is True
    assert reason in result.reasoning


def test_recovered_files_never_become_the_condition_3_contract() -> None:
    """`files_hint` is enforced as `diff ⊆ files_hint`.

    A guess placed there turns a decline into a wrong rejection of a correct
    patch that touches a file the classifier failed to name — strictly worse
    than sending no context. The recovered names must stay advisory.
    """
    client = _l1_naming(["src/thing.py"])
    result = route_task("do something simple", _fast_skill_index(), client=client)

    assert result.files_hint == (), "recovered names must not become the contract"


def test_l1_can_route_a_fast_skill_match_to_the_general_agent() -> None:
    """Domain knowledge must not turn an informational request into a patch."""
    client = _l1_naming(["src/thing.py"], decision="fullagent")
    result = route_task("do something simple", _fast_skill_index(), client=client)

    assert result.decision == RoutingDecision.FULLAGENT
    assert result.layer == "l1_l2"


def test_named_file_still_needs_l1_to_distinguish_question_from_edit() -> None:
    client = _l1_naming(["calc.py"], decision="fullagent")
    result = route_task("explain calc.py, simple", _fast_skill_index(), client=client)

    assert client.invoke.called
    assert result.decision == RoutingDecision.FULLAGENT


def test_no_call_is_spent_when_l0_chose_fullagent() -> None:
    """Full Agent explores with tools; it needs no prefetch."""
    index = SkillIndex([
        Skill(
            name="test",
            description="test skill",
            body="test",
            keywords=("simple",),
            routing_hint=RoutingHint.FULL,
        )
    ])
    client = _l1_naming(["src/thing.py"])
    result = route_task("do something simple", index, client=client)

    assert not client.invoke.called
    assert result.decision == RoutingDecision.FULLAGENT


def test_l1_failure_on_fast_skill_falls_back_to_general_agent() -> None:
    client = Mock(spec=BilledClient)
    client.invoke.side_effect = RuntimeError("provider down")

    result = route_task("do something simple", _fast_skill_index(), client=client)

    assert result.decision == RoutingDecision.FULLAGENT
    assert result.layer == "fallback"
    assert result.prefetch_hint == ()
