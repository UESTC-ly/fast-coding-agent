"""Live progress rendering for a Full Agent turn.

The complaint this addresses is "it looks stuck". A Full Agent turn can run
thirty model calls, and the previous renderer drew only `tool_end` lines — so
the gap between issuing a model call and its first tool result was blank, for as
long as the model took to think. On a slow provider that is tens of seconds of
apparently frozen terminal.

The renderer receives phase status from the orchestrator/router and loop events
from the graph (`turn_start`, `assistant_text`, `tool_start`, `tool_end`, `finish`):

- `turn_start` shows the turn number against its limit, so a run heading for the
  ceiling is visible while it happens rather than after it fails.
- A spinner covers the model call and stops at the first sign of activity.
- `finish` names the reason the loop ended. `direct_response` is a normal answer;
  `max_turns` and `stuck` are highlighted because they report a failure.

Token counts are deliberately absent: no event carries usage, and the ledger is
only readable once `run_task` returns, which is where the REPL already reports
it.

`tool_start` still prints nothing on its own. The graph is synchronous, so a
start line is always immediately followed by its own end line, and printing both
doubles the output to say one thing. It is used only to retire the spinner.
"""

from __future__ import annotations

import contextlib

from rich.console import Console
from rich.status import Status

from qqcode.events import AgentEvent, EventCallback

# Short labels for the builtin tools. An unlisted tool falls back to its own
# name, which is why this map holding only the common ones is not a correctness
# risk.
TOOL_LABELS = {
    "read_file": "read",
    "list_files": "list",
    "grep": "grep",
    "write_file": "write",
    "edit_file": "edit",
    "run_command": "run",
    "read_skill": "skill",
    "read_artifact": "artifact",
    "spawn_subagent": "spawn",
}

# Turn number from which the ceiling is called out. Below this, the count is
# just noise; near it, it is the explanation for a failure that is about to
# happen.
WARN_WITHIN_TURNS = 5

# Reasons worth colouring as trouble rather than reporting flatly.
TROUBLE_REASONS = frozenset({"max_turns", "stuck"})


class ProgressRenderer:
    """Draws one agent turn's activity, and counts what it saw.

    The counters exist so the REPL can say "12 tool calls, 2 failed" after a
    turn without re-reading the event stream.

    Not reusable across concurrent runs: one instance tracks one loop's spinner
    and counters.
    """

    def __init__(self, console: Console, *, max_turns: int = 0) -> None:
        """
        Args:
            max_turns: The loop's ceiling, shown alongside the turn number.
                0 omits it, for callers that do not know the limit.
        """
        self._console = console
        self._max_turns = max_turns
        self._status: Status | None = None
        self.turns_seen = 0
        self.tool_calls = 0
        self.tool_errors = 0
        self.finish_reason = ""

    # -- spinner ----------------------------------------------------------

    def _start_spinner(self, label: str) -> None:
        """Show a spinner, replacing any already running.

        Guarded because `rich` raises if a live display is started while another
        is active, and a renderer crash would otherwise take down the agent run
        it was only describing.
        """
        self._stop_spinner()
        try:
            status = self._console.status(f"[dim]{label}[/dim]", spinner="dots")
            status.start()
            self._status = status
        except Exception:
            # No spinner is a cosmetic loss; a raised exception here is not.
            self._status = None

    def _stop_spinner(self) -> None:
        if self._status is None:
            return
        # Cleared regardless: a spinner that failed to stop must not stay
        # referenced, or every later call would retry the same broken handle.
        with contextlib.suppress(Exception):
            self._status.stop()
        self._status = None

    def close(self) -> None:
        """Retire the spinner.

        Must be called in a `finally` around the run: a spinner left live on an
        exception or Ctrl-C keeps a `rich` live display attached to the terminal
        and corrupts every subsequent line.
        """
        self._stop_spinner()

    # -- event handling ---------------------------------------------------

    def handle(self, event: AgentEvent) -> None:
        """Render one event."""
        if event.kind == "turn_start":
            self._on_turn_start(event)
        elif event.kind == "status":
            self._on_status(event)
        elif event.kind == "assistant_text":
            self._on_assistant_text(event)
        elif event.kind == "tool_start":
            # Only retires the spinner; the matching tool_end does the printing.
            self._stop_spinner()
        elif event.kind == "tool_end":
            self._on_tool_end(event)
        elif event.kind == "finish":
            self._on_finish(event)

    def _on_turn_start(self, event: AgentEvent) -> None:
        self.turns_seen = max(self.turns_seen, event.turn)
        self._start_spinner(f"thinking… {self._turn_label(event.turn)}")

    def _on_status(self, event: AgentEvent) -> None:
        """Show work that happens before the graph emits its first turn."""
        self._stop_spinner()
        label = event.detail or "working…"
        if event.meta.get("level") == "error":
            self._console.print(f"  [yellow]⚠ {label}[/yellow]")
            self._start_spinner("continuing…")
            return
        self._console.print(f"  [dim]{label}[/dim]")
        self._start_spinner(label)

    def _on_assistant_text(self, event: AgentEvent) -> None:
        self._stop_spinner()
        # Final answers are rendered once by the REPL from RunResult. Printing
        # here as well would duplicate every conversational response.
        if event.meta.get("final") == "true":
            return
        if event.detail:
            self._console.print(f"  [dim]{event.detail}[/dim]")
        # The model spoke but has not acted yet, so the wait resumes.
        self._start_spinner("working…")

    def _on_tool_end(self, event: AgentEvent) -> None:
        self._stop_spinner()
        self.tool_calls += 1
        if event.is_error:
            self.tool_errors += 1
        label = TOOL_LABELS.get(event.tool, event.tool)
        mark = "[red]✗[/red]" if event.is_error else "[green]·[/green]"
        detail = f" [dim]{event.detail}[/dim]" if event.detail else ""
        self._console.print(f"  {mark} [cyan]{label}[/cyan]{detail}")
        # The loop continues straight into the next model call.
        self._start_spinner("thinking…")

    def _on_finish(self, event: AgentEvent) -> None:
        self._stop_spinner()
        self.finish_reason = event.detail
        if event.detail in TROUBLE_REASONS:
            self._console.print(
                f"  [yellow]⚠ stopped: {event.detail}[/yellow] "
                f"[dim]after {self.turns_seen} turn(s)[/dim]"
            )

    def _turn_label(self, turn: int) -> str:
        """`turn 7/30`, or `turn 7` when no ceiling is known."""
        if self._max_turns <= 0:
            return f"turn {turn}"
        label = f"turn {turn}/{self._max_turns}"
        if self._max_turns - turn < WARN_WITHIN_TURNS:
            return f"{label} — near the limit"
        return label

    def summary(self) -> str:
        """One-line account of the turn, empty when nothing ran."""
        if not self.tool_calls and not self.turns_seen:
            return ""
        parts = [f"{self.turns_seen} turn(s)", f"{self.tool_calls} tool call(s)"]
        if self.tool_errors:
            parts.append(f"{self.tool_errors} failed")
        return ", ".join(parts)


def make_progress_renderer(
    console: Console, *, max_turns: int = 0
) -> tuple[EventCallback, ProgressRenderer]:
    """Build the event callback and hand back the renderer holding the counters.

    Returns:
        `(callback, renderer)`. The caller passes the callback to `run_task` and
        keeps the renderer to read counters and to `close()` it.
    """
    renderer = ProgressRenderer(console, max_turns=max_turns)
    return renderer.handle, renderer
