"""M3 Routing: three-layer intelligent task classification.

L0 (Static Features) → L1 (Cheap Classifier) → L2 (Hard Gate)

L0: Zero-cost heuristics (file count, task length, keywords).
L1: Single cheap model call with structured output.
L2: Deterministic code gates (no model judgment).

Output: FastPath or FullAgent decision + file hints for shadow workspace.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path

from qqcode.events import AgentEvent, EventCallback, emit
from qqcode.models.billing import BilledClient
from qqcode.models.protocol import (
    Budget,
    ModelTier,
    Msg,
    OutputSpec,
    Role,
    TextContent,
    ToolUseContent,
)
from qqcode.skills import RoutingHint, SkillIndex
from qqcode.verification.project_checks import (
    ProjectCheckConfigError,
    load_project_checks,
    verification_capability,
)


class RoutingDecision(StrEnum):
    """Routing outcome."""

    FASTPATH = "fastpath"
    FULLAGENT = "fullagent"


@dataclass(frozen=True)
class RoutingResult:
    """Classification result with file hints."""

    decision: RoutingDecision
    confidence: float  # 0.0-1.0 from L1, or 1.0 from L0/L2
    files_hint: tuple[str, ...]  # Expected touched files
    # Files to inline into the FastPath prompt, and nothing more. `files_hint`
    # doubles as condition 3's contract (`diff ⊆ files_hint`), so a guess placed
    # there turns a decline into a wrong rejection of a correct patch. This field
    # carries a guess safely: advisory for prefetch, never enforced.
    prefetch_hint: tuple[str, ...] = ()
    reasoning: str = ""  # L1 explanation or L0/L2 rule trigger
    # Trace metadata — which layer decided and what the raw L1 said.
    layer: str = ""             # "l0" | "l1_l2" | "fallback"
    l0_triggered: bool = False
    l0_reason: str = ""
    l1_decision: str = ""       # Raw L1 verdict; may coexist with an L0 hint
    l1_confidence: float = 0.0  # Raw L1 confidence when L1 was consulted
    l2_override: bool = False   # True when L2 overruled L1
    needs_exploration: bool = False
    # Deprecated decision inputs retained for compatibility and trace replay.
    # L2 does not trust either field as a safety boundary.
    needs_execution: bool = False
    needs_iteration: bool = False
    risk_level: str = "unknown"
    verification_required: bool = False


# L0 static thresholds — defaults; override via RoutingThresholds for replay.
MAX_FASTPATH_TASK_LENGTH = 900  # chars
MAX_FASTPATH_FILES = 3
FULLMUST_KEYWORDS = frozenset({
    "refactor",
    "architecture",
    "migrate",
    "redesign",
    "investigate",
    "debug complex",
    "multiple modules",
})

FULLMUST_PHRASES = (
    "重构", "根因", "调查", "性能优化", "依赖升级", "迁移", "跨模块", "多轮", "迭代",
    "root cause", "performance optimization", "optimize performance", "dependency upgrade",
    "cross-module", "multiple modules", "until tests pass", "run tests and fix",
)
_FULLMUST_PATTERNS = (
    re.compile(r"\brefactor(?:ing)?\b"),
    re.compile(r"\broot[- ]cause\b|\binvestigat(?:e|ion|ing)\b"),
    re.compile(r"\bperformance\b.*\b(?:optim|tuning|improv)"),
    re.compile(r"\b(?:upgrade|update)\b.*\bdependenc"),
    re.compile(r"\bdependenc\w*\b.*\b(?:upgrade|update)"),
    re.compile(r"\b(?:migrat|redesign|rearchitect)\w*\b"),
    re.compile(r"\b(?:cross|multiple|several)\s+(?:module|component|package)"),
    re.compile(r"\b(?:until|iterat(?:e|ion|ive)|multi[- ]round)\b"),
)


@dataclass(frozen=True)
class RoutingThresholds:
    """Calibration knobs for the routing pipeline.

    Thread through route_task() to simulate different settings without
    changing production defaults. Default values mirror the module constants
    so production behaviour is unchanged when this object is not supplied.
    """

    confidence: float = 0.7        # τ — L2 escalates when L1 conf < this
    max_task_length: int = 900     # L — L0 escalates when task longer than this
    max_files: int = 3             # K — L2 escalates when files_hint > this


DEFAULT_THRESHOLDS = RoutingThresholds()


L1_CLASSIFIER_SPEC = OutputSpec(
    tool_name="classify_task",
    schema={
        "type": "object",
        "required": ["decision", "confidence", "files", "reasoning"],
        "properties": {
            "decision": {
                "type": "string",
                "enum": ["fastpath", "fullagent"],
                "description": "Execution path selected from the task shape",
            },
            "confidence": {
                "type": "number",
                "minimum": 0.0,
                "maximum": 1.0,
                "description": "Confidence in decision",
            },
            "files": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "Best estimate of 1-3 relative paths for FastPath; empty for FullAgent"
                ),
            },
            "reasoning": {
                "type": "string",
                "description": "Why this routing decision",
            },
            "needs_exploration": {
                "type": "boolean",
                "description": (
                    "True only when locating the patch requires broad repository exploration "
                    "beyond three prefetched files"
                ),
            },
            "needs_iteration": {
                "type": "boolean",
                "description": (
                    "True only when the solution requires patch-feedback cycles; deterministic "
                    "verification after one patch does not count"
                ),
            },
            "risk_level": {
                "type": "string",
                "enum": ["low", "medium", "high"],
                "description": (
                    "High only for security, authentication, destructive data, migration, "
                    "or similarly broad-impact changes"
                ),
            },
        },
    },
)


def route_task(
    task: str,
    skill_index: SkillIndex,
    client: BilledClient | None = None,
    thresholds: RoutingThresholds | None = None,
    on_event: EventCallback | None = None,
    *,
    repo: Path | None = None,
    acceptance_available: bool = False,
) -> RoutingResult:
    """Route task through L0 → L1 → L2 pipeline.

    Args:
        task: User's task description.
        skill_index: Skills for routing hint extraction.
        client: Billed model client for L1 confirmation (if None, an unknown
            FastPath candidate falls back to the general Full Agent).
        thresholds: Calibration overrides; defaults to DEFAULT_THRESHOLDS.
        acceptance_available: A trusted external acceptance harness will run on
            the actual candidate, so missing project-local checks need not block
            FastPath before candidate generation.

    Returns:
        RoutingResult with decision, file hints, and trace metadata.
    """
    t = thresholds or DEFAULT_THRESHOLDS

    # L0: Static features
    l0_result = _l0_classify(task, skill_index, t)
    if l0_result:
        return _repo_gate(
            _add_prefetch_hint(l0_result, task, client, t, on_event=on_event),
            repo,
            acceptance_available=acceptance_available,
        )

    # L1: Cheap classifier (requires client)
    if client:
        l1_result = _l1_classify(task, client, on_event=on_event)
        if l1_result:
            # L2: Hard gate on L1 output
            return _repo_gate(
                _l2_gate(l1_result, t),
                repo,
                acceptance_available=acceptance_available,
            )

    # FastPath can only return a repository patch. When classification is
    # unavailable, preserve general Agent behavior rather than forcing an
    # unknown request through a narrower protocol.
    return RoutingResult(
        decision=RoutingDecision.FULLAGENT,
        confidence=0.5,
        files_hint=(),
        reasoning="L1 unavailable, defaulting to the general agent",
        layer="fallback",
    )


def _l0_classify(
    task: str, skill_index: SkillIndex, thresholds: RoutingThresholds
) -> RoutingResult | None:
    """L0: Zero-cost static classification.

    Returns routing decision if confident, None if evidence insufficient.
    """
    # Force FullAgent for complex keywords
    task_lower = task.lower()
    if (
        any(kw in task_lower for kw in FULLMUST_KEYWORDS)
        or any(phrase in task_lower for phrase in FULLMUST_PHRASES)
        or any(pattern.search(task_lower) for pattern in _FULLMUST_PATTERNS)
    ):
        return RoutingResult(
            decision=RoutingDecision.FULLAGENT,
            confidence=1.0,
            files_hint=(),
            reasoning="L0: Complex keyword detected",
            layer="l0",
            l0_triggered=True,
            l0_reason="L0: Complex keyword detected",
        )

    # Force FullAgent if task is too long
    if len(task) > thresholds.max_task_length:
        return RoutingResult(
            decision=RoutingDecision.FULLAGENT,
            confidence=1.0,
            files_hint=(),
            reasoning=f"L0: Task length {len(task)} exceeds FastPath budget",
            layer="l0",
            l0_triggered=True,
            l0_reason=f"L0: Task length {len(task)} exceeds FastPath budget",
        )

    # Skill routing hint
    matched_skills = skill_index.match(task=task, paths=())
    hint = skill_index.routing_hint(matched_skills)
    if hint == RoutingHint.FULL:
        return RoutingResult(
            decision=RoutingDecision.FULLAGENT,
            confidence=1.0,
            files_hint=(),
            reasoning="L0: Skill routing hint demands FullAgent",
            layer="l0",
            l0_triggered=True,
            l0_reason="L0: Skill routing hint demands FullAgent",
        )
    if hint == RoutingHint.FAST:
        return RoutingResult(
            decision=RoutingDecision.FASTPATH,
            confidence=0.85,
            files_hint=(),
            reasoning="L0: Skill routing hint suggests FastPath",
            layer="l0",
            l0_triggered=True,
            l0_reason="L0: Skill routing hint suggests FastPath",
        )

    # Insufficient evidence → proceed to L1
    return None


def _add_prefetch_hint(
    l0_result: RoutingResult,
    task: str,
    client: BilledClient | None,
    thresholds: RoutingThresholds,
    *,
    on_event: EventCallback | None = None,
) -> RoutingResult:
    """Require L1 to confirm an L0 FastPath hint and recover file context.

    A matching skill says the domain may be cheap enough for FastPath; it does
    not prove that the user asked for a repository change. A question such as
    "what is pytest?" can match the pytest skill but must still reach the
    general agent for a direct answer. L1 therefore owns the final verdict.

    When L1 confirms FastPath, its file names remain advisory. The skill hint,
    not the classifier's repository knowledge, created this branch, so turning
    guessed names into condition 3's hard diff contract would reject valid
    patches that touch a different file.

    If L1 is unavailable, the general agent is the safe fallback because it can
    both answer in text and use repository tools; FastPath can only emit patches.
    """
    if l0_result.decision is not RoutingDecision.FASTPATH:
        return l0_result
    if client is None:
        return RoutingResult(
            decision=RoutingDecision.FULLAGENT,
            confidence=0.5,
            files_hint=(),
            reasoning="L1 unavailable, defaulting to the general agent",
            layer="fallback",
            l0_triggered=True,
            l0_reason=l0_result.reasoning,
        )

    l1_result = _l1_classify(task, client, on_event=on_event)
    if l1_result is None:
        return RoutingResult(
            decision=RoutingDecision.FULLAGENT,
            confidence=0.5,
            files_hint=(),
            reasoning="L1 unavailable, defaulting to the general agent",
            layer="fallback",
            l0_triggered=True,
            l0_reason=l0_result.reasoning,
        )

    gated = _l2_gate(l1_result, thresholds, allow_missing_files=True)
    if gated.decision is RoutingDecision.FULLAGENT:
        return replace(
            gated,
            l0_triggered=True,
            l0_reason=l0_result.reasoning,
        )

    return replace(
        gated,
        files_hint=(),
        prefetch_hint=gated.files_hint,
        l0_triggered=True,
        l0_reason=l0_result.reasoning,
    )


def _l1_classify(
    task: str,
    client: BilledClient,
    *,
    on_event: EventCallback | None = None,
) -> RoutingResult | None:
    """L1: Cheap model call with structured output.

    Returns classification or None on error. The returned RoutingResult carries
    l1_decision and l1_confidence so replay can re-apply L2 without another call.
    """
    system = """You route a request between two internal execution paths.

