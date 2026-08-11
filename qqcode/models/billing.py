"""Billing wrapper: retry layer + ledger tracking.

The唯一计费入口. Every provider call — routing classifier, FastPath attempts,
retries, Full Agent, sub-agents — goes through `BilledClient.invoke`, which
records usage into the shared `CostLedger` before returning. Nothing bypasses it.

Retry logic wraps the adapter: transient 429/5xx errors are retried with
exponential backoff; non-retryable failures propagate immediately. Each retry's
tokens still count — a request that succeeds on the third attempt bills for all
three, not just the successful one.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from qqcode.events import AgentEvent, EventCallback, emit
from qqcode.models.errors import BudgetExhaustedError, ProviderError, StructuredOutputError
from qqcode.models.protocol import (
    Budget,
    Completion,
    CostLedger,
    ModelClient,
    ModelTier,
    Msg,
    OutputSpec,
    Phase,
    ToolSpec,
    ToolUseContent,
)


@dataclass
class RetryPolicy:
    """Exponential backoff parameters."""

    max_attempts: int = 3
    base_delay: float = 1.0
    max_delay: float = 60.0
    # Override for testing; production default sleeps wall-clock.
    sleep: Callable[[float], None] = time.sleep

    def delays(self) -> list[float]:
        """Compute backoff delays for attempts 2..max_attempts."""
        out = []
        delay = self.base_delay
        for _ in range(self.max_attempts - 1):
            out.append(min(delay, self.max_delay))
            delay *= 2
        return out


DEFAULT_RETRY = RetryPolicy()


def _matches_json_type(value: Any, expected: str) -> bool:
    """Return whether a Python value matches one JSON Schema primitive type."""
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    raise ValueError(f"Unsupported JSON Schema type in OutputSpec: {expected!r}")


def _validate_schema(value: Any, schema: dict[str, Any], path: str = "$") -> None:
    """Validate the JSON Schema subset used by QQCode's OutputSpec contracts.

    The validator follows the supplied schema recursively. It contains no
    knowledge of routing fields, patch fields, fixtures, or model providers.
    Unsupported schema authoring is a programming error; response violations are
    ``StructuredOutputError`` so callers can attribute them without text regexes.
    """
    expected = schema.get("type")
    if expected is None:
        expected_types: list[str] = []
    elif isinstance(expected, str):
        expected_types = [expected]
    elif isinstance(expected, list) and all(isinstance(item, str) for item in expected):
        expected_types = expected
    else:
        raise ValueError("OutputSpec 'type' must be a string or list of strings")
    if expected_types and not any(_matches_json_type(value, item) for item in expected_types):
        joined = " or ".join(str(item) for item in expected_types)
        raise StructuredOutputError(f"Structured output contract failed at {path}: expected {joined}")

    enum = schema.get("enum")
    if enum is not None and value not in enum:
        raise StructuredOutputError(f"Structured output contract failed at {path}: value not in enum")

    if isinstance(value, dict):
        required = schema.get("required", [])
        properties = schema.get("properties", {})
        if not isinstance(required, list) or not all(isinstance(item, str) for item in required):
            raise ValueError("OutputSpec 'required' must be a list of strings")
        if not isinstance(properties, dict):
            raise ValueError("OutputSpec 'properties' must be an object")
        for key in required:
            if key not in value:
                raise StructuredOutputError(
                    f"Structured output contract failed at {path}.{key}: required property missing"
                )
        for key, child_schema in properties.items():
            if key in value:
                if not isinstance(child_schema, dict):
                    raise ValueError(f"OutputSpec schema for {key!r} must be an object")
                _validate_schema(value[key], child_schema, f"{path}.{key}")

    if isinstance(value, list):
        item_schema = schema.get("items")
        if item_schema is not None:
            if not isinstance(item_schema, dict):
                raise ValueError("OutputSpec 'items' must be an object")
            for index, item in enumerate(value):
                _validate_schema(item, item_schema, f"{path}[{index}]")

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        minimum = schema.get("minimum")
        maximum = schema.get("maximum")
        if minimum is not None and value < minimum:
            raise StructuredOutputError(
                f"Structured output contract failed at {path}: below minimum"
            )
        if maximum is not None and value > maximum:
            raise StructuredOutputError(
                f"Structured output contract failed at {path}: above maximum"
            )


def _validate_structured_completion(completion: Completion, output_spec: OutputSpec) -> None:
    matches = [
        block
        for block in completion.content
        if isinstance(block, ToolUseContent) and block.name == output_spec.tool_name
    ]
    if len(matches) != 1:
        raise StructuredOutputError(
            "Structured output contract failed at $: "
            f"expected one {output_spec.tool_name!r} payload, got {len(matches)}"
        )
    _validate_schema(matches[0].input, output_spec.schema)


class BilledClient:
    """ModelClient + automatic retry + ledger accounting.

    Every call increments the ledger, including retries. A call that succeeds on
    the third attempt bills for all three.
    """

    def __init__(
        self,
        adapter: ModelClient,
        *,
        ledger: CostLedger,
        retry_policy: RetryPolicy = DEFAULT_RETRY,
        on_event: EventCallback | None = None,
    ):
        """
        Args:
            adapter: An `AnthropicAdapter` or `OpenAIAdapter` instance (or any
                object implementing `ModelClient.invoke`).
            ledger: Where usage accumulates across the session.
            retry_policy: Backoff parameters.
            on_event: Optional observer for visible retry status.
        """
        self._adapter = adapter
        self._ledger = ledger
        self._retry = retry_policy
        self._on_event = on_event

    def invoke(
        self,
        messages: list[Msg],
        tools: list[ToolSpec] | None = None,
        output_spec: OutputSpec | None = None,
        budget: Budget | None = None,
        temperature: float = 0.0,
        *,
        phase: Phase,
        tier: ModelTier = ModelTier.BALANCED,
        **kwargs: Any,
    ) -> Completion:
        """Invoke with automatic retry and ledger recording.

        Args:
            phase: Billing phase this call belongs to (routing / fastpath /
                fullagent / subagent).
            tier: Model tier. The adapter maps this to a concrete model id.
            All other args match `ModelClient.invoke`.

        Returns:
            The completion from the first successful attempt.

        Raises:
            BudgetExhaustedError: The task's token budget is spent.
            ProviderError: All retries exhausted or a non-retryable failure.
        """
        budget = budget or Budget()
        if budget.total_limit is not None:
            spent = self._ledger.automatic_total
            if spent >= budget.total_limit:
                raise BudgetExhaustedError(
                    f"Token budget exhausted: {spent} >= {budget.total_limit}"
                )

        last_exc: ProviderError | None = None
        delays = self._retry.delays()

        for attempt in range(self._retry.max_attempts):
            try:
                completion = self._adapter.invoke(
                    messages,
                    tools=tools,
                    output_spec=output_spec,
                    budget=budget,
                    temperature=temperature,
                    tier=tier,
                    **kwargs,
                )
            except ProviderError as exc:
                last_exc = exc
                if isinstance(exc, StructuredOutputError) and exc.usage is not None:
                    self._ledger.add(exc.usage, phase, retried=attempt > 0)
                else:
                    self._ledger.calls += 1
                    if attempt > 0:
                        self._ledger.retried_calls += 1
                if isinstance(exc, StructuredOutputError):
                    self._ledger.structured_output_errors += 1

                if not exc.retryable or attempt + 1 >= self._retry.max_attempts:
                    raise

                delay = delays[attempt]
                next_attempt = attempt + 2
                failure = (
                    f"HTTP {exc.status_code}"
                    if exc.status_code is not None
                    else type(exc).__name__
                )
                meta = {
                    "phase": phase,
                    "level": "error",
                    "attempt": str(next_attempt),
                    "max_attempts": str(self._retry.max_attempts),
                    "delay_seconds": f"{delay:g}",
                }
                if exc.status_code is not None:
                    meta["status_code"] = str(exc.status_code)
                emit(
                    self._on_event,
                    AgentEvent(
                        kind="status",
                        detail=(
                            f"{phase} · provider {failure} · retry "
                            f"{next_attempt}/{self._retry.max_attempts} in {delay:g}s"
                        ),
                        meta=meta,
                    ),
                )
                self._retry.sleep(delay)
                continue

            self._ledger.add(completion.usage, phase, retried=attempt > 0)
            if output_spec is not None:
                try:
                    _validate_structured_completion(completion, output_spec)
                except StructuredOutputError:
                    self._ledger.structured_output_errors += 1
                    raise
            return completion

        assert last_exc is not None  # Loop exited without success; last_exc was set.
        raise last_exc
