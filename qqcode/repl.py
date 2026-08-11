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

import copy
import subprocess
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from rich.console import Console
from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text

from qqcode.config import Config
from qqcode.conversation import build_context
from qqcode.events import AgentEvent
from qqcode.login import configure_provider
from qqcode.memory.session import SessionRecord, SessionStore, TurnRecord
from qqcode.memory.trace import TraceStore
from qqcode.model_selector import (
    EFFORT_LEVELS,
    ModelSelection,
    select_model,
)
from qqcode.orchestrator import Mode, RunResult, run_task
from qqcode.progress import ProgressRenderer, make_progress_renderer
from qqcode.review import ChangeReview, ConfirmCallback
from qqcode.splash import KNOWN_MODELS
from qqcode.undo import UndoConflictError, UndoSnapshot, apply_undo, plan_undo

# All local controls live in one explicit namespace. Bare words such as "quit"
# remain ordinary user messages and are sent to the model.
EXIT_COMMANDS = frozenset({"exit", "quit", "q"})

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
            `finally`, and it cannot rely on the `finish` event either — tool-error
            `stuck`, `budget`, and `error` terminal paths still need this backstop.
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
    if (
        result.success
        and result.finish_reason == "direct_response"
        and not result.changed_files
    ):
        return "answered"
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
    reasoning_effort: str | None = None,
    session_store: SessionStore | None = None,
    resume: SessionRecord | None = None,
    show_brand: bool = True,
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
    active_config = config
    active_provider = provider or config.default_provider
    active_model = model
    if active_model is None and active_provider == config.default_provider:
        active_model = config.default_model
    active_effort = (
        reasoning_effort
        if reasoning_effort is not None
        else config.default_reasoning_effort
    )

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

    if show_brand:
        _print_welcome(console)
    if resume is not None:
        _print_resume_header(session, console)
    else:
        console.print(f"[bold]qqcodecli[/bold] — QQCode Agent  [dim]({repo})[/dim]")
        console.print(f"[dim]session {session.short_id}[/dim]")
    console.print(
        "[dim]Ask a question or describe a task. /help lists local commands. "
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
        if task.startswith("/"):
            command, argument = _parse_command(task)
            if command in EXIT_COMMANDS:
                break
            if command in {"help", "h", "?"}:
                _print_help(console)
                continue
            if command == "undo":
                _handle_undo(undo_stack, repo, session, console, session_store)
                continue
            if command == "status":
                _print_status(
                    console,
                    repo=repo,
                    session=session,
                    provider=active_provider,
                    model=active_model,
                    effort=active_effort,
                )
                continue
            if command in {"sessions", "history"}:
                _print_sessions(console, session_store, repo, current=session.id)
                continue
            if command == "resume":
                resumed = _resume_session(
                    console,
                    session_store,
                    repo,
                    current=session,
                    session_id=argument,
                )
                if resumed is not None:
                    session = resumed
                    undo_stack.clear()
                    _print_resume_header(session, console)
                continue
            if command == "fork":
                session = _fork_session(console, session, session_store)
                undo_stack.clear()
                continue
            if command == "login":
                try:
                    login = configure_provider(console)
                except KeyboardInterrupt:
                    console.print("\n[dim]Login cancelled.[/dim]")
                    continue
                if login is not None:
                    provider_changed = active_provider != login.provider
                    if login.provider == "openai":
                        active_config = replace(
                            active_config,
                            default_provider=login.provider,
                            openai=login.provider_config,
                        )
                    else:
                        active_config = replace(
                            active_config,
                            default_provider=login.provider,
                            anthropic=login.provider_config,
                        )
                    active_provider = login.provider
                    if provider_changed:
                        active_model = None
                        active_effort = None
                        console.print(
                            "[yellow]No model is selected for this provider.[/yellow] "
                            "[dim]Run /model before sending a request.[/dim]"
                        )
                continue
            if command == "model":
                try:
                    selection = _choose_model(
                        console,
                        active_config,
                        argument=argument,
                        provider=active_provider,
                        model=active_model,
                        effort=active_effort,
                    )
                except KeyboardInterrupt:
                    console.print("\n[dim]Model selection cancelled.[/dim]")
                    continue
                if selection is not None:
                    active_provider = selection.provider
                    active_model = selection.model
                    active_effort = selection.reasoning_effort
                    _print_model_selection(console, selection)
                continue
            if command == "effort":
                valid_effort, parsed_effort = _parse_effort(argument)
                if argument and valid_effort:
                    active_effort = parsed_effort
                    console.print(
                        f"[green]Reasoning effort:[/green] {active_effort or 'provider default'}"
                    )
                else:
                    allowed = ", ".join(e or "default" for e in EFFORT_LEVELS)
                    console.print(f"[yellow]Usage:[/yellow] /effort <{allowed}>")
                continue

            console.print(
                f"[yellow]Unknown command:[/yellow] /{command or argument} "
                "[dim](use /help)[/dim]"
            )
            continue

        if getattr(active_config, active_provider, None) is None:
            console.print(
                f"[yellow]{active_provider.title()} is not configured.[/yellow] "
                "[dim]Run /login to add a model provider before sending a request.[/dim]"
            )
            continue
        if active_model is None:
            console.print(
                f"[yellow]No model is configured for {active_provider}.[/yellow] "
                "[dim]Run /model before sending a request.[/dim]"
            )
            continue

        pending.clear()
        on_event, renderer = make_progress_renderer(console, max_turns=max_turns)
        active[:] = [renderer]
        on_event(
            AgentEvent(
                kind="status",
                detail=f"starting request · {active_provider} / {active_model}",
                meta={"phase": "setup", "provider": active_provider, "model": active_model},
            )
        )
        try:
            result = run_task(
                task,
                repo,
                replace(
                    active_config,
                    default_provider=active_provider,
                    default_model=active_model,
                    default_reasoning_effort=active_effort,
                ),
                mode=mode,
                dry_run=False,
                max_turns=max_turns,
                trace_store=trace_store,
                provider=active_provider,
                model=active_model,
                reasoning_effort=active_effort,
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


def _parse_command(text: str) -> tuple[str, str]:
    body = text[1:].strip()
    command, separator, argument = body.partition(" ")
    return command.lower(), argument.strip() if separator else ""


def _print_welcome(console: Console) -> None:
    cat = Text(" /\\_/\\\n( o.o )\n > ^ <", style="dark_orange")
    console.print(cat)


def _print_help(console: Console) -> None:
    table = Table.grid(padding=(0, 2))
    table.add_column(style="cyan", no_wrap=True)
    table.add_column(style="dim")
    for command, detail in (
        ("/login", "configure an OpenAI or Anthropic-compatible provider"),
        ("/model [model]", "choose model and reasoning effort"),
        ("/effort <level>", "set effort without changing the model"),
        ("/status", "show repository, session, model, and effort"),
        ("/sessions", "list recent sessions"),
        ("/resume [id]", "switch to a prior session"),
        ("/fork", "branch this conversation into a new session"),
        ("/undo", "reverse the latest change applied in this process"),
        ("/help", "show commands"),
        ("/quit", "leave QQCode"),
    ):
        table.add_row(command, detail)
    console.print(table)


def _print_status(
    console: Console,
    *,
    repo: Path,
    session: SessionRecord,
    provider: str,
    model: str | None,
    effort: str | None,
) -> None:
    table = Table.grid(padding=(0, 2))
    table.add_column(style="dim")
    table.add_column()
    table.add_row("repo", str(repo.resolve()))
    table.add_row("session", session.short_id)
    table.add_row("turns", str(len(session.turns)))
    table.add_row("provider", provider)
    table.add_row("model", model or "not configured")
    table.add_row("effort", effort or "provider default")
    console.print(table)


def _print_sessions(
    console: Console,
    session_store: SessionStore | None,
    repo: Path,
    *,
    current: str,
) -> None:
    if session_store is None:
        console.print("[yellow]Session persistence is unavailable.[/yellow]")
        return
    sessions = [s for s in session_store.recent() if s.repo == str(repo.resolve())]
    if not sessions:
        console.print("[dim]No saved sessions.[/dim]")
        return
    table = Table(show_header=True, header_style="bold")
    table.add_column("Session")
    table.add_column("Turns", justify="right")
    table.add_column("Updated")
    for item in sessions:
        label = f"{item.short_id} *" if item.id == current else item.short_id
        table.add_row(label, str(len(item.turns)), item.updated_at[:19])
    console.print(table)


def _resume_session(
    console: Console,
    session_store: SessionStore | None,
    repo: Path,
    *,
    current: SessionRecord,
    session_id: str,
) -> SessionRecord | None:
    if session_store is None:
        console.print("[yellow]Session persistence is unavailable.[/yellow]")
        return None

    try:
        if session_id:
            found = session_store.load(session_id)
        else:
            found = next(
                (
                    item
                    for item in session_store.recent()
                    if item.repo == str(repo.resolve()) and item.id != current.id
                ),
                None,
            )
    except ValueError as exc:
        console.print(f"[yellow]Cannot resume:[/yellow] {exc}")
        return None

    if found is None:
        detail = f" {session_id}" if session_id else ""
        console.print(f"[yellow]No resumable session{detail}.[/yellow]")
        return None
    if found.repo != str(repo.resolve()):
        console.print("[yellow]That session belongs to a different repository.[/yellow]")
        return None
    if found.id == current.id:
        console.print("[dim]That session is already active.[/dim]")
        return None
    session_store.save(current)
    return found


def _fork_session(
    console: Console,
    session: SessionRecord,
    session_store: SessionStore | None,
) -> SessionRecord:
    forked = SessionRecord(
        repo=session.repo,
        base_commit=session.base_commit,
        turns=copy.deepcopy(session.turns),
    )
    if session_store is not None:
        session_store.save(session)
        session_store.save(forked)
    console.print(
        f"[green]Forked session[/green] [dim]{session.short_id} → {forked.short_id}[/dim]"
    )
    return forked


def _choose_model(
    console: Console,
    config: Config,
    *,
    argument: str,
    provider: str,
    model: str | None,
    effort: str | None,
) -> ModelSelection | None:
    if not argument:
        return select_model(
            console,
            config,
            current_provider=provider,
            current_model=model,
            current_effort=effort,
        )

    requested = argument.strip()
    if requested.lower() in {"default", "defaults"}:
        console.print(
            "[yellow]A model must be selected explicitly.[/yellow] "
            "[dim]Use /model and choose a model from the list.[/dim]"
        )
        return None

    requested_provider = provider
    requested_model = requested
    if ":" in requested:
        prefix, candidate = requested.split(":", 1)
        if prefix in {"anthropic", "openai"} and candidate:
            requested_provider, requested_model = prefix, candidate
    else:
        for candidate_provider, models in KNOWN_MODELS.items():
            if requested in models:
                requested_provider = candidate_provider
                break

    if getattr(config, requested_provider) is None:
        console.print(
            f"[yellow]{requested_provider} is not configured.[/yellow] "
            "[dim]Add its API key before selecting this model.[/dim]"
        )
        return None
    return ModelSelection(
        requested_provider,
        requested_model,
        effort,
        persisted=False,
    )


def _parse_effort(value: str) -> tuple[bool, str | None]:
    normalized = value.strip().lower()
    if normalized in {"default", "none"}:
        return True, None
    if normalized in {effort for effort in EFFORT_LEVELS if effort is not None}:
        return True, normalized
    return False, None


def _print_model_selection(console: Console, selection: ModelSelection) -> None:
    scope = "default" if selection.persisted else "this session"
    console.print(
        f"[green]Model:[/green] {selection.model} "
        f"[dim]({selection.provider}; {scope})[/dim]"
    )
    console.print(
        f"[green]Reasoning effort:[/green] "
        f"{selection.reasoning_effort or 'provider default'}"
    )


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
        if result.escalated_from_fastpath:
            label = "Escalated to Full Agent"
        elif result.verification_status == "verified":
            label = "Verified and applied"
        elif result.verification_status == "review_only":
            label = "Applied after review"
        elif result.verification_status == "verification_unavailable":
            label = "Verification unavailable · Full Agent applied"
        else:
            label = "Applied"
        console.print(
            f"[green]✅ {label}[/green] [dim]({result.mode_used}, "
            f"{len(result.changed_files)} file(s))[/dim]"
        )
    elif outcome == "answered":
        console.print(
            "[green]Answered[/green] [dim](no repository changes)[/dim]"
        )
        if result.reasoning:
            console.print(result.reasoning)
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

    icons = {
        "accepted": "[green]✓[/green]",
        "answered": "[cyan]·[/cyan]",
        "rejected": "[yellow]✗[/yellow]",
        "failed": "[red]![/red]",
        "interrupted": "[dim]~[/dim]",
    }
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
        f"[dim]Resume with:[/dim] qqcodecli --resume {session.short_id}"
    )
