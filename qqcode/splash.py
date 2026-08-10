"""Startup panel and model-configuration menu.

Two problems this solves, both about *where a setting came from*:

- Typing `--provider openai --model gpt-5.6-sol` on every invocation, or
  hand-editing a .env, is the only way to pick a model. The menu writes the
  choice once, to the global config.
- A setting can arrive from four places with different precedence, and the
  wrong one silently wins. Showing the effective value without its origin is
  what makes that confusing, so every line here is labelled with its source.

Precedence, highest first:

1. A shell variable (`export DEFAULT_MODEL=...`). `Config._load_dotenv` only
   writes keys absent from `os.environ`, so an exported value beats every file.
2. A project `.env` in the cwd or a parent.
3. The global `~/.config/qqcode/env`.
4. The adapters' per-tier defaults, when `DEFAULT_MODEL` is unset.

The menu writes only the global file. Writing the project `.env` would edit a
file under version control that outranks the global one, so the next run in a
different directory would silently behave differently.

Origin detection needs `os.environ` as it looked *before* any dotenv load,
because `_load_dotenv` mutates it — after that, a file value and a shell value
are indistinguishable. Callers pass that snapshot in; `cli.py` takes it as its
first action.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from qqcode.config import GLOBAL_CONFIG_DIR, GLOBAL_ENV_FILENAME, Config
from qqcode.models.anthropic_adapter import TIER_MODELS as ANTHROPIC_TIERS
from qqcode.models.openai_adapter import TIER_MODELS as OPENAI_TIERS
from qqcode.models.protocol import ModelTier

# Keys the menu is allowed to write. Deliberately excludes API keys: a menu that
# echoes or rewrites credentials is a way to leak them into a terminal log.
MANAGED_KEYS = ("DEFAULT_PROVIDER", "DEFAULT_MODEL")

# Verified against the gateway on 2026-08-09. `gpt-5.6` returns 404 ("当前模型或
# 商家不支持请求中的能力") and `o1` returned 503 for hours, so neither is offered:
# a menu that lists a model which cannot answer is worse than a shorter menu.
KNOWN_MODELS: dict[str, tuple[str, ...]] = {
    "anthropic": ("claude-opus-5", "claude-sonnet-5"),
    "openai": ("gpt-5.6-sol", "gpt-5.6-luna", "gpt-5.6-terra"),
}

TIER_DEFAULTS: dict[str, dict[ModelTier, str]] = {
    "anthropic": ANTHROPIC_TIERS,
    "openai": OPENAI_TIERS,
}

# Typed at the splash prompt to open the menu.
MENU_KEYS = frozenset({"m", "M"})

_FILE_MODE = 0o600  # the env file sits next to credentials; keep it user-only
_DIR_MODE = 0o700


@dataclass(frozen=True)
class Setting:
    """One resolved configuration value and where it came from.

    Args:
        key: Environment variable name.
        value: The effective value, or "" when unset everywhere.
        origin: Human-readable source — "shell", a file path, or "default".
    """

    key: str
    value: str
    origin: str

    @property
    def is_set(self) -> bool:
        return bool(self.value)


def parse_env_file(path: Path) -> dict[str, str]:
    """Read `KEY=value` pairs from an env file, or `{}` when it is unreadable.

    Mirrors `Config._load_dotenv`'s parsing so origin detection agrees with what
    actually got loaded. Duplicated rather than imported because that function
    writes to `os.environ` as a side effect and returns nothing.

    An unreadable file yields `{}` rather than raising: a splash panel must not
    be the thing that stops the tool from starting.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return {}

    out: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if value and value[0] in {'"', "'"} and value[0] == value[-1]:
            value = value[1:-1]
        if key:
            out[key] = value
    return out


def find_project_env(start: Path | None = None) -> Path | None:
    """The nearest `.env` at or above `start`, or None.

    Matches `Config._find_dotenv`'s walk so the panel names the same file the
    loader used.
    """
    cwd = start or Path.cwd()
    for parent in [cwd, *cwd.parents]:
        candidate = parent / ".env"
        if candidate.is_file():
            return candidate
    return None


def global_env_path() -> Path:
    """Where the menu writes."""
    return GLOBAL_CONFIG_DIR / GLOBAL_ENV_FILENAME


