"""Deterministic offline model adapter for paired-experiment calibration.

This adapter has no SDK client and no network code.  It only accepts tasks that
carry an explicit ``QQCODE_FAKE_TASK=`` JSON marker, which keeps ``provider=fake``
from silently pretending to handle ordinary product requests.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, Literal

from qqcode.models.protocol import (
    Budget,
    Completion,
    ModelTier,
    Msg,
    OutputSpec,
    TextContent,
    ToolResultContent,
    ToolSpec,
    ToolUseContent,
    Usage,
)

FAKE_TASK_PREFIX = "QQCODE_FAKE_TASK="
_SCENARIOS = frozenset({"fastpath", "direct_full", "check_fail"})
_DIRECTIVE_FIELDS = frozenset(
    {"scenario", "path", "old_string", "new_string", "fastpath_new_string"}
)


@dataclass(frozen=True)
class FakeTask:
    """One deliberately scripted local edit used by calibration tests."""

    scenario: Literal["fastpath", "direct_full", "check_fail"]
    path: str
    old_string: str
    new_string: str
    fastpath_new_string: str


def _parse_task(messages: list[Msg]) -> FakeTask:
    decoder = json.JSONDecoder()
    for message in messages:
        for block in message.content:
            if not isinstance(block, TextContent):
                continue
            marker = block.text.find(FAKE_TASK_PREFIX)
            if marker < 0:
                continue
            payload = block.text[marker + len(FAKE_TASK_PREFIX):].lstrip()
            try:
                raw, _ = decoder.raw_decode(payload)
            except json.JSONDecodeError as exc:
                raise ValueError(f"invalid fake task marker JSON: {exc}") from exc
            return _validate_task(raw)
    raise ValueError(
        f"fake provider requires an explicit {FAKE_TASK_PREFIX!r} fake task marker"
    )


def _validate_task(raw: Any) -> FakeTask:
    if not isinstance(raw, dict):
        raise ValueError("fake task marker must contain a JSON object")
    unsupported = sorted(set(raw) - _DIRECTIVE_FIELDS)
    missing = sorted(_DIRECTIVE_FIELDS - set(raw))
    if unsupported or missing:
        raise ValueError(
            f"invalid fake task fields: missing={missing}, unsupported={unsupported}"
        )

    scenario = raw["scenario"]
    path = raw["path"]
    old_string = raw["old_string"]
    new_string = raw["new_string"]
    fastpath_new_string = raw["fastpath_new_string"]
    if scenario not in _SCENARIOS:
        raise ValueError(f"unknown fake scenario: {scenario!r}")
    if not all(
        isinstance(value, str)
        for value in (path, old_string, new_string, fastpath_new_string)
    ):
        raise ValueError("fake path and replacement strings must be strings")
    candidate = PurePosixPath(path)
    if not path or candidate.is_absolute() or ".." in candidate.parts:
        raise ValueError(f"unsafe fake task path: {path!r}")
    if not old_string:
        raise ValueError("fake old_string must be non-empty")
    return FakeTask(
        scenario=scenario,
        path=path,
        old_string=old_string,
        new_string=new_string,
        fastpath_new_string=fastpath_new_string,
    )


class FakeAdapter:
    """ModelClient implementation that deterministically scripts three paths."""

    def __init__(self, *, tier_models: dict[ModelTier, str] | None = None) -> None:
        defaults: dict[ModelTier, str] = dict.fromkeys(ModelTier, "fake-model")
        self._tier_models: dict[ModelTier, str] = dict(tier_models or defaults)
        self._next_id = 1

    def model_for(self, tier: ModelTier) -> str:
        return self._tier_models[tier]

    def invoke(
        self,
        messages: list[Msg],
        tools: list[ToolSpec] | None = None,
        output_spec: OutputSpec | None = None,
        budget: Budget | None = None,
        temperature: float = 0.0,
        *,
        tier: ModelTier = ModelTier.BALANCED,
        **kwargs: Any,
    ) -> Completion:
        del budget, temperature, tier, kwargs
        if output_spec is not None and tools:
            raise ValueError("Structured output cannot be combined with real tools")

        task = _parse_task(messages)
        if output_spec is not None:
            payload = self._structured_payload(output_spec.tool_name, task)
            return self._tool_completion(output_spec.tool_name, payload)

        if not tools:
            raise ValueError("fake provider requires tools or an output specification")
        names = {tool.name for tool in tools}
        tool_results = [
            block
            for message in messages
            for block in message.content
            if isinstance(block, ToolResultContent)
        ]
        if tool_results and not tool_results[-1].is_error:
            if "finish" not in names:
                raise ValueError("fake provider requires the finish tool")
            return self._tool_completion(
                "finish",
                {"summary": "deterministic fake edit complete", "files_changed": [task.path]},
            )

        if "edit_file" not in names:
            raise ValueError("fake provider requires the edit_file tool")
        return self._tool_completion(
            "edit_file",
            {
                "path": task.path,
                "old_string": task.old_string,
                "new_string": task.new_string,
            },
        )

    @staticmethod
    def _structured_payload(tool_name: str, task: FakeTask) -> dict[str, Any]:
        if tool_name == "classify_task":
            decision = "fullagent" if task.scenario == "direct_full" else "fastpath"
            return {
                "decision": decision,
                "confidence": 0.99,
                "files": [task.path],
                "reasoning": f"deterministic fake scenario: {task.scenario}",
                "needs_exploration": False,
                "needs_execution": False,
                "needs_iteration": False,
                "risk_level": "low",
                "verification_required": True,
            }
        if tool_name == "submit_patch":
            operations: list[dict[str, str]] = []
            if task.scenario in {"fastpath", "check_fail"}:
                operations.append(
                    {
                        "op": "replace_exact",
                        "path": task.path,
                        "old_string": task.old_string,
                        "new_string": task.fastpath_new_string,
                    }
                )
            return {
                "reasoning": (
                    "deterministic fake FastPath candidate"
                    if operations
                    else "deterministic fake FastPath decline"
                ),
                "operations": operations,
            }
        raise ValueError(f"unsupported fake structured output: {tool_name!r}")

    def _tool_completion(self, name: str, payload: dict[str, Any]) -> Completion:
        call_id = f"fake_{self._next_id}"
        self._next_id += 1
        return Completion(
            content=[ToolUseContent(id=call_id, name=name, input=payload)],
            stop_reason="tool_use",
            usage=Usage(input_tokens=10, output_tokens=5),
            raw={"provider": "fake", "call_id": call_id},
        )
