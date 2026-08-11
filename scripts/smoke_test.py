"""Configurable live smoke gate against one explicit provider/model pair.

Every tier is pinned to the requested model (`uniform_tiers`), so the receipt
cannot claim one model while a tier silently selects another.

What this covers, and what it does not:

covered      — credentials load, base_url routing, structured output round-trip,
               canonical stop_reason mapping, usage normalization, ledger
               accounting by phase, L1 classifier + L2 hard gate on live output.
NOT covered  — repository provisioning, patch application, or hidden acceptance.
               This gate exercises adapters, billing, and routing only.

Usage:
    .venv/bin/python scripts/smoke_test.py \
        --provider anthropic --model claude-sonnet-5
"""

from __future__ import annotations

import argparse
import sys
import traceback
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from benchmarks.qqcode_benchmark_audit import (
    capture_git_fingerprint,
    write_json_atomic,
)
from qqcode.config import Config
from qqcode.models.factory import build_client, uniform_tiers
from qqcode.models.protocol import (
    Budget,
    CostLedger,
    ModelTier,
    Msg,
    OutputSpec,
    Role,
    TextContent,
    ToolSpec,
    ToolUseContent,
)
from qqcode.routing import RoutingDecision, route_task
from qqcode.skills import SkillIndex

PROVIDERS = ("anthropic", "openai")

PROBE_SPEC = OutputSpec(
    tool_name="report",
    schema={
        "type": "object",
        "required": ["language", "confident"],
        "properties": {
            "language": {"type": "string", "description": "Programming language named in the text"},
            "confident": {"type": "boolean"},
        },
    },
)

WEATHER_TOOL = ToolSpec(
    name="get_weather",
    description="Look up current weather for a city.",
    input_schema={
        "type": "object",
        "required": ["city"],
        "properties": {"city": {"type": "string"}},
    },
)


@dataclass
class CheckResult:
    """Outcome of one named check."""

    name: str
    ok: bool
    detail: str


def _ok(name: str, detail: str) -> CheckResult:
    return CheckResult(name=name, ok=True, detail=detail)


def _fail(name: str, detail: str) -> CheckResult:
    return CheckResult(name=name, ok=False, detail=detail)


def check_plain_text(client: object, ledger: CostLedger) -> CheckResult:
    """A bare completion returns text and bills to the ledger."""
    name = "plain text + ledger"
    before = ledger.automatic_total
    try:
        completion = client.invoke(  # type: ignore[attr-defined]
            messages=[
                Msg(role=Role.SYSTEM, content=[TextContent(text="Answer in one word.")]),
                Msg(role=Role.USER, content=[TextContent(text="Capital of France?")]),
            ],
            budget=Budget(max_tokens=64),
            tier=ModelTier.BALANCED,
            phase="fullagent",
        )
    except Exception as exc:
        return _fail(name, f"{type(exc).__name__}: {exc}")

    text = " ".join(b.text for b in completion.content if isinstance(b, TextContent)).strip()
    spent = ledger.automatic_total - before
    if not text:
        return _fail(name, f"empty text; stop_reason={completion.stop_reason}")
    if spent <= 0:
        return _fail(name, "ledger did not move")
    return _ok(
        name,
        f"{text[:40]!r} · stop={completion.stop_reason} · "
        f"in={completion.usage.input_tokens} out={completion.usage.output_tokens}",
    )