def resolve_setting(
    key: str,
    *,
    shell_env: dict[str, str],
    project_env: Path | None,
    global_env: Path,
    default: str = "",
) -> Setting:
    """Resolve `key` to its effective value and origin.

    Args:
        shell_env: `os.environ` as it was before any dotenv load. A key present
            here came from the shell and outranks every file.
        default: Reported when the key is set nowhere, with origin "default".
    """
    if key in shell_env and shell_env[key].strip():
        return Setting(key, shell_env[key].strip(), "shell")

    if project_env is not None:
        value = parse_env_file(project_env).get(key, "").strip()
        if value:
            return Setting(key, value, str(project_env))

    value = parse_env_file(global_env).get(key, "").strip()
    if value:
        return Setting(key, value, str(global_env))

    return Setting(key, default, "default")


def describe_config(
    *,
    shell_env: dict[str, str] | None = None,
    cwd: Path | None = None,
) -> dict[str, Setting]:
    """Resolve every managed key, keyed by name.

    Args:
        shell_env: Pre-dotenv `os.environ` snapshot. Defaults to the live
            `os.environ`, which over-reports "shell" once a dotenv has loaded —
            correct only when called before `Config.from_env()`.
    """
    env = dict(os.environ) if shell_env is None else shell_env
    project = find_project_env(cwd)
    glob = global_env_path()
    return {
        key: resolve_setting(
            key,
            shell_env=env,
            project_env=project,
            global_env=glob,
            default="anthropic" if key == "DEFAULT_PROVIDER" else "",
        )
        for key in MANAGED_KEYS
    }


def merge_env_text(existing: str, updates: dict[str, str]) -> str:
    """Return `existing` with `updates` applied, preserving unrelated lines.

    Rewrites a key in place when present and appends it otherwise, so comments,
    ordering, and unmanaged keys (including credentials) survive untouched.

    Repeated keys are collapsed to the first occurrence. `_load_dotenv` honours
    whichever it reads first, so leaving a later duplicate behind would show a
    value in the file that has no effect.
    """
    lines = existing.splitlines()
    out: list[str] = []
    written: set[str] = set()

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            out.append(line)
            continue

        key = stripped.partition("=")[0].strip()
        if key not in updates:
            out.append(line)
            continue
        if key in written:
            continue  # shadowed duplicate; drop it
        out.append(f"{key}={updates[key]}")
        written.add(key)

    missing = [k for k in updates if k not in written]
    if missing:
        if out and out[-1].strip():
            out.append("")
        out.append("# written by qqcodecli model configuration")
        out.extend(f"{k}={updates[k]}" for k in missing)

    return "\n".join(out) + "\n"


def write_global_env(updates: dict[str, str], *, path: Path | None = None) -> Path:
    """Apply `updates` to the global env file and return its path.

    Read-modify-write so existing credentials are preserved. The file is created
    user-only, since it lives beside API keys.

    Raises:
        OSError: The directory or file could not be written. Surfaced rather
            than swallowed — a menu that silently fails to save is worse than
            one that errors, because the next run looks unchanged for no
            visible reason.
    """
    target = path or global_env_path()
    target.parent.mkdir(parents=True, exist_ok=True, mode=_DIR_MODE)

    existing = ""
    if target.is_file():
        try:
            existing = target.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            existing = ""

    target.write_text(merge_env_text(existing, updates), encoding="utf-8")
    os.chmod(target, _FILE_MODE)
    return target


def render_panel(
    settings: dict[str, Setting],
    console: Console,
    *,
    repo: Path | None = None,
) -> None:
    """Print the startup panel: effective provider, model, and their origins."""
    provider = settings["DEFAULT_PROVIDER"]
    model = settings["DEFAULT_MODEL"]

    table = Table.grid(padding=(0, 2))
    table.add_column(style="dim")
    table.add_column()
    table.add_column(style="dim")

    table.add_row("provider", f"[cyan]{provider.value}[/cyan]", f"from {provider.origin}")

    if model.is_set:
        table.add_row("model", f"[cyan]{model.value}[/cyan]", f"from {model.origin}")
        table.add_row("", "[dim]pins fast/balanced/deep to this one model[/dim]", "")
    else:
        tiers = TIER_DEFAULTS.get(provider.value, {})
        table.add_row("model", "[dim]per-tier defaults[/dim]", "DEFAULT_MODEL unset")
        for tier in ModelTier:
            name = tiers.get(tier, "?")
            table.add_row("", f"[dim]{tier.value:<9}[/dim] {name}", "")

    if repo is not None:
        table.add_row("repo", str(repo), "")

    console.print()
    console.print(Panel(table, title="[bold]qqcodecli[/bold]", border_style="cyan", expand=False))

    if provider.origin == "shell" or model.origin == "shell":
        console.print(
            "[yellow]Note:[/yellow] [dim]a shell variable is in effect and outranks "
            "both config files. Menu changes will not take effect in this shell "
            "until you unset it.[/dim]"
        )