FastPath fits an explicit, bounded repository change that is likely solvable in one
patch attempt across 1-3 files. It receives the request plus up to three prefetched
repository files, can edit code, and supports deterministic post-patch verification.
Give your best estimate of the relevant relative file paths. Unknown exact file names alone
do not require FullAgent when the behavior and likely change are otherwise localized.
Do not include test files unless the request explicitly asks to add or modify tests.
Set needs_exploration only for broad pre-patch discovery, needs_iteration only for required
patch-feedback cycles, and risk_level=high only for genuinely high-impact changes.

FullAgent fits a direct text response, a conversational or informational request, a broad or
high-risk change, or work whose solution must first be discovered through wide repository
exploration, runtime/command investigation, or iterative patch-and-feedback cycles.

Do not choose FullAgent merely because code must be edited, tests should run after the patch,
or a small amount of prefetched repository context is useful.

Output ONLY the classify_task tool call."""

    messages = [
        Msg(role=Role.SYSTEM, content=[TextContent(text=system)]),
        Msg(role=Role.USER, content=[TextContent(text=f"User request: {task}")]),
    ]

    emit(
        on_event,
        AgentEvent(
            kind="status",
            detail="routing · waiting for L1 classifier",
            meta={"phase": "routing"},
        ),
    )
    try:
        completion = client.invoke(
            messages=messages,
            output_spec=L1_CLASSIFIER_SPEC,
            budget=Budget(max_tokens=512),
            tier=ModelTier.FAST,
            phase="routing",
        )
    except Exception as exc:
        emit(
            on_event,
            AgentEvent(
                kind="status",
                detail="routing unavailable · continuing with Full Agent",
                meta={"level": "error", "phase": "routing", "error": type(exc).__name__},
            ),
        )
        return None

    # Extract classification
    for block in completion.content:
        if isinstance(block, ToolUseContent) and block.name == "classify_task":
            try:
                data = block.input
                raw_decision = data["decision"]
                raw_conf = float(data["confidence"])
                files = data.get("files", [])
                if (
                    not isinstance(raw_decision, str)
                    or not isinstance(files, list)
                    or not all(isinstance(path, str) and path for path in files)
                    or not 0.0 <= raw_conf <= 1.0
                ):
                    return None
                decision = RoutingDecision(raw_decision)
                return RoutingResult(
                    decision=decision,
                    confidence=raw_conf,
                    files_hint=tuple(files),
                    reasoning=str(data.get("reasoning", "")),
                    layer="l1_l2",
                    l1_decision=raw_decision,
                    l1_confidence=raw_conf,
                    needs_exploration=bool(data.get("needs_exploration", False)),
                    needs_execution=bool(data.get("needs_execution", False)),
                    needs_iteration=bool(data.get("needs_iteration", False)),
                    risk_level=str(data.get("risk_level", "unknown")),
                    verification_required=bool(data.get("verification_required", False)),
                )
            except (KeyError, TypeError, ValueError):
                return None

    return None


def _l2_gate(
    l1_result: RoutingResult,
    thresholds: RoutingThresholds,
    *,
    allow_missing_files: bool = False,
) -> RoutingResult:
    """L2: Deterministic hard gate on L1 classification.

    Rules:
    - If L1 says FastPath but files > thresholds.max_files → override to FullAgent
    - If L1 confidence < thresholds.confidence → override to FullAgent
    - Otherwise: accept L1 decision
    """
    if l1_result.decision == RoutingDecision.FASTPATH:
        if not l1_result.files_hint and not allow_missing_files:
            return replace(
                l1_result,
                decision=RoutingDecision.FULLAGENT,
                confidence=1.0,
                reasoning="L2: FastPath requires explicit target files",
                l2_override=True,
            )
        if l1_result.needs_exploration:
            return replace(
                l1_result,
                decision=RoutingDecision.FULLAGENT,
                confidence=1.0,
                reasoning="L2: task requires broad pre-patch repository exploration",
                l2_override=True,
            )
        if l1_result.needs_iteration:
            return replace(
                l1_result,
                decision=RoutingDecision.FULLAGENT,
                confidence=1.0,
                reasoning="L2: task requires iterative patch-feedback cycles",
                l2_override=True,
            )
        if l1_result.risk_level == "high":
            return replace(
                l1_result,
                decision=RoutingDecision.FULLAGENT,
                confidence=1.0,
                reasoning="L2: task has high-impact change risk",
                l2_override=True,
            )
        if len(l1_result.files_hint) > thresholds.max_files:
            return RoutingResult(
                decision=RoutingDecision.FULLAGENT,
                confidence=1.0,
                files_hint=l1_result.files_hint,
                reasoning=f"L2: {len(l1_result.files_hint)} files exceed FastPath limit",
                layer="l1_l2",
                l1_decision=l1_result.l1_decision,
                l1_confidence=l1_result.l1_confidence,
                l2_override=True,
            )
        if l1_result.confidence < thresholds.confidence:
            return RoutingResult(
                decision=RoutingDecision.FULLAGENT,
                confidence=1.0,
                files_hint=l1_result.files_hint,
                reasoning=f"L2: Low confidence {l1_result.confidence:.2f}, escalating to FullAgent",
                layer="l1_l2",
                l1_decision=l1_result.l1_decision,
                l1_confidence=l1_result.l1_confidence,
                l2_override=True,
            )

    return l1_result


def _repo_gate(
    result: RoutingResult,
    repo: Path | None,
    *,
    acceptance_available: bool = False,
) -> RoutingResult:
    """Require an applicable deterministic check before automatic FastPath."""
    if repo is None or result.decision is not RoutingDecision.FASTPATH:
        return result
    if acceptance_available:
        return result
    paths = result.files_hint or result.prefetch_hint
    capability = verification_capability(repo, frozenset(paths))
    if capability in {"checks", "review_only"}:
        return result
    if not paths:
        try:
            if load_project_checks(repo):
                # L0-approved locator routes may not know the file until the
                # FastPath prompt is built. The post-patch gate checks the real
                # diff against these commands, so allowing discovery here does
                # not make an inapplicable command count as verification.
                return result
        except ProjectCheckConfigError:
            capability = "verification_error"
    return replace(
        result,
        decision=RoutingDecision.FULLAGENT,
        confidence=1.0,
        reasoning=f"L2: reliable verification unavailable ({capability})",
        l2_override=True,
    )
