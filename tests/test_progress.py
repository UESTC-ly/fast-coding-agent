"""Progress renderer tests.

The renderer's job is to make a long Full Agent turn legible while it runs, so
the properties under test are:

- every event kind is handled without raising, because `events.emit` swallows
  consumer exceptions — a broken renderer would fail silently and invisibly
- the spinner is always retired, since a live `rich` display left attached
  garbles the diff the user is then asked to approve
- the counters match what was emitted, because the REPL reports them as fact
"""

from __future__ import annotations

import io

import pytest
from rich.console import Console

from qqcode.events import AgentEvent, emit
from qqcode.progress import ProgressRenderer, make_progress_renderer


@pytest.fixture
def console() -> Console:
    """Renders into memory, with a pinned width so wrapping cannot make tests flaky."""
    return Console(file=io.StringIO(), width=100, force_terminal=False)


def _recorder() -> Console:
    return Console(record=True, width=100, force_terminal=False)


class TestCounters:
    def test_counts_tool_calls(self, console: Console) -> None:
        r = ProgressRenderer(console)
        for _ in range(3):
            r.handle(AgentEvent(kind="tool_end", turn=1, tool="read_file", detail="a.py"))
        r.close()
        assert r.tool_calls == 3
        assert r.tool_errors == 0

    def test_counts_tool_errors_separately(self, console: Console) -> None:
        r = ProgressRenderer(console)
        r.handle(AgentEvent(kind="tool_end", turn=1, tool="run_command", detail="pytest"))
        r.handle(
            AgentEvent(
                kind="tool_end", turn=1, tool="run_command", detail="pytest", is_error=True
            )
        )
        r.close()
        assert r.tool_calls == 2
        assert r.tool_errors == 1

    def test_turns_seen_tracks_the_highest_turn(self, console: Console) -> None:
        r = ProgressRenderer(console, max_turns=30)
        for turn in (1, 2, 3):
            r.handle(AgentEvent(kind="turn_start", turn=turn))
        r.close()
        assert r.turns_seen == 3

    def test_turns_seen_never_regresses(self, console: Console) -> None:
        """Turn numbering is the graph's business; the renderer only reports the
        furthest it saw, so an out-of-order event cannot lower the count."""
        r = ProgressRenderer(console)
        r.handle(AgentEvent(kind="turn_start", turn=5))
        r.handle(AgentEvent(kind="turn_start", turn=2))
        r.close()
        assert r.turns_seen == 5

    def test_finish_reason_is_recorded(self, console: Console) -> None:
        r = ProgressRenderer(console)
        r.handle(AgentEvent(kind="finish", turn=9, detail="explicit"))
        r.close()
        assert r.finish_reason == "explicit"


class TestSummary:
    def test_empty_before_anything_runs(self, console: Console) -> None:
        assert ProgressRenderer(console).summary() == ""

    def test_reports_turns_and_calls(self, console: Console) -> None:
        r = ProgressRenderer(console, max_turns=30)
        r.handle(AgentEvent(kind="turn_start", turn=1))
        r.handle(AgentEvent(kind="tool_end", turn=1, tool="read_file", detail="a.py"))
        r.close()
        assert r.summary() == "1 turn(s), 1 tool call(s)"

    def test_mentions_failures_only_when_present(self, console: Console) -> None:
        r = ProgressRenderer(console)
        r.handle(AgentEvent(kind="turn_start", turn=1))
        r.handle(
            AgentEvent(kind="tool_end", turn=1, tool="edit_file", detail="a.py", is_error=True)
        )
        r.close()
        assert "1 failed" in r.summary()


class TestRendering:
    def test_status_starts_a_spinner(self, console: Console) -> None:
        con = _recorder()
        r = ProgressRenderer(con)
        r.handle(AgentEvent(kind="status", detail="routing"))
        assert r._status is not None
        r.close()
        assert "routing" in con.export_text()

    def test_error_status_is_visible(self) -> None:
        con = _recorder()
        r = ProgressRenderer(con)
        r.handle(
            AgentEvent(
                kind="status",
                detail="routing unavailable",
                meta={"level": "error"},
            )
        )
        r.close()
        assert "routing unavailable" in con.export_text()

    def test_tool_end_prints_a_line(self) -> None:
        con = _recorder()
        r = ProgressRenderer(con)
        r.handle(AgentEvent(kind="tool_end", turn=1, tool="read_file", detail="a.py"))
        r.close()
        out = con.export_text()
        assert "read" in out
        assert "a.py" in out

    def test_unknown_tool_falls_back_to_its_own_name(self) -> None:
        """The label map holds only the common builtins, so an unlisted tool must
        still be identifiable rather than blank."""
        con = _recorder()
        r = ProgressRenderer(con)
        r.handle(AgentEvent(kind="tool_end", turn=1, tool="some_new_tool", detail="x"))
        r.close()
        assert "some_new_tool" in con.export_text()

    def test_tool_start_prints_nothing_on_its_own(self) -> None:
        """The graph is synchronous, so a start line is always followed by its own
        end line; printing both would double the output to say one thing."""
        con = _recorder()
        r = ProgressRenderer(con)
        r.handle(AgentEvent(kind="tool_start", turn=1, tool="read_file", detail="a.py"))
        r.close()
        assert con.export_text().strip() == ""

    def test_assistant_text_is_shown(self) -> None:
        con = _recorder()
        r = ProgressRenderer(con)
        r.handle(AgentEvent(kind="assistant_text", turn=1, detail="checking the parser"))
        r.close()
        assert "checking the parser" in con.export_text()

    def test_empty_assistant_text_prints_nothing(self) -> None:
        con = _recorder()
        r = ProgressRenderer(con)
        r.handle(AgentEvent(kind="assistant_text", turn=1, detail=""))
        r.close()
        assert con.export_text().strip() == ""

    def test_final_assistant_text_is_left_for_the_result_renderer(self) -> None:
        con = _recorder()
        r = ProgressRenderer(con)
        r.handle(
            AgentEvent(
                kind="assistant_text",
                turn=1,
                detail="the final answer",
                meta={"final": "true"},
            )
        )
        r.close()
        assert "the final answer" not in con.export_text()

    def test_max_turns_finish_is_called_out(self) -> None:
        """The two outcomes a person most needs to see, since both mean the turn
        is about to be reported as a failure."""
        con = _recorder()
        r = ProgressRenderer(con, max_turns=30)
        r.handle(AgentEvent(kind="turn_start", turn=30))
        r.handle(AgentEvent(kind="finish", turn=30, detail="max_turns"))
        r.close()
        assert "max_turns" in con.export_text()

    def test_stuck_finish_is_called_out(self) -> None:
        con = _recorder()
        r = ProgressRenderer(con)
        r.handle(AgentEvent(kind="finish", turn=7, detail="stuck"))
        r.close()
        assert "stuck" in con.export_text()

    def test_explicit_finish_is_not_flagged_as_trouble(self) -> None:
        """A clean finish is the REPL's story to tell, not the renderer's."""
        con = _recorder()
        r = ProgressRenderer(con)
        r.handle(AgentEvent(kind="finish", turn=7, detail="explicit"))
        r.close()
        assert "⚠" not in con.export_text()


