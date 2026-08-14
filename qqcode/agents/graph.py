"""LangGraph StateGraph for Full Agent and Sub-Agent execution.

The ReAct loop runs as a two-node graph:

    START → call_model ─(tool calls)──► run_tools → call_model → ...
                        └─(finished)──► END

Termination is set inside `call_model` (direct response, explicit finish, stuck,
budget, max_turns) and inside `run_tools` (stuck-on-same-error). The conditional
edge reads `finish_reason`; anything non-empty routes to END.

Sub-agents are compiled as separate, smaller graphs with the same structure but
restricted tools and turn budgets. They run synchronously inside the parent's
`run_tools` node via a `SpawnCallback` closure.
"""

from __future__ import annotations

import operator
import uuid
from typing import Annotated, Any, TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from qqcode.events import AgentEvent, EventCallback, describe_tool_call, emit
from qqcode.models.billing import BilledClient
from qqcode.models.errors import BudgetExhaustedError
from qqcode.models.protocol import (
    Budget,
    ContentBlock,
    ModelTier,
    Msg,
    Phase,
    Role,
    TextContent,
    ToolSpec,
    ToolUseContent,
)
from qqcode.safety.guards import PermissionMode
from qqcode.skills.index import SkillIndex
from qqcode.tools.artifacts import InMemoryArtifactStore
from qqcode.tools.builtins import TOOL_FINISH
from qqcode.tools.executor import CommandConfirmCallback, SpawnCallback, ToolExecutor
from qqcode.tools.registry import ToolRegistry
from qqcode.workspace.protocol import Workspace

# ---------------------------------------------------------------------------
# Graph state
# ---------------------------------------------------------------------------


class AgentState(TypedDict):
    messages: Annotated[list[Msg], operator.add]   # append-only reducer
    turns_used: int
    max_turns: int
    finish_reason: str    # "" = still running
    finish_summary: str
    files_touched: list[str]
    consecutive_empty: int
    last_error_key: str   # first 200 chars of last error, for streak detection
    error_streak: int
    recovery_count: int
    requires_repository_change: bool


# ---------------------------------------------------------------------------
# Node builders (closures capture mutable context)
# ---------------------------------------------------------------------------


def _make_call_model(
    client: BilledClient,
    tools: list[ToolSpec],
    model_tier: ModelTier,
    phase: Phase = "fullagent",
    on_event: EventCallback | None = None,
) -> Any:
    def bounded_messages(messages: list[Msg]) -> list[Msg]:
        if len(messages) <= 14:
            return messages
        start = max(2, len(messages) - 12)
        if start > 2 and messages[start].role is Role.TOOL:
            start -= 1
        return messages[:2] + messages[start:]

    def call_model(state: AgentState) -> dict[str, Any]:
        if state["finish_reason"]:
            return {}
        if state["turns_used"] >= state["max_turns"]:
            emit(on_event, AgentEvent(kind="finish", detail="max_turns"))
            return {"finish_reason": "max_turns"}

        emit(on_event, AgentEvent(kind="turn_start", turn=state["turns_used"] + 1))

        try:
            completion = client.invoke(
                messages=bounded_messages(state["messages"]),
                tools=tools,
                budget=Budget(max_tokens=4096),
                tier=model_tier,
                phase=phase,
            )
        except BudgetExhaustedError:
            return {"finish_reason": "budget"}
        except Exception as exc:
            return {"finish_reason": "error", "finish_summary": f"{type(exc).__name__}: {exc}"}

        if completion.stop_reason == "max_tokens":
            return {
                "messages": [Msg(role=Role.ASSISTANT, content=completion.content)],
                "turns_used": state["turns_used"] + 1,
                "finish_reason": "truncated",
                "finish_summary": "Model response was truncated before completion.",
            }

        assistant_msg = Msg(role=Role.ASSISTANT, content=completion.content)
        tool_calls = [b for b in completion.content if isinstance(b, ToolUseContent)]

        text_blocks = [
            block.text.strip()
            for block in completion.content
            if isinstance(block, TextContent) and block.text.strip()
        ]
        response_text = "\n\n".join(text_blocks)

        # Prose the model emitted alongside its tool calls. This is the closest
        # thing the loop has to visible reasoning, so it is worth surfacing even
        # though the loop itself does not act on it.
        for text in text_blocks:
            emit(
                on_event,
                AgentEvent(
                    kind="assistant_text",
                    turn=state["turns_used"] + 1,
                    detail=text,
                    meta={"final": "true"} if not tool_calls else {},
                ),
            )

        # Explicit finish via finish tool
        for call in tool_calls:
            if call.name == TOOL_FINISH:
                summary = str(call.input.get("summary", ""))
                emit(
                    on_event,
                    AgentEvent(
                        kind="finish",
                        turn=state["turns_used"] + 1,
                        detail=summary,
                        meta={"reason": "explicit"},
                    ),
                )
                return {
                    "messages": [assistant_msg],
                    "turns_used": state["turns_used"] + 1,
                    "finish_reason": (
                        "no_changes"
                        if state["requires_repository_change"] and not state["files_touched"]
                        else "explicit"
                    ),
                    "finish_summary": summary,
                    "consecutive_empty": 0,
                }

        # A text-only completion is a valid final answer. Tools are available,
        # not mandatory: explanations and conversation should finish in one call.
        if not tool_calls:
            if response_text:
                turn = state["turns_used"] + 1
                emit(
                    on_event,
                    AgentEvent(
                        kind="finish",
                        turn=turn,
                        detail="direct_response",
                        meta={"reason": "direct_response"},
                    ),
                )
                return {
                    "messages": [assistant_msg],
                    "turns_used": turn,
                    "consecutive_empty": 0,
                    "finish_reason": (
                        "no_changes" if state["requires_repository_change"] else "direct_response"
                    ),
                    "finish_summary": response_text,
                }

            # Only a genuinely empty completion counts toward stuck detection.
            new_empty = state["consecutive_empty"] + 1
            reason = "stuck" if new_empty >= 2 else ""
            if reason:
                emit(
                    on_event,
                    AgentEvent(
                        kind="finish",
                        turn=state["turns_used"] + 1,
                        detail=reason,
                    ),
                )
            return {
                "messages": [assistant_msg],
                "turns_used": state["turns_used"] + 1,
                "consecutive_empty": new_empty,
                "finish_reason": reason,
            }

        return {
            "messages": [assistant_msg],
            "turns_used": state["turns_used"] + 1,
            "consecutive_empty": 0,
        }

    return call_model