def check_structured_output(client: object, ledger: CostLedger) -> CheckResult:
    """Forced structured output arrives as ToolUseContent on both providers."""
    name = "structured output"
    try:
        completion = client.invoke(  # type: ignore[attr-defined]
            messages=[
                Msg(role=Role.SYSTEM, content=[TextContent(text="Call the report tool.")]),
                Msg(
                    role=Role.USER,
                    content=[TextContent(text="I have been writing Rust all afternoon.")],
                ),
            ],
            output_spec=PROBE_SPEC,
            budget=Budget(max_tokens=256),
            tier=ModelTier.BALANCED,
            phase="routing",
        )
    except Exception as exc:
        return _fail(name, f"{type(exc).__name__}: {exc}")

    blocks = [b for b in completion.content if isinstance(b, ToolUseContent)]
    if not blocks:
        return _fail(name, f"no ToolUseContent; got {completion.content!r}")
    block = blocks[0]
    if block.name != PROBE_SPEC.tool_name:
        return _fail(name, f"wrong tool name: {block.name}")
    if "language" not in block.input:
        return _fail(name, f"schema not honored: {block.input!r}")
    return _ok(name, f"{block.input!r} · stop={completion.stop_reason}")


def check_real_tool(client: object, ledger: CostLedger) -> CheckResult:
    """A real tool offer produces a tool_use stop reason and a parsed call."""
    name = "real tool call"
    try:
        completion = client.invoke(  # type: ignore[attr-defined]
            messages=[
                Msg(role=Role.USER, content=[TextContent(text="What is the weather in Kyoto?")]),
            ],
            tools=[WEATHER_TOOL],
            budget=Budget(max_tokens=256),
            tier=ModelTier.BALANCED,
            phase="fullagent",
        )
    except Exception as exc:
        return _fail(name, f"{type(exc).__name__}: {exc}")

    calls = [b for b in completion.content if isinstance(b, ToolUseContent)]
    if not calls:
        return _fail(name, f"model declined the tool; stop={completion.stop_reason}")
    if completion.stop_reason != "tool_use":
        return _fail(name, f"stop_reason not canonicalized: {completion.stop_reason}")
    return _ok(name, f"{calls[0].name}({calls[0].input!r}) · stop={completion.stop_reason}")


def check_mutual_exclusion(client: object, ledger: CostLedger) -> CheckResult:
    """Tools + output_spec is rejected locally, before any network call."""
    name = "structured ⊥ tools"
    before = ledger.calls
    try:
        client.invoke(  # type: ignore[attr-defined]
            messages=[Msg(role=Role.USER, content=[TextContent(text="hi")])],
            tools=[WEATHER_TOOL],
            output_spec=PROBE_SPEC,
            budget=Budget(max_tokens=64),
            tier=ModelTier.BALANCED,
            phase="fullagent",
        )
    except ValueError as exc:
        if ledger.calls != before:
            return _fail(name, "raised but still billed a call")
        return _ok(name, f"rejected pre-send: {str(exc)[:60]}")
    except Exception as exc:
        return _fail(name, f"wrong exception type {type(exc).__name__}: {exc}")
    return _fail(name, "no exception raised")


def check_routing(client: object, ledger: CostLedger) -> CheckResult:
    """L1 classifier runs live and L2 gates its output."""
    name = "L1 + L2 routing"
    index = SkillIndex()
    before = ledger.routing_tokens
    try:
        result = route_task("add a docstring to the parse_args function in cli.py", index, client)  # type: ignore[arg-type]
    except Exception as exc:
        return _fail(name, f"{type(exc).__name__}: {exc}")

    if ledger.routing_tokens == before:
        return _fail(name, "no routing tokens billed — L1 was skipped or failed silently")
    if result.decision not in (RoutingDecision.FASTPATH, RoutingDecision.FULLAGENT):
        return _fail(name, f"invalid decision {result.decision!r}")
    return _ok(
        name,
        f"{result.decision.value} conf={result.confidence:.2f} "
        f"files={list(result.files_hint)} · {result.reasoning[:60]}",
    )


CHECKS = (
    check_plain_text,
    check_structured_output,
    check_real_tool,
    check_mutual_exclusion,
    check_routing,
)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="QQCode live provider smoke gate")
    parser.add_argument("--provider", required=True, choices=PROVIDERS)
    parser.add_argument("--model", required=True, help="Exact model id for every tier")
    parser.add_argument(
        "--effort",
        choices=("low", "medium", "high"),
        default=None,
        help="Reasoning effort forwarded to the provider adapter",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Optional atomic JSON receipt path (API keys are never recorded)",
    )
    args = parser.parse_args(argv)
    if args.provider == "openai" and args.effort is None:
        parser.error("--provider openai requires explicit --effort")
    return args


