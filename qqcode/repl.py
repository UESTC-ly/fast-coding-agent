"""Conversational REPL: multi-turn task execution against one repository.

Each turn is a full `run_task` — routing, FastPath or Full Agent, then the gate.
What makes it conversational rather than a loop of independent runs is two things:

- Shadow workspaces are seeded from the *working tree* (`seed="worktree"`), so
  turn N sees turn N-1's output even when it was never committed.
- With no hidden acceptance suite to consult, the verdict comes from the person
  at the keyboard: every change is shown as a diff and finalized only on
  approval.

Ctrl-C interrupts the current turn without killing the session. That is safe by
construction, not by cleanup: `finalize` is the only path to the real repository
and it runs last, so an interrupted turn leaves the shadow discarded and the repo
untouched.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

from rich.console import Console
from rich.syntax import Syntax

from qqcode.config import Config
from qqcode.conversation import build_context
from qqcode.memory.session import SessionRecord, SessionStore, TurnRecord
from qqcode.memory.trace import TraceStore
from qqcode.orchestrator import Mode, RunResult, run_task
from qqcode.progress import ProgressRenderer, make_progress_renderer
from qqcode.review import ChangeReview, ConfirmCallback
from qqcode.undo import UndoConflictError, UndoSnapshot, apply_undo, plan_undo

# Typed at the prompt to leave the session.
EXIT_COMMANDS = frozenset({"/exit", "/quit", "exit", "quit"})

# Reverses the most recent applied turn.
UNDO_COMMANDS = frozenset({"/undo"})

# Diff lines above this count are collapsed in the terminal. The full text stays
# in the review object; this only bounds what is printed at once.
MAX_PRINTED_DIFF_LINES = 120

# Turns replayed in the header when resuming. Enough to recall where the
# conversation stood without redisplaying an entire history.
RESUME_CONTEXT_TURNS = 5


def current_commit(repo: Path) -> str:
    """HEAD of `repo`, or "" when it is not a git repository.

    Recorded at session start so an already-finalized turn has an undo anchor.
    """
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=10, check=False,
        )
    except (subprocess.SubprocessError, OSError):
        return ""
    return proc.stdout.strip() if proc.returncode == 0 else ""


def render_review(review: ChangeReview, console: Console) -> None:
    """Print a change for human inspection."""
    console.print()
    if review.reasoning:
        console.print(f"[bold]Summary:[/bold] {review.reasoning}")

    if review.is_empty():
        console.print(
            "[yellow]The agent reported success but changed no files.[/yellow]"
        )
        return

    console.print(f"[bold]{len(review.diffs)} file(s) changed:[/bold]")
    for d in review.diffs:
        marker = {"added": "+", "deleted": "-", "modified": "~"}.get(d.status, "?")
        console.print(f"  [cyan]{marker}[/cyan] {d.path} [dim]({d.status})[/dim]")

    for d in review.diffs:
        console.print()
        console.print(f"[bold]{d.path}[/bold]")
        if not d.diff_text.strip():
            console.print("[dim](no textual diff — binary or unreadable)[/dim]")
            continue
        lines = d.diff_text.splitlines()
        shown = lines[:MAX_PRINTED_DIFF_LINES]
        console.print(Syntax("\n".join(shown), "diff", theme="ansi_dark", word_wrap=True))
        hidden = len(lines) - len(shown)
        if hidden > 0:
            console.print(f"[dim]... {hidden} more lines ...[/dim]")


def make_confirm(
    console: Console,
    on_accept: Callable[[ChangeReview], None] | None = None,
    before_render: Callable[[], None] | None = None,
) -> ConfirmCallback:
    """Build the confirm callback that asks the person to accept a change.

    Args:
        on_accept: Notified with the review the user approved, before it is
            finalized. The REPL uses this to capture an undo snapshot.
        before_render: Run once before anything is printed. The REPL retires the
            progress spinner here, because this callback fires *inside*
            `run_task`: a live spinner would otherwise overwrite the diff the
            person is being asked to approve. It cannot be left to the caller's
            `finally`, and it cannot rely on the `finish` event either — the
            graph emits that only for `max_turns` and `explicit`, not for either
            `stuck` path.
    """

    def confirm(review: ChangeReview) -> bool:
        if before_render is not None:
            before_render()
        render_review(review, console)
        if review.is_empty():
            # Nothing to apply; finalizing an empty change is a no-op that would
            # still rewrite the target directory.
            return False
        console.print()
        answer = console.input(
            "[bold]Apply these changes?[/bold] [dim]([green]y[/green]/[red]n[/red])[/dim] "
        )
        accepted = answer.strip().lower() in {"y", "yes"}
        if accepted and on_accept is not None:
            # Captured here because this is the last point at which the review —
            # and with it both sides of every changed file — is in hand.
            on_accept(review)
        return accepted

    return confirm


def _describe(result: RunResult) -> str:
    if result.rejected:
        return "rejected"
    return "accepted" if result.success else "failed"


def run_repl(
    repo: Path,
    config: Config,
    *,
    mode: Mode = "auto",
    max_turns: int = 30,
    console: Console | None = None,
    trace_store: TraceStore | None = None,
    provider: str | None = None,
    model: str | None = None,
    session_store: SessionStore | None = None,
    resume: SessionRecord | None = None,
) -> SessionRecord:
    """Run the interactive loop until the user exits. Returns the session log.

    Args:
        session_store: Where turns are persisted, after each one rather than at
            exit. `None` keeps the session in memory only.
        resume: A previously stored session to continue. Its turn log is
            replayed in the header and appended to, and its `base_commit` is
            kept so the undo anchor still points at the original start.
    """
    console = console or Console()

    # Undo history for this process only. Snapshots hold full file contents, so
    # persisting them would grow sessions.db with the size of the repository;
    # a resumed session therefore starts with nothing to undo, which the
    # command says plainly rather than failing obscurely.
    undo_stack: list[UndoSnapshot] = []
    pending: list[ChangeReview] = []

    # Holds the turn currently in flight, so `confirm` can retire its spinner.
    # A one-slot list rather than a rebuilt closure: `confirm` is passed to
    # `run_task` once per turn but its other captures never change.
    active: list[ProgressRenderer] = []

    def retire_spinner() -> None:
        for renderer in active:
            renderer.close()

    confirm = make_confirm(
        console, on_accept=pending.append, before_render=retire_spinner
    )

    session = resume or SessionRecord(
        repo=str(repo.resolve()), base_commit=current_commit(repo)
    )

    if resume is not None:
        _print_resume_header(session, console)
    else:
        console.print(f"[bold]qqcodecli[/bold] — conversational mode  [dim]({repo})[/dim]")
        console.print(f"[dim]session {session.short_id}[/dim]")
    console.print(
        "[dim]Describe a task, /undo to reverse the last one, /exit to leave. "
        "Ctrl-C cancels the current turn.[/dim]"
    )

    def record(turn: TurnRecord) -> None:
        """Append a turn and persist immediately.

        Saving per turn rather than at exit means a crash costs the turn in
        flight, not the whole conversation.
        """
        session.turns.append(turn)
        if session_store is not None:
            session_store.save(session)

    while True:
        try:
            task = console.input("\n[bold cyan]›[/bold cyan] ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print("\n[dim]bye[/dim]")
            break

        if not task:
            continue
        if task.lower() in EXIT_COMMANDS:
            break
        if task.lower() in UNDO_COMMANDS:
            _handle_undo(undo_stack, repo, session, console, session_store)
            continue

        pending.clear()
        on_event, renderer = make_progress_renderer(console, max_turns=max_turns)
        active[:] = [renderer]
        try:
            result = run_task(
                task,
                repo,
                config,
                mode=mode,
                dry_run=False,
                max_turns=max_turns,
                trace_store=trace_store,
                provider=provider,
                model=model,
                confirm=confirm,
                seed="worktree",      # turn N builds on turn N-1
                history=build_context(session.turns).text,
                on_event=on_event,
            )
        except KeyboardInterrupt:
            # The shadow was discarded by the workspace context manager and
            # finalize never ran, so the repository is untouched.
            console.print("\n[yellow]Turn cancelled. Repository unchanged.[/yellow]")
            record(TurnRecord(task=task, outcome="interrupted"))
            continue
        except Exception as exc:
            # Surfaced, never swallowed: a silent failure here costs far more
            # time to diagnose than a loud one.
            console.print(f"[red]Error:[/red] {type(exc).__name__}: {exc}")
            record(TurnRecord(task=task, outcome="failed"))
            continue
        finally:
            # Backstop for the paths `confirm` never reaches: an exception,
            # Ctrl-C, or a run that ends without ever proposing a change. A
            # spinner left live keeps a rich display attached to the terminal
            # and garbles every line printed afterwards.
            renderer.close()
            active.clear()

        outcome = _describe(result)
        if outcome == "accepted" and pending:
            # Only an applied turn is undoable. A rejected or failed one never
            # reached the repository, so there is nothing to reverse.
            undo_stack.append(
                UndoSnapshot(task=task, files=pending[-1].diffs)
            )
        record(
            TurnRecord(
                task=task,
                outcome=outcome,
                mode_used=result.mode_used,
                changed_files=tuple(sorted(result.changed_files)),
                tokens=result.ledger.summary().get("automatic_total", 0),
                summary=result.reasoning,
            )
        )
        _report_turn(result, outcome, console, work=renderer.summary())

    _report_session(session, console)
    return session


def _handle_undo(
    undo_stack: list[UndoSnapshot],
    repo: Path,
    session: SessionRecord,
    console: Console,
    session_store: SessionStore | None,
) -> None:
    """Reverse the most recent applied turn, or explain why it cannot."""
    if not undo_stack:
        console.print(
            "[yellow]Nothing to undo.[/yellow] "
            "[dim]Only turns applied in this process can be reversed.[/dim]"
        )
        return

    snapshot = undo_stack[-1]
    plan = plan_undo(snapshot, repo)

    if plan.is_empty and not plan.unrestorable:
        console.print("[yellow]That turn changed nothing to reverse.[/yellow]")
        undo_stack.pop()
        return

    console.print(f"\n[bold]Undo:[/bold] {snapshot.task}")
    for path in plan.to_restore:
        console.print(f"  [cyan]~[/cyan] restore {path}")
    for path in plan.to_delete:
        console.print(f"  [cyan]-[/cyan] delete {path}")
    for path in plan.unrestorable:
        console.print(f"  [dim]![/dim] {path} [dim](binary — cannot restore)[/dim]")

    force = False
    if plan.conflicts:
        console.print(
            f"\n[yellow]Changed since that turn:[/yellow] {', '.join(plan.conflicts)}"
        )
        console.print("[dim]Undoing would discard those later edits.[/dim]")
        answer = console.input("[bold]Undo anyway?[/bold] [dim](y/n)[/dim] ")
        if answer.strip().lower() not in {"y", "yes"}:
            console.print("[dim]Left unchanged.[/dim]")
            return
        force = True

    try:
        applied = apply_undo(snapshot, repo, force=force)
    except UndoConflictError as exc:
        console.print(f"[red]Undo refused:[/red] {exc}")
        return
    except OSError as exc:
        # Surfaced, not swallowed: a partial undo is worth knowing about.
        console.print(f"[red]Undo failed:[/red] {type(exc).__name__}: {exc}")
        return

    undo_stack.pop()
    session.turns.append(
        TurnRecord(task=f"/undo {snapshot.task}", outcome="undone")
    )
    if session_store is not None:
        session_store.save(session)

    count = len(applied.to_restore) + len(applied.to_delete)
    console.print(f"[green]↩ Reverted[/green] [dim]({count} file(s))[/dim]")
    if applied.unrestorable:
        console.print(
            f"[yellow]Left in place:[/yellow] {', '.join(applied.unrestorable)}"
        )


def _report_turn(
    result: RunResult, outcome: str, console: Console, *, work: str = ""
) -> None:
    """Report the turn's outcome, and what it cost to reach it.

    Args:
        work: The progress renderer's tally of turns and tool calls. Shown on
            failure as well as success, because a failed turn's effort is
            precisely what tells the person whether to retry or rephrase.
    """
    tokens = result.ledger.summary().get("automatic_total", 0)
    cost = f"{work}, {tokens:,} tokens" if work else f"{tokens:,} tokens"

    if outcome == "accepted":
        console.print(
            f"[green]✅ Applied[/green] [dim]({result.mode_used}, "
            f"{len(result.changed_files)} file(s))[/dim]"
        )
    elif outcome == "rejected":
        console.print("[yellow]Discarded. Repository unchanged.[/yellow]")
    else:
        console.print(f"[red]❌ Failed[/red] [dim]({result.finish_reason})[/dim]")
        if result.error:
            console.print(f"[dim]{result.error[:300]}[/dim]")

    console.print(f"[dim]{cost}[/dim]")


def _print_resume_header(session: SessionRecord, console: Console) -> None:
    """Recall where the conversation stood, without redisplaying everything."""
    console.print(
        f"[bold]qqcodecli[/bold] — resumed session [cyan]{session.short_id}[/cyan]  "
        f"[dim]({session.repo})[/dim]"
    )
    if not session.turns:
        console.print("[dim]No turns recorded yet.[/dim]")
        return

    hidden = len(session.turns) - RESUME_CONTEXT_TURNS
    if hidden > 0:
        console.print(f"[dim]... {hidden} earlier turn(s) ...[/dim]")

    icons = {"accepted": "[green]✓[/green]", "rejected": "[yellow]✗[/yellow]",
             "failed": "[red]![/red]", "interrupted": "[dim]~[/dim]"}
    for i, turn in enumerate(session.turns[-RESUME_CONTEXT_TURNS:], start=max(1, hidden + 1)):
        icon = icons.get(turn.outcome, "?")
        console.print(f"  {icon} [dim]{i}.[/dim] {turn.task[:70]}")

    console.print(
        f"[dim]{len(session.turns)} turn(s) so far, {session.accepted_count} applied.[/dim]"
    )


def _report_session(session: SessionRecord, console: Console) -> None:
    if not session.turns:
        return
    console.print()
    console.print(
        f"[dim]{len(session.turns)} turn(s), {session.accepted_count} applied, "
        f"{session.total_tokens:,} tokens.[/dim]"
    )
    console.print(
        f"[dim]Resume with:[/dim] qqcodecli --chat --resume {session.short_id}"
    )