def _make_run_tools(executor: ToolExecutor, on_event: EventCallback | None = None) -> Any:
    def run_tools(state: AgentState) -> dict[str, Any]:
        last_msg = state["messages"][-1]
        tool_calls = [
            b for b in last_msg.content
            if isinstance(b, ToolUseContent) and b.name != TOOL_FINISH
        ]

        results: list[ContentBlock] = []
        last_error_key = state["last_error_key"]
        error_streak = state["error_streak"]
        recovery_count = state["recovery_count"]
        recovery_prompt = False
        finish_reason = ""
        turn = state["turns_used"]

        for call in tool_calls:
            emit(on_event, AgentEvent(
                kind="tool_start",
                turn=turn,
                tool=call.name,
                detail=describe_tool_call(call.name, call.input),
            ))
            result = executor.execute(call)
            results.append(result)
            emit(on_event, AgentEvent(
                kind="tool_end",
                turn=turn,
                tool=call.name,
                detail=describe_tool_call(call.name, call.input),
                is_error=result.is_error,
            ))

            if result.is_error:
                key = (result.content[:200]
                       if isinstance(result.content, str)
                       else str(result.content)[:200])
                if key == last_error_key:
                    error_streak += 1
                    if error_streak >= 3 and recovery_count < 1:
                        recovery_count += 1
                        recovery_prompt = True
                        error_streak = 0
                        last_error_key = ""
                        break
                    if error_streak >= 3:
                        finish_reason = "stuck"
                        break
                else:
                    last_error_key = key
                    error_streak = 1
            else:
                last_error_key = ""
                error_streak = 0

        # Role.TOOL, not Role.USER: the Anthropic adapter folds both to wire role
        # "user", but the OpenAI adapter only emits `{"role": "tool",
        # "tool_call_id": ...}` for Role.TOOL and silently drops
        # ToolResultContent from any other role.
        tool_msg = Msg(role=Role.TOOL, content=list[ContentBlock](results))
        next_messages: list[Msg] = [tool_msg]
        if recovery_prompt:
            next_messages.append(
                Msg(
                    role=Role.USER,
                    content=[TextContent(text=(
                        "The same tool error repeated. Change strategy now; "
                        "use a different tool or inspect a different path."
                    ))],
                )
            )
        files = list(state["files_touched"]) + list(executor.files_touched)
        return {
            "messages": next_messages,
            "files_touched": files,
            "last_error_key": last_error_key,
            "error_streak": error_streak,
            "recovery_count": recovery_count,
            "finish_reason": finish_reason,
        }

    return run_tools


