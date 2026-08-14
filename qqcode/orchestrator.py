"""Orchestrator: route → FastPath → (escalate) Full Agent → finalize.

Single entry point for running a task. Handles all three modes (auto/fast/full)
and wires the three-condition gate for Full Agent.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal, TypedDict

from qqcode.acceptance import AcceptanceHarness, all_passed, filter_acceptance_paths, first_failure
from qqcode.agents.full_agent import FullAgentInput, execute_full_agent
from qqcode.config import Config
from qqcode.events import AgentEvent, EventCallback, emit
from qqcode.memory.trace import TraceRecord, TraceStore
from qqcode.models.billing import BilledClient
from qqcode.models.factory import build_client, uniform_tiers
from qqcode.models.protocol import CostLedger, ModelTier
from qqcode.review import ConfirmCallback, build_review
from qqcode.routing import RoutingDecision, execute_fastpath, route_task
from qqcode.routing.fastpath import FastPathInput, build_escalation_context
from qqcode.safety.guards import PermissionMode
from qqcode.skills.index import SkillIndex
from qqcode.tools.builtins import default_registry
from qqcode.tools.executor import CommandConfirmCallback
from qqcode.verification.project_checks import VerificationResult, verify_project_candidate
from qqcode.workspace.isolation import ArtifactCommandIsolation
from qqcode.workspace.worktree import Seed, WorktreeWorkspace

Mode = Literal["auto", "fast", "full"]
CandidateCallback = Callable[[Path], None]

# Observer for intermediate candidate state: (label, turn, workspace_root).
#
# `on_candidate` fires only where a candidate is terminal, and never at all when
# FastPath escalates — the shadow is discarded on the way out, taking the patch
# with it. A checkpoint instead fires at every point where a shadow still exists
# but might not exist a moment later, so an external recorder can copy the patch
# out before the workspace is deleted, the loop gets stuck, `max_turns` is
# reached, an exception unwinds, or the process is killed.
CheckpointCallback = Callable[[str, int, Path], None]


@dataclass
class RunResult:
    """Outcome of one task run."""

    success: bool
    mode_used: str        # "fastpath" | "fullagent"
    finish_reason: str    # "fastpath_ok" | "direct_response" | "explicit" | failure reasons
    changed_files: frozenset[str]
    reasoning: str
    ledger: CostLedger
    dry_run: bool = False
    error: str | None = None
    turns_used: int = 0
    # True when the agent produced a valid change that the user declined.
    # Distinct from failure: the work was sound, the person did not want it.
    rejected: bool = False
    verification_status: str = "not_run"
    escalated_from_fastpath: bool = False
    command_isolation_verified: bool = False
    standalone_git_verified: bool = False


class _IsolationEvidence(TypedDict):
    command_isolation_verified: bool
    standalone_git_verified: bool


def _workspace_isolation_evidence(
    workspace: WorktreeWorkspace,
    command_isolation: ArtifactCommandIsolation | None,
) -> _IsolationEvidence:
    """Bind a result to the boundary the workspace actually established."""
    return {
        "command_isolation_verified": bool(
            command_isolation is not None and command_isolation.verified
        ),
        "standalone_git_verified": bool(
            command_isolation is not None and workspace.standalone_git
        ),
    }


def run_task(
    task: str,
    repo: Path,
    config: Config,
    *,
    mode: Mode = "auto",
    dry_run: bool = False,
    harness: AcceptanceHarness | None = None,
    provider: str | None = None,
    model: str | None = None,
    reasoning_effort: str | None = None,
    max_turns: int = 30,
    trace_store: TraceStore | None = None,
    confirm: ConfirmCallback | None = None,
    seed: Seed = "head",
    history: str = "",
    on_event: EventCallback | None = None,
    on_candidate: CandidateCallback | None = None,
    on_checkpoint: CheckpointCallback | None = None,
    command_isolation: ArtifactCommandIsolation | None = None,
    permission_mode: PermissionMode = "confirm",
    command_confirm: CommandConfirmCallback | None = None,
    command_env: dict[str, str] | None = None,
    max_validation_repairs: int = 2,
) -> RunResult:
    """Run a task against a repository.

    Args:
        task: Natural-language task description.
        repo: Repository root path.
        config: Loaded from .env via Config.from_env().
        mode: "auto" = intelligent routing; "fast" = FastPath only;
              "full" = Full Agent directly.
        dry_run: Apply changes in shadow workspace but skip finalize.
        harness: Hidden acceptance tests (task author supplies these).
        provider: Override default provider ("anthropic" | "openai").
        model: Pin every tier to this model id. Required when the configuration
            has no default model; QQCode never selects an unconfigured model.
        reasoning_effort: Override the configured reasoning effort for this run.
            Each provider adapter translates it to its own request shape.
        max_turns: Full Agent turn cap.
        trace_store: If provided, one TraceRecord is written per run.
        confirm: Human verdict callback. `None` (the default) means the objective
            conditions decide alone — identical to batch behavior. When supplied,
            a change that passes every objective condition is still only
            finalized if this returns True. Used by the conversational layer,
            where no hidden acceptance test exists.
        seed: Whether each shadow starts from the last commit ("head", default)
            or the live working tree ("worktree"). Conversation needs
            "worktree" so turn N builds on turn N-1's uncommitted output.
        on_candidate: Synchronous observer called with the terminal candidate
            workspace before it is finalized or discarded. Full Agent attempts
            are observed even when they stop without success, which lets an
            external evaluator inspect their actual patch while the shadow
            still exists. Observer time is excluded from persisted trace
            duration.
        on_checkpoint: Synchronous observer called as `(label, turn, root)` at
            every point where a shadow workspace still exists but may not
            survive the next step — after each Full Agent turn, and at the end
            of a FastPath attempt whether or not it succeeded. Lets an external
            recorder preserve candidate patches that `on_candidate` never sees,
            such as an escalated FastPath attempt. Observer time is excluded
            from persisted trace duration.
        command_isolation: Verified OS policy for every model-triggered command.
    """
    t0 = time.monotonic()
    observer_elapsed = 0.0

    def observe_candidate(candidate: Path) -> None:
        nonlocal observer_elapsed
        started = time.monotonic()
        try:
            if on_candidate is not None:
                on_candidate(candidate)
        finally:
            observer_elapsed += time.monotonic() - started

    def observe_checkpoint(label: str, turn: int, root: Path) -> None:
        nonlocal observer_elapsed
        started = time.monotonic()
        try:
            if on_checkpoint is not None:
                on_checkpoint(label, turn, root)
        finally:
            observer_elapsed += time.monotonic() - started

    candidate_observer = observe_candidate if on_candidate is not None else None
    checkpoint_observer = observe_checkpoint if on_checkpoint is not None else None

    def agent_elapsed() -> float:
        return max(0.0, time.monotonic() - t0 - observer_elapsed)

    # An explicit --model beats the configured default: the flag is the more
    # specific signal, and benchmarking depends on being able to override.
    selected_provider = provider or config.default_provider
    effective_model = model
    if effective_model is None and selected_provider == config.default_provider:
        effective_model = config.default_model
    if effective_model is None:
        raise ValueError(
            f"No model is configured for {selected_provider}. "
            "Use /model in the interactive CLI or pass --model."
        )
    effective_effort = reasoning_effort or config.default_reasoning_effort
    tier_models = uniform_tiers(effective_model)
    emit(
        on_event,
        AgentEvent(
            kind="status",
            detail=f"preparing {selected_provider} · {effective_model}",
            meta={"phase": "setup", "provider": selected_provider, "model": effective_model},
        ),
    )
    client, ledger = build_client(
        config,
        provider=provider,
        tier_models=tier_models,
        reasoning_effort=effective_effort,
        on_event=on_event,
    )
    skill_index = SkillIndex.discover(repo)
    acceptance_available = harness is not None and len(harness) > 0

    # Start trace record (filled in as the run progresses)
    record = TraceRecord.from_task(task) if trace_store is not None else None

    # Collect active skill names for the trace
    if record is not None:
        matched = skill_index.match(task=task, paths=())
        record.skills_used = [s.name for s in matched]

    if mode == "full":
        emit(on_event, AgentEvent(kind="status", detail="starting Full Agent", meta={"phase": "fullagent"}))
        if record is not None:
            record.route_layer = "mode_forced"
            record.route_decision = "fullagent"
        result = _run_fullagent(
            task, repo, client, ledger, skill_index, repo,
            harness=harness, dry_run=dry_run, max_turns=max_turns,
            escalation_context="", confirm=confirm, seed=seed,
            history=history, on_event=on_event, on_candidate=candidate_observer,
            on_checkpoint=checkpoint_observer,
            command_isolation=command_isolation,
            permission_mode=permission_mode,
            command_confirm=command_confirm,
            command_env=command_env,
            max_validation_repairs=max_validation_repairs,
        )
        _finalise_trace(record, result, ledger, agent_elapsed(), trace_store)
        return result

    if mode == "fast":
        emit(on_event, AgentEvent(kind="status", detail="starting FastPath", meta={"phase": "fastpath"}))
        if record is not None:
            record.route_layer = "mode_forced"
            record.route_decision = "fastpath"
        fp_result, esc = _try_fastpath(
            task, repo, client, skill_index, (), harness, dry_run, record,
            confirm=confirm, seed=seed, history=history,
            require_verification=True,
            on_event=on_event,
            on_candidate=candidate_observer,
            on_checkpoint=checkpoint_observer,
            command_isolation=command_isolation,
            command_env=command_env,
            permission_mode=permission_mode,
            command_confirm=command_confirm,
        )
        if fp_result is not None:
            _finalise_trace(record, fp_result, ledger, agent_elapsed(), trace_store)
            return fp_result
        blocked = RunResult(
            success=False, mode_used="fastpath", finish_reason="escalation_blocked",
            changed_files=frozenset(), reasoning="", ledger=ledger,
            error=f"FastPath failed and mode=fast prevents escalation. {esc[:300]}",
            verification_status="verification_error" if "verification" in esc.lower() else "not_run",
        )
        _finalise_trace(record, blocked, ledger, agent_elapsed(), trace_store)
        return blocked

    # auto: route → FastPath → (escalate) Full Agent
    emit(on_event, AgentEvent(kind="status", detail="routing · inspecting request", meta={"phase": "routing"}))
    routing = route_task(
        task,
        skill_index,
        client,
        on_event=on_event,
        repo=repo,
        acceptance_available=acceptance_available,
    )

    if record is not None:
        record.route_layer = routing.layer
        record.route_decision = routing.decision
        record.l0_triggered = routing.l0_triggered
        record.l0_reason = (
            routing.l0_reason
            or (routing.reasoning if routing.l0_triggered else "")
        )
        record.l1_decision = routing.l1_decision
        record.l1_confidence = routing.l1_confidence
        record.l2_override = routing.l2_override
        record.l2_reason = routing.reasoning if routing.l2_override else ""
        record.files_hint_count = len(routing.files_hint)
        record.prefetch_hint_count = len(routing.prefetch_hint)

    if routing.decision == RoutingDecision.FASTPATH:
        emit(on_event, AgentEvent(kind="status", detail="starting FastPath", meta={"phase": "fastpath"}))
        fp_result, esc = _try_fastpath(
            task, repo, client, skill_index, routing.files_hint, harness, dry_run, record,
            confirm=confirm, seed=seed, history=history,
            prefetch_hint=routing.prefetch_hint,
            require_verification=True,
            on_event=on_event,
            on_candidate=candidate_observer,
            on_checkpoint=checkpoint_observer,
            command_isolation=command_isolation,
            command_env=command_env,
            permission_mode=permission_mode,
            command_confirm=command_confirm,
        )
        if fp_result is not None:
            _finalise_trace(record, fp_result, ledger, agent_elapsed(), trace_store)
            return fp_result
    else:
        verification_route = "verification" in routing.reasoning.lower()
        emit(
            on_event,
            AgentEvent(
                kind="status",
                detail=(
                    "verification unavailable · starting Full Agent"
                    if verification_route
                    else "starting Full Agent"
                ),
                meta={
                    "phase": "fullagent",
                    "verification": "unavailable" if verification_route else "not_required",
                },
            ),
        )
        esc = ""

    result = _run_fullagent(
        task, repo, client, ledger, skill_index, repo,
        harness=harness, dry_run=dry_run, max_turns=max_turns,
        escalation_context=esc, confirm=confirm, seed=seed,
        history=history, on_event=on_event, on_candidate=candidate_observer,
        on_checkpoint=checkpoint_observer,
        command_isolation=command_isolation,
        permission_mode=permission_mode,
        command_confirm=command_confirm,
        command_env=command_env,
        max_validation_repairs=max_validation_repairs,
    )
    if esc:
        result = replace(result, escalated_from_fastpath=True)
    elif routing.decision is RoutingDecision.FULLAGENT and "verification" in routing.reasoning.lower():
        result = replace(result, verification_status="verification_unavailable")
    _finalise_trace(record, result, ledger, agent_elapsed(), trace_store)
    return result


# --------------------------------------------------------------------------
# Internal helpers
# --------------------------------------------------------------------------


def _accepted_by_user(
    confirm: ConfirmCallback | None,
    *,
    task: str,
    mode_used: str,
    reasoning: str,
    changed_files: frozenset[str],
    source: Path,
    shadow: Path,
) -> bool:
    """Whether the human verdict permits finalizing.

    Returns True when no callback was supplied: batch runs have no one to ask,
    and the objective conditions have already decided. This is what keeps
    `confirm=None` byte-for-byte identical to the pre-conversation behavior.
    """
    if confirm is None:
        return True
    review = build_review(
        task=task,
        mode_used=mode_used,
        reasoning=reasoning,
        changed_files=changed_files,
        source=source,
        shadow=shadow,
    )
    return bool(confirm(review))


def _try_fastpath(
    task: str,
    repo: Path,
    client: BilledClient,
    skill_index: SkillIndex,
    files_hint: tuple[str, ...],
    harness: AcceptanceHarness | None,
    dry_run: bool,
    record: TraceRecord | None = None,
    *,
    confirm: ConfirmCallback | None = None,
    seed: Seed = "head",
    history: str = "",
    prefetch_hint: tuple[str, ...] = (),
    require_verification: bool = False,
    on_event: EventCallback | None = None,
    on_candidate: CandidateCallback | None = None,
    on_checkpoint: CheckpointCallback | None = None,
    command_isolation: ArtifactCommandIsolation | None = None,
    command_env: dict[str, str] | None = None,
    permission_mode: PermissionMode = "confirm",
    command_confirm: CommandConfirmCallback | None = None,
) -> tuple[RunResult | None, str]:
    """Attempt FastPath in a fresh shadow workspace.

    Returns (RunResult, "") on success, (None, escalation_context) on failure.
    """
    ledger = client._ledger  # noqa: SLF001
    if record is not None:
        record.fastpath_attempted = True

    with WorktreeWorkspace(
        repo,
        use_git=True,
        seed=seed,
        command_isolation=command_isolation,
        standalone_git=command_isolation is not None,
    ) as workspace:
        baseline = workspace.snapshot()
        inp = FastPathInput(
            task=task,
            baseline=baseline,
            skill_index=skill_index,
            tool_registry=default_registry(),
            files_hint=files_hint,
            prefetch_hint=prefetch_hint,
            history=history,
        )
        fp = execute_fastpath(inp, workspace, client, harness=harness)
        acceptance_verified = fp.success and harness is not None and len(harness) > 0

        if fp.success and require_verification:
            verification = verify_project_candidate(
                repo,
                workspace,
                fp.changed_files,
                env=command_env,
            )
            if verification.status == "verification_unavailable" and acceptance_verified:
                emit(
                    on_event,
                    AgentEvent(
                        kind="status",
                        detail="hidden acceptance verified and ready for review",
                        meta={"phase": "verification", "status": "verified"},
                    ),
                )
                fp = replace(fp, verification_status="verified")
            elif verification.status not in {"verified", "review_only"}:
                emit(
                    on_event,
                    AgentEvent(
                        kind="status",
                        detail=(
                            "verification failed · escalating to Full Agent"
                            if verification.status == "failed"
                            else "verification unavailable · escalating to Full Agent"
                        ),
                        meta={"phase": "verification", "status": verification.status},
                    ),
                )
                fp = replace(
                    fp,
                    success=False,
                    final_snapshot=None,
                    escalation_reason=(
                        "verification_failed"
                        if verification.status == "failed"
                        else verification.status
                    ),
                    diagnostic=_verification_diagnostic(verification),
                )
            else:
                emit(
                    on_event,
                    AgentEvent(
                        kind="status",
                        detail=(
                            "verified and ready for review"
                            if verification.status == "verified"
                            else "review-only change ready for review"
                        ),
                        meta={"phase": "verification", "status": verification.status},
                    ),
                )
                fp = replace(fp, verification_status=verification.status)
        elif fp.success and confirm is not None and fp.changed_files and all(
            Path(path).suffix.lower() in {".md", ".mdx", ".rst", ".txt", ".adoc"}
            for path in fp.changed_files
        ):
            emit(
                on_event,
                AgentEvent(
                    kind="status",
                    detail="review-only change ready for review",
                    meta={"phase": "verification", "status": "review_only"},
                ),
            )
            fp = replace(fp, verification_status="review_only")

        if record is not None:
            record.fastpath_success = fp.success
            record.fastpath_reason = "ok" if fp.success else fp.escalation_reason

        # Checkpoint before branching on success. An escalating attempt returns
        # immediately below, and this `with` block then deletes the shadow, so
        # this is the only moment its patch can still be preserved.
        if on_checkpoint is not None:
            on_checkpoint(
                "fastpath_ok" if fp.success else "fastpath_escalated",
                0,
                workspace.root,
            )

        if not fp.success:
            return None, build_escalation_context(fp, task)

        if on_candidate is not None:
            on_candidate(workspace.root)

        if not _accepted_by_user(
            confirm,
            task=task,
            mode_used="fastpath",
            reasoning=fp.reasoning,
            changed_files=fp.changed_files,
            source=repo,
            shadow=workspace.root,
        ):
            return RunResult(
                success=False, mode_used="fastpath", finish_reason="rejected",
                changed_files=fp.changed_files, reasoning=fp.reasoning,
                ledger=ledger, dry_run=dry_run, rejected=True,
                verification_status=fp.verification_status,
                **_workspace_isolation_evidence(workspace, command_isolation),
            ), ""

        if not dry_run:
            workspace.finalize(repo)
        return RunResult(
            success=True, mode_used="fastpath", finish_reason="fastpath_ok",
            changed_files=fp.changed_files, reasoning=fp.reasoning,
            ledger=ledger, dry_run=dry_run,
            verification_status=fp.verification_status,
            **_workspace_isolation_evidence(workspace, command_isolation),
        ), ""


def _verification_diagnostic(result: VerificationResult) -> dict[str, str]:
    """Render bounded, secret-free check diagnostics for Full Agent context."""
    diagnostic: dict[str, str] = {"verification_status": result.status}
    if result.diagnostic:
        diagnostic["error"] = result.diagnostic[:800]
    for check in result.checks:
        argv = re.sub(
            r"(?i)(api[_ -]?key|token|secret|password|credential)(\s*[:=]\s*)[^\s,;]+",
            r"\1=<redacted>",
            " ".join(check.argv),
        )
        diagnostic[f"check:{check.name}"] = (
            f"argv={argv}; exit_code={check.exit_code}; "
            f"timed_out={check.timed_out}; stdout={check.stdout}; stderr={check.stderr}"
        )[:3000]
    return diagnostic


def _finalise_trace(
    record: TraceRecord | None,
    result: RunResult,
    ledger: CostLedger,
    elapsed: float,
    store: TraceStore | None,
) -> None:
    """Fill final fields into the trace record and persist it."""
    if record is None or store is None:
        return
    record.final_success = result.success
    record.mode_used = result.mode_used
    record.finish_reason = result.finish_reason
    record.turns_used = result.turns_used
    # Error text takes precedence; on success this holds the agent's closing summary.
    record.finish_summary = result.error or result.reasoning
    record.duration_ms = int(elapsed * 1000)
    s = ledger.summary()
    by_phase = s.get("by_phase", {})
    record.tokens_routing = by_phase.get("routing", 0)
    record.tokens_fastpath = by_phase.get("fastpath", 0)
    record.tokens_fullagent = by_phase.get("fullagent", 0)
    record.tokens_subagent = by_phase.get("subagent", 0)
    record.tokens_total = s.get("automatic_total", 0)
    record.model_calls = s.get("calls", 0)
    record.retried_calls = s.get("retried_calls", 0)
    record.structured_output_errors = s.get("structured_output_errors", 0)
    store.write(record)


def _run_fullagent(
    task: str,
    repo: Path,
    client: BilledClient,
    ledger: CostLedger,
    skill_index: SkillIndex,
    target: Path,
    *,
    harness: AcceptanceHarness | None,
    dry_run: bool,
    max_turns: int,
    escalation_context: str,
    confirm: ConfirmCallback | None = None,
    seed: Seed = "head",
    history: str = "",
    on_event: EventCallback | None = None,
    on_candidate: CandidateCallback | None = None,
    on_checkpoint: CheckpointCallback | None = None,
    command_isolation: ArtifactCommandIsolation | None = None,
    permission_mode: PermissionMode = "confirm",
    command_confirm: CommandConfirmCallback | None = None,
    command_env: dict[str, str] | None = None,
    max_validation_repairs: int = 2,
) -> RunResult:
    with WorktreeWorkspace(
        repo,
        use_git=True,
        seed=seed,
        command_isolation=command_isolation,
        standalone_git=command_isolation is not None,
    ) as workspace:
        baseline = workspace.snapshot()

        # Checkpoint at turn boundaries by observing the event the loop already
        # emits. Turn N's tool calls have all run by the time turn N+1 starts,
        # so the patch captured here is that turn's completed work. Deriving the
        # boundary from events keeps the agent loop unaware of persistence.
        observed_event = on_event
        if on_checkpoint is not None:
            last_turn = 0

            def observed_event(event: Any) -> None:  # noqa: F811
                nonlocal last_turn
                if on_event is not None:
                    on_event(event)
                kind = getattr(event, "kind", "")
                turn = int(getattr(event, "turn", 0) or 0)
                if kind == "turn_start" and turn > 1:
                    on_checkpoint(f"turn-{turn - 1}", turn - 1, workspace.root)
                    last_turn = turn - 1
                elif kind == "finish" and turn > last_turn:
                    on_checkpoint(f"turn-{turn}", turn, workspace.root)
                    last_turn = turn

        total_turns = 0
        current_context = escalation_context
        fa = None
        for attempt in range(max(0, max_validation_repairs) + 1):
            inp = FullAgentInput(
                task=task,
                baseline=baseline,
                skill_index=skill_index,
                tool_registry=default_registry(),
                escalation_context=current_context,
                max_turns=max_turns,
                model_tier=ModelTier.BALANCED,
                history=history,
                on_event=observed_event,
                permission_mode=permission_mode,
                command_confirm=command_confirm,
                command_env=command_env,
                requires_repository_change=harness is not None and len(harness) > 0,
            )
            try:
                fa = execute_full_agent(inp, workspace, client)
            except BaseException:
                if on_checkpoint is not None:
                    on_checkpoint("fullagent_aborted", 0, workspace.root)
                raise
            total_turns += fa.turns_used
            if on_checkpoint is not None:
                on_checkpoint(f"fullagent_{fa.finish_reason}", fa.turns_used, workspace.root)
            if on_candidate is not None:
                on_candidate(workspace.root)
            if not fa.success:
                if (
                    fa.finish_reason == "no_changes"
                    and attempt > 0
                    and harness is not None
                    and len(harness) > 0
                ):
                    acc = harness.run(workspace.root)
                    fail = first_failure(acc)
                    return RunResult(
                        success=False, mode_used="fullagent", finish_reason="acceptance_failed",
                        changed_files=filter_acceptance_paths(fa.changed_files),
                        reasoning=fa.reasoning, ledger=ledger,
                        error=str(fail.diagnostic()) if fail else "acceptance failed",
                        turns_used=total_turns,
                        **_workspace_isolation_evidence(workspace, command_isolation),
                    )
                return RunResult(
                    success=False, mode_used="fullagent", finish_reason=fa.finish_reason,
                    changed_files=fa.changed_files, reasoning=fa.reasoning,
                    ledger=ledger, error=fa.error, turns_used=total_turns,
                    **_workspace_isolation_evidence(workspace, command_isolation),
                )

            changed = filter_acceptance_paths(fa.changed_files)
            if harness is not None and len(harness) > 0:
                acc = harness.run(workspace.root)
                if not all_passed(acc):
                    fail = first_failure(acc)
                    diagnostic = str(fail.diagnostic()) if fail else "acceptance failed"
                    if attempt < max(0, max_validation_repairs):
                        current_context = (
                            "Validation failed in the previous attempt. Inspect the current "
                            "workspace and repair the implementation. "
                            f"Diagnostic: {diagnostic[:3000]}"
                        )
                        continue
                    return RunResult(
                        success=False, mode_used="fullagent", finish_reason="acceptance_failed",
                        changed_files=changed, reasoning=fa.reasoning, ledger=ledger,
                        error=diagnostic, turns_used=total_turns,
                        **_workspace_isolation_evidence(workspace, command_isolation),
                    )
            break

        assert fa is not None

        # A direct answer with no repository changes has nothing to review or
        # finalize. Hidden acceptance, when supplied, has already run above.
        if fa.finish_reason == "direct_response" and not changed:
            return RunResult(
                success=True,
                mode_used="fullagent",
                finish_reason=fa.finish_reason,
                changed_files=changed,
                reasoning=fa.reasoning,
                ledger=ledger,
                dry_run=dry_run,
                turns_used=fa.turns_used,
                **_workspace_isolation_evidence(workspace, command_isolation),
            )

        if not _accepted_by_user(
            confirm,
            task=task,
            mode_used="fullagent",
            reasoning=fa.reasoning,
            changed_files=changed,
            source=repo,
            shadow=workspace.root,
        ):
            return RunResult(
                success=False, mode_used="fullagent", finish_reason="rejected",
                changed_files=changed, reasoning=fa.reasoning, ledger=ledger,
                dry_run=dry_run, turns_used=fa.turns_used, rejected=True,
                **_workspace_isolation_evidence(workspace, command_isolation),
            )

        if not dry_run:
            workspace.finalize(target)

        return RunResult(
            success=True, mode_used="fullagent", finish_reason=fa.finish_reason,
            changed_files=changed, reasoning=fa.reasoning,
            ledger=ledger, dry_run=dry_run, turns_used=fa.turns_used,
            **_workspace_isolation_evidence(workspace, command_isolation),
        )