def _prompt_choice(
    console: Console, prompt: str, options: list[tuple[str, str]]
) -> str | None:
    """Ask the user to pick one option by number. None means cancelled."""
    console.print()
    console.print(f"[bold]{prompt}[/bold]")
    for i, (label, note) in enumerate(options, start=1):
        suffix = f" [dim]{note}[/dim]" if note else ""
        shown = label or "[dim](none)[/dim]"
        console.print(f"  [cyan]{i}[/cyan]. {shown}{suffix}")
    console.print("  [dim]enter to cancel[/dim]")

    answer = console.input("[bold cyan]›[/bold cyan] ").strip()
    if not answer:
        return None
    if not answer.isdigit():
        console.print("[yellow]Not a number. Cancelled.[/yellow]")
        return None
    index = int(answer)
    if not 1 <= index <= len(options):
        console.print("[yellow]Out of range. Cancelled.[/yellow]")
        return None
    return options[index - 1][0]


def run_menu(
    settings: dict[str, Setting],
    console: Console,
    *,
    env_path: Path | None = None,
) -> dict[str, str] | None:
    """Ask for a provider and model, write them, and return what was written.

    Returns None when the user cancelled or the write failed, so the caller can
    skip reloading configuration.
    """
    provider = _prompt_choice(
        console,
        "Provider",
        [
            ("anthropic", "claude-*"),
            ("openai", "gpt-*"),
        ],
    )
    if provider is None:
        console.print("[dim]Unchanged.[/dim]")
        return None

    tiers = TIER_DEFAULTS.get(provider, {})
    tier_note = " / ".join(f"{t.value}={tiers.get(t, '?')}" for t in ModelTier)
    model_options: list[tuple[str, str]] = [
        (name, "pins all three tiers") for name in KNOWN_MODELS.get(provider, ())
    ]
    model_options.append(("", f"per-tier defaults: {tier_note}"))

    model = _prompt_choice(console, f"Model for {provider}", model_options)
    if model is None:
        console.print("[dim]Unchanged.[/dim]")
        return None

    updates = {"DEFAULT_PROVIDER": provider, "DEFAULT_MODEL": model}

    try:
        written_to = write_global_env(updates, path=env_path)
    except OSError as exc:
        console.print(f"[red]Could not save:[/red] {type(exc).__name__}: {exc}")
        return None

    # Applied to this process too, so the choice takes effect now rather than on
    # the next launch. `_load_dotenv` would not overwrite an existing key.
    for key, value in updates.items():
        if value:
            os.environ[key] = value
        else:
            os.environ.pop(key, None)

    console.print()
    console.print(f"[green]Saved[/green] [dim]{written_to}[/dim]")
    shown = model or "per-tier defaults"
    console.print(f"[dim]provider={provider}  model={shown}[/dim]")
    if model:
        console.print(
            "[dim]This pins fast, balanced, and deep to the same model. "
            "Proxied endpoints usually need that, since per-tier names like "
            f"{tiers.get(ModelTier.BALANCED, 'gpt-5')} often do not resolve there.[/dim]"
        )
    return updates


def show_splash(
    console: Console,
    *,
    shell_env: dict[str, str] | None = None,
    repo: Path | None = None,
    cwd: Path | None = None,
    interactive: bool = True,
    env_path: Path | None = None,
) -> Config | None:
    """Show the panel, optionally run the menu, and reload config if it changed.

    Args:
        interactive: False skips the prompt entirely, for non-TTY use.
        env_path: Override the global env file, for tests.

    Returns:
        A freshly loaded `Config` when the user changed something, else None so
        the caller keeps the one it already built.
    """
    settings = describe_config(shell_env=shell_env, cwd=cwd)
    render_panel(settings, console, repo=repo)

    if not interactive:
        return None

    console.print(
        "[dim]press [/dim][cyan]m[/cyan][dim] to change the model, "
        "enter to continue[/dim]"
    )
    try:
        answer = console.input("[bold cyan]›[/bold cyan] ").strip()
    except (EOFError, KeyboardInterrupt):
        console.print()
        return None

    if answer not in MENU_KEYS:
        return None

    updates = run_menu(settings, console, env_path=env_path)
    if updates is None:
        return None

    # Re-resolved from the live environment, which `run_menu` just updated, so
    # the second panel shows what the session will actually use.
    render_panel(describe_config(shell_env=None, cwd=cwd), console, repo=repo)
    return Config.from_env()
