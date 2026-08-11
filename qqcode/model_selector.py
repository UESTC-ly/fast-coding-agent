"""Keyboard-driven model selection for the REPL's `/model` command."""

from __future__ import annotations

import os
import select
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from rich.console import Console, Group, RenderableType
from rich.live import Live
from rich.table import Table
from rich.text import Text

from qqcode.config import Config
from qqcode.splash import KNOWN_MODELS, write_global_env

EFFORT_LEVELS: tuple[str | None, ...] = (None, "low", "medium", "high", "xhigh")

KeyReader = Callable[[], str]


@dataclass(frozen=True)
class ModelChoice:
    """One selectable provider/model pair."""

    provider: str
    model: str
    label: str
    note: str


@dataclass(frozen=True)
class ModelSelection:
    """Selection returned to the REPL."""

    provider: str
    model: str
    reasoning_effort: str | None
    persisted: bool


def available_choices(config: Config) -> list[ModelChoice]:
    """Build choices only for providers with configured credentials."""
    out: list[ModelChoice] = []
    for provider in ("anthropic", "openai"):
        if getattr(config, provider) is None:
            continue
        out.extend(
            ModelChoice(
                provider=provider,
                model=model,
                label=model,
                note=f"{provider}; pins fast, balanced, and deep",
            )
            for model in KNOWN_MODELS.get(provider, ())
        )
    return out


def _with_current_custom_model(
    choices: list[ModelChoice], provider: str, model: str | None
) -> list[ModelChoice]:
    if model is None or any(c.provider == provider and c.model == model for c in choices):
        return choices
    return [
        *choices,
        ModelChoice(
            provider=provider,
            model=model,
            label=model,
            note=f"{provider}; current custom model",
        ),
    ]


def _initial_index(choices: list[ModelChoice], provider: str, model: str | None) -> int:
    for index, choice in enumerate(choices):
        if choice.provider == provider and choice.model == model:
            return index
    for index, choice in enumerate(choices):
        if choice.provider == provider:
            return index
    return 0


def _effort_index(effort: str | None) -> int:
    try:
        return EFFORT_LEVELS.index(effort)
    except ValueError:
        return 0


def _render_selector(
    choices: list[ModelChoice], selected: int, effort: str | None
) -> RenderableType:
    title = Text("Select model", style="bold bright_blue")
    subtitle = Text(
        "Up/down selects a model; left/right adjusts reasoning effort when supported.",
        style="dim",
    )

    table = Table.grid(padding=(0, 1))
    table.add_column(width=2)
    table.add_column(width=3, justify="right", style="dim")
    table.add_column(min_width=24)
    table.add_column(style="dim")
    for index, choice in enumerate(choices):
        active = index == selected
        marker = "›" if active else " "
        label_style = "bold green" if active else ""
        table.add_row(
            Text(marker, style="bold bright_blue"),
            f"{index + 1}.",
            Text(choice.label, style=label_style),
            choice.note,
        )

    shown_effort = effort or "provider default"
    effort_line = Text()
    effort_line.append("● ", style="dark_orange")
    effort_line.append(f"{shown_effort} effort", style="bold")
    effort_line.append("  ←/→", style="dim")

    footer = Text("Enter: save default   s: this session   Esc: cancel", style="dim")
    return Group(title, subtitle, Text(), table, Text(), effort_line, Text(), footer)