# ---------------------------------------------------------------------------
# Routing
# ---------------------------------------------------------------------------


def _route_after_model(state: AgentState) -> str:
    if state["finish_reason"]:
        return str(END)
    last = state["messages"][-1]
    has_real_tools = any(
        isinstance(b, ToolUseContent) and b.name != TOOL_FINISH
        for b in last.content
    )
    return "run_tools" if has_real_tools else "call_model"


def _route_after_tools(state: AgentState) -> str:
    return str(END) if state["finish_reason"] else "call_model"


# ---------------------------------------------------------------------------
# Graph builder
# ---------------------------------------------------------------------------


def _compile_graph(
    client: BilledClient,
    executor: ToolExecutor,
    tools: list[ToolSpec],
    model_tier: ModelTier,
    phase: Phase = "fullagent",
    on_event: EventCallback | None = None,
) -> Any:
    graph: StateGraph[AgentState] = StateGraph(AgentState)
    graph.add_node("call_model", _make_call_model(client, tools, model_tier, phase, on_event))
    graph.add_node("run_tools", _make_run_tools(executor, on_event))
    graph.add_edge(START, "call_model")
    graph.add_conditional_edges(
        "call_model", _route_after_model,
        {"run_tools": "run_tools", END: END, "call_model": "call_model"},
    )
    graph.add_conditional_edges(
        "run_tools", _route_after_tools,
        {"call_model": "call_model", END: END},
    )
    return graph.compile(checkpointer=MemorySaver())


def build_full_agent_graph(
    client: BilledClient,
    executor: ToolExecutor,
    tools: list[ToolSpec],
    model_tier: ModelTier,
    on_event: EventCallback | None = None,
) -> Any:
    """Compile the Full Agent ReAct graph. Returns a runnable LangGraph graph.

    Args:
        on_event: Progress callback. `None` runs the loop silently, which is what
            batch mode wants; the conversation passes a renderer.
    """
    return _compile_graph(client, executor, tools, model_tier, on_event=on_event)


# ---------------------------------------------------------------------------
# Sub-agent spawn callback
# ---------------------------------------------------------------------------


def make_spawn_callback(
    workspace: Workspace,
    client: BilledClient,
    skill_index: SkillIndex,
    registry: ToolRegistry,
    *,
    permission_mode: PermissionMode = "confirm",
    command_confirm: CommandConfirmCallback | None = None,
    command_env: dict[str, str] | None = None,
) -> SpawnCallback:
    """Return a SpawnCallback that runs sub-agents as nested LangGraph graphs."""
    from qqcode.agents.subagent import get_preset  # avoid circular import at module level

    def spawn(preset_name: str, task: str) -> str:
        try:
            spec = get_preset(preset_name)
        except KeyError:
            return f"Unknown sub-agent preset: {preset_name!r}"

        store = InMemoryArtifactStore()
        sub_executor = ToolExecutor(
            workspace, store, skill_index,
            spawn_callback=None,  # sub-agents cannot spawn further
            permission_mode=permission_mode,
            command_confirm=command_confirm,
            command_env=command_env,
        )

        sub_tools = registry.specs_for(tier="subagent", allowed_tools=spec.allowed_tools)

        # Build system prompt, optionally with pinned skill bodies
        system = spec.system_prompt
        if spec.pinned_skills:
            bodies = []
            for name in spec.pinned_skills:
                skill = skill_index._skills.get(name)  # noqa: SLF001
                if skill:
                    bodies.append(f"## {name}\n{skill.body}")
            if bodies:
                system = system + "\n\n" + "\n\n".join(bodies)

        initial: AgentState = {
            "messages": [
                Msg(role=Role.SYSTEM, content=[TextContent(text=system)], cache_breakpoint=True),
                Msg(role=Role.USER, content=[TextContent(text=task)]),
            ],
            "turns_used": 0,
            "max_turns": spec.max_turns,
            "finish_reason": "",
            "finish_summary": "",
            "files_touched": [],
            "consecutive_empty": 0,
            "last_error_key": "",
            "error_streak": 0,
            "recovery_count": 0,
            "requires_repository_change": False,
        }

        sub_graph = _compile_graph(client, sub_executor, sub_tools, spec.model_tier, phase="subagent")
        config = {"configurable": {"thread_id": str(uuid.uuid4())}}
        final: AgentState = sub_graph.invoke(initial, config=config)

        return (
            final.get("finish_summary")
            or f"({spec.name} completed, reason={final.get('finish_reason')})"
        )

    return spawn