class TestTurnLabel:
    def test_includes_the_ceiling_when_known(self, console: Console) -> None:
        r = ProgressRenderer(console, max_turns=30)
        assert r._turn_label(3) == "turn 3/30"

    def test_omits_the_ceiling_when_unknown(self, console: Console) -> None:
        r = ProgressRenderer(console, max_turns=0)
        assert r._turn_label(3) == "turn 3"

    def test_warns_when_approaching_the_ceiling(self, console: Console) -> None:
        """A run heading for max_turns should be visible while it happens, not
        only once it has already failed."""
        r = ProgressRenderer(console, max_turns=30)
        assert "near the limit" in r._turn_label(29)
        assert "near the limit" not in r._turn_label(10)


class TestSpinnerLifecycle:
    def test_close_is_idempotent(self, console: Console) -> None:
        """The REPL calls it from `confirm` and again from `finally`."""
        r = ProgressRenderer(console)
        r.handle(AgentEvent(kind="turn_start", turn=1))
        r.close()
        r.close()

    def test_close_without_any_event_is_safe(self, console: Console) -> None:
        ProgressRenderer(console).close()

    def test_no_spinner_survives_a_full_sequence(self, console: Console) -> None:
        r = ProgressRenderer(console, max_turns=30)
        r.handle(AgentEvent(kind="turn_start", turn=1))
        r.handle(AgentEvent(kind="assistant_text", turn=1, detail="looking"))
        r.handle(AgentEvent(kind="tool_start", turn=1, tool="read_file", detail="a.py"))
        r.handle(AgentEvent(kind="tool_end", turn=1, tool="read_file", detail="a.py"))
        r.handle(AgentEvent(kind="finish", turn=1, detail="explicit"))
        r.close()
        assert r._status is None

    def test_stuck_exit_leaves_no_live_spinner_after_close(self, console: Console) -> None:
        """Tool-error `stuck` emits no finish event, so `close()` is the only
        thing that retires the spinner started by the last tool_end."""
        r = ProgressRenderer(console)
        r.handle(AgentEvent(kind="turn_start", turn=1))
        r.handle(AgentEvent(kind="tool_end", turn=1, tool="run_command", detail="pytest"))
        assert r._status is not None  # still spinning; the loop has not reported an end
        r.close()
        assert r._status is None


class TestEmitIntegration:
    def test_renderer_survives_every_event_kind(self, console: Console) -> None:
        """`emit` swallows consumer exceptions, so a raising renderer fails
        invisibly. Driving it through `emit` is what makes that detectable."""
        on_event, r = make_progress_renderer(console, max_turns=30)
        for event in (
            AgentEvent(kind="turn_start", turn=1),
            AgentEvent(kind="status", detail="routing"),
            AgentEvent(kind="assistant_text", turn=1, detail="text"),
            AgentEvent(kind="tool_start", turn=1, tool="grep", detail="pattern"),
            AgentEvent(kind="tool_end", turn=1, tool="grep", detail="pattern"),
            AgentEvent(kind="finish", turn=1, detail="explicit"),
        ):
            emit(on_event, event)
        r.close()
        assert r.turns_seen == 1
        assert r.tool_calls == 1
        assert r.finish_reason == "explicit"

    def test_factory_returns_callback_and_renderer(self, console: Console) -> None:
        on_event, r = make_progress_renderer(console, max_turns=5)
        assert callable(on_event)
        assert isinstance(r, ProgressRenderer)
        on_event(AgentEvent(kind="tool_end", turn=1, tool="read_file", detail="a.py"))
        r.close()
        assert r.tool_calls == 1