def _read_raw_key(stream: TextIO) -> str:
    """Read one terminal key without adding a dependency."""
    try:
        import termios
        import tty
    except ImportError:
        return ""

    fd = stream.fileno()
    previous = termios.tcgetattr(fd)
    try:
        # TCSAFLUSH discards already-queued keystrokes, which makes quick arrow
        # presses disappear between iterations. TCSANOW changes mode without
        # consuming pending input.
        tty.setraw(fd, termios.TCSANOW)
        first = os.read(fd, 1)
        if not first:
            return "esc"
        if first == b"\x03":
            raise KeyboardInterrupt
        if first in {b"\r", b"\n"}:
            return "enter"
        if first in {b"s", b"S"}:
            return "session"
        if first != b"\x1b":
            return first.decode(errors="ignore").lower()

        ready, _, _ = select.select([fd], [], [], 0.05)
        if not ready:
            return "esc"
        second = os.read(fd, 1)
        if second != b"[":
            return "esc"
        ready, _, _ = select.select([fd], [], [], 0.05)
        if not ready:
            return "esc"
        return {
            b"A": "up",
            b"B": "down",
            b"C": "right",
            b"D": "left",
        }.get(os.read(fd, 1), "esc")
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, previous)


def terminal_key_reader(
    console: Console,
    *,
    fallback_prompt: str = "[dim]model key (up/down/left/right/s/enter/esc):[/dim] ",
) -> str:
    """Read arrows on a TTY, with a line-based fallback for redirected input."""
    if sys.stdin.isatty():
        try:
            key = _read_raw_key(sys.stdin)
        except (OSError, ValueError):
            key = ""
        if key:
            return key
    answer = console.input(fallback_prompt)
    normalized = answer.strip().lower()
    return normalized if normalized else "enter"


def _persist(selection: ModelSelection, *, env_path: Path | None = None) -> Path:
    updates = {
        "DEFAULT_PROVIDER": selection.provider,
        "DEFAULT_MODEL": selection.model,
        "DEFAULT_REASONING_EFFORT": selection.reasoning_effort or "",
    }
    target = write_global_env(updates, path=env_path)
    for key, value in updates.items():
        if value:
            os.environ[key] = value
        else:
            os.environ.pop(key, None)
    return target


def select_model(
    console: Console,
    config: Config,
    *,
    current_provider: str,
    current_model: str | None,
    current_effort: str | None,
    key_reader: KeyReader | None = None,
    env_path: Path | None = None,
) -> ModelSelection | None:
    """Run the model picker and return a session/default selection."""
    choices = _with_current_custom_model(available_choices(config), current_provider, current_model)
    if not choices:
        console.print("[red]No configured model provider is available.[/red]")
        return None

    selected = _initial_index(choices, current_provider, current_model)
    effort_index = _effort_index(current_effort)
    read_key = key_reader or (lambda: terminal_key_reader(console))
    persist = False

    with Live(
        _render_selector(choices, selected, EFFORT_LEVELS[effort_index]),
        console=console,
        auto_refresh=False,
        transient=True,
    ) as live:
        live.refresh()
        while True:
            key = read_key().lower()
            if key == "up":
                selected = (selected - 1) % len(choices)
            elif key == "down":
                selected = (selected + 1) % len(choices)
            elif key == "left":
                effort_index = max(0, effort_index - 1)
            elif key == "right":
                effort_index = min(len(EFFORT_LEVELS) - 1, effort_index + 1)
            elif key == "enter":
                persist = True
                break
            elif key in {"session", "s"}:
                break
            elif key in {"esc", "escape", "q"}:
                return None
            live.update(
                _render_selector(choices, selected, EFFORT_LEVELS[effort_index]),
                refresh=True,
            )

    choice = choices[selected]
    selection = ModelSelection(
        provider=choice.provider,
        model=choice.model,
        reasoning_effort=EFFORT_LEVELS[effort_index],
        persisted=False,
    )
    if not persist:
        return selection

    try:
        target = _persist(selection, env_path=env_path)
    except OSError as exc:
        console.print(f"[yellow]Default was not saved:[/yellow] {type(exc).__name__}: {exc}")
        console.print("[dim]Using the selection for this session only.[/dim]")
        return selection

    console.print(f"[green]Saved as default[/green] [dim]{target}[/dim]")
    return ModelSelection(
        provider=selection.provider,
        model=selection.model,
        reasoning_effort=selection.reasoning_effort,
        persisted=True,
    )