def run_provider(
    config: Config,
    provider: str,
    model: str,
    *,
    reasoning_effort: str | None = None,
) -> tuple[list[CheckResult], CostLedger]:
    """Run every check against one provider."""
    client, ledger = build_client(
        config,
        provider=provider,
        tier_models=uniform_tiers(model),
        reasoning_effort=reasoning_effort,
    )

    results = []
    for check in CHECKS:
        try:
            results.append(check(client, ledger))
        except Exception:
            results.append(_fail(check.__name__, traceback.format_exc(limit=2)))
    return results, ledger


def main(argv: list[str] | None = None) -> int:
    """Run the smoke test; returns a process exit code."""
    args = parse_args(argv)
    project_root = Path(__file__).resolve().parents[1]
    started_at = datetime.now(UTC).isoformat()
    source_pre = capture_git_fingerprint(project_root) if args.output else None
    source_post: dict[str, object] | None = None
    config = Config.from_env()
    all_ok = True

    print(f"\n{'=' * 68}\n{args.provider}  ·  {args.model}\n{'=' * 68}")
    try:
        results, ledger = run_provider(
            config,
            args.provider,
            args.model,
            reasoning_effort=args.effort,
        )
    except Exception as exc:
        print(f"  SETUP FAILED  {type(exc).__name__}: {exc}")
        if args.output:
            source_post = capture_git_fingerprint(project_root)
            write_json_atomic(
                args.output,
                {
                    "schema_version": 1,
                    "status": "failed",
                    "provider": args.provider,
                    "model": args.model,
                    "reasoning_effort": args.effort,
                    "started_at": started_at,
                    "finished_at": datetime.now(UTC).isoformat(),
                    "source_pre": source_pre,
                    "source_post": source_post,
                    "checks": [],
                    "ledger": None,
                    "error": f"{type(exc).__name__}: {exc}",
                },
            )
        return 1

    for result in results:
        mark = "PASS" if result.ok else "FAIL"
        print(f"  [{mark}] {result.name}")
        for line in result.detail.splitlines():
            print(f"         {line}")
        all_ok = all_ok and result.ok

    summary = ledger.summary()
    print(
        f"\n  ledger: calls={summary['calls']} retried={summary['retried_calls']} "
        f"in={summary['total_input']} out={summary['total_output']} "
        f"cache_read={summary['cache_read']} total={summary['automatic_total']}"
    )
    print(f"  by_phase: {summary['by_phase']}")
    contract_errors = int(summary.get("structured_output_errors", 0))
    if contract_errors:
        print(
            "  [FAIL] structured-output contract gate: "
            f"{contract_errors} recovered violation(s)"
        )
        all_ok = False

    source_post = capture_git_fingerprint(project_root) if args.output else None
    if source_pre is not None and source_post != source_pre:
        print("  [FAIL] source fingerprint changed during smoke run")
        all_ok = False

    if args.output:
        write_json_atomic(
            args.output,
            {
                "schema_version": 1,
                "status": "passed" if all_ok else "failed",
                "provider": args.provider,
                "model": args.model,
                "reasoning_effort": args.effort,
                "started_at": started_at,
                "finished_at": datetime.now(UTC).isoformat(),
                "source_pre": source_pre,
                "source_post": source_post,
                "checks": [asdict(result) for result in results],
                "ledger": summary,
                "error": None,
            },
        )
        print(f"  receipt: {args.output}")

    print(
        "\nNOTE: repository provisioning and hidden acceptance are NOT covered.\n"
        "This run verifies adapters, billing, and routing only."
    )
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
