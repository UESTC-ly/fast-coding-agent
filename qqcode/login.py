"""Interactive provider configuration for the packaged CLI.

`/login` writes credentials to the user-level QQCode env file. It never calls a
provider: saving configuration and proving that an endpoint accepts it are two
different operations, and an automatic probe would create an unexpected billed
request.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from rich.console import Console, Group
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from qqcode.config import ProviderConfig
from qqcode.model_selector import terminal_key_reader
from qqcode.splash import global_env_path, parse_env_file, write_global_env

ProviderName = Literal["openai", "anthropic"]
ProviderKeyReader = Callable[[], str]

_PROVIDER_FIELDS: dict[ProviderName, tuple[str, str, str]] = {
    "openai": ("OpenAI-compatible", "OPENAI_API_KEY", "OPENAI_BASE_URL"),
    "anthropic": ("Anthropic-compatible", "ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL"),
}
_PROVIDER_OPTIONS: tuple[ProviderName, ...] = ("openai", "anthropic")


@dataclass(frozen=True)
class LoginResult:
    """A saved provider configuration ready for immediate session use."""

    provider: ProviderName
    provider_config: ProviderConfig
    path: Path
    model_reset: bool = False


def _render_provider_selector(selected: int) -> Panel:
    table = Table.grid(padding=(0, 2))
    table.add_column(width=2)
    table.add_column()
    for index, provider in enumerate(_PROVIDER_OPTIONS):
        active = index == selected
        marker = "\u203a" if active else " "
        label = _PROVIDER_FIELDS[provider][0]
        table.add_row(
            Text(marker, style="bold bright_blue"),
            Text(label, style="bold green" if active else ""),
        )
    footer = Text("\u2191/\u2193 select   Enter: continue   Esc: cancel", style="dim")
    return Panel(
        Group(table, Text(), footer),
        title="[bold]Connect a model provider[/bold]",
        expand=False,
    )


def _choose_provider(
    console: Console,
    *,
    key_reader: ProviderKeyReader | None = None,
) -> ProviderName | None:
    selected = 0
    read_key = key_reader or (
        lambda: terminal_key_reader(
            console,
            fallback_prompt="[dim]provider key (up/down/enter/esc):[/dim] ",
        )
    )
    cancelled = False

    with Live(
        _render_provider_selector(selected),
        console=console,
        auto_refresh=False,
        transient=True,
    ) as live:
        live.refresh()
        while True:
            key = read_key().lower()
            if key == "up":
                selected = (selected - 1) % len(_PROVIDER_OPTIONS)
            elif key == "down":
                selected = (selected + 1) % len(_PROVIDER_OPTIONS)
            elif key == "enter":
                break
            elif key in {"esc", "escape", "q"}:
                cancelled = True
                break
            live.update(_render_provider_selector(selected), refresh=True)

    if cancelled:
        console.print("[dim]Login cancelled.[/dim]")
        return None
    return _PROVIDER_OPTIONS[selected]


def _validate_base_url(value: str) -> str:
    """Return a valid HTTP(S) base URL, or raise a user-facing ValueError."""
    if not value:
        return ""
    if "\n" in value or "\r" in value:
        raise ValueError("Base URL must be one line")
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Base URL must start with http:// or https:// and include a host")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Base URL must not contain credentials")
    if any(character.isspace() for character in parsed.netloc):
        raise ValueError("Base URL host cannot contain whitespace")
    return value


def _prompt_base_url(console: Console, current: str) -> str:
    if current:
        prompt = f"[bold]Base URL[/bold] [dim]({current}; Enter keeps it, - uses provider default)[/dim] "
    else:
        prompt = "[bold]Base URL[/bold] [dim](Enter uses provider default)[/dim] "

    while True:
        entered = console.input(prompt).strip()
        candidate = "" if entered == "-" else (entered or current)
        try:
            return _validate_base_url(candidate)
        except ValueError as exc:
            console.print(f"[yellow]{exc}.[/yellow]")


def _prompt_api_key(console: Console, current: str) -> str | None:
    details = "visible; paste is supported"
    if current:
        details += "; Enter keeps the saved key"
    entered = console.input(f"[bold]API key[/bold] [dim]({details})[/dim] ").strip()
    api_key = entered or current
    if not api_key:
        console.print("[yellow]An API key is required; nothing was saved.[/yellow]")
        return None
    if "\n" in api_key or "\r" in api_key:
        console.print("[yellow]API key must be one line; nothing was saved.[/yellow]")
        return None
    return api_key


def configure_provider(
    console: Console,
    *,
    provider: str | None = None,
    env_path: Path | None = None,
    provider_key_reader: ProviderKeyReader | None = None,
) -> LoginResult | None:
    """Prompt for and persist one provider configuration.

    `provider` and `env_path` are injectable for command aliases and tests. The
    normal `/login` path asks for a provider and writes `~/.config/qqcode/env`.
    """
    if provider is None:
        selected = _choose_provider(console, key_reader=provider_key_reader)
        if selected is None:
            return None
    else:
        normalized = provider.strip().lower()
        if normalized not in _PROVIDER_FIELDS:
            raise ValueError(f"Unknown provider: {provider}")
        selected = normalized

    display_name, key_name, url_name = _PROVIDER_FIELDS[selected]
    target = env_path or global_env_path()
    existing = parse_env_file(target)

    console.print(f"\n[bold]{display_name} configuration[/bold]")
    saved_base_url = existing.get(url_name, "").strip()
    try:
        current_base_url = _validate_base_url(saved_base_url)
    except ValueError:
        current_base_url = ""
        console.print("[yellow]The saved Base URL is invalid and must be replaced.[/yellow]")
    base_url = _prompt_base_url(console, current_base_url)
    api_key = _prompt_api_key(console, existing.get(key_name, "").strip())
    if api_key is None:
        return None

    previous_provider = existing.get("DEFAULT_PROVIDER", "").strip().lower()
    model_reset = previous_provider in _PROVIDER_FIELDS and previous_provider != selected
    updates = {
        "DEFAULT_PROVIDER": selected,
        key_name: api_key,
        url_name: base_url,
    }
    if model_reset:
        # A model id and effort are provider-scoped. Carrying an OpenAI pin into
        # Anthropic (or the reverse) makes the next launch fail before routing.
        updates["DEFAULT_MODEL"] = ""
        updates["DEFAULT_REASONING_EFFORT"] = ""
    try:
        written = write_global_env(updates, path=target)
    except OSError as exc:
        console.print(f"[red]Configuration was not saved:[/red] {type(exc).__name__}: {exc}")
        return None

    # Use the new values immediately. The returned ProviderConfig is still the
    # authoritative input for this REPL; updating the environment keeps helper
    # code in the same process consistent with it.
    for name, value in updates.items():
        if value:
            os.environ[name] = value
        else:
            os.environ.pop(name, None)

    summary = Table.grid(padding=(0, 2))
    summary.add_column(style="dim")
    summary.add_column()
    summary.add_row("provider", display_name)
    summary.add_row("endpoint", base_url or "provider default")
    if model_reset:
        summary.add_row("model", "not configured")
    summary.add_row("config", str(written))
    console.print(
        Panel(summary, title="[bold green]Configuration saved[/bold green]", expand=False)
    )
    console.print(
        "[dim]The credential is active for this session. The connection will be "
        "checked on your next request.[/dim]"
    )
    if model_reset:
        console.print("[dim]Run /model to select a model before sending a request.[/dim]")
    return LoginResult(
        provider=selected,
        provider_config=ProviderConfig(api_key=api_key, base_url=base_url or None),
        path=written,
        model_reset=model_reset,
    )
