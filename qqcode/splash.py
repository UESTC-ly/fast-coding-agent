"""Startup panel and persistent model-configuration helpers.

Two problems this solves, both about *where a setting came from*:

- Model choices made through the REPL's `/model` command can be persisted to
  the global config without hand-editing an env file.
- A setting can arrive from four places with different precedence, and the
  wrong one silently wins. Showing the effective value without its origin is
  what makes that confusing, so every line here is labelled with its source.

Precedence, highest first:

1. A shell variable (`export DEFAULT_MODEL=...`), which beats every file.
2. A project `.env` in the cwd or a parent.
3. The global `~/.config/qqcode/env`.
4. No model. Execution remains blocked until `/model` selects one.

The menu writes only the global file. Writing the project `.env` would edit a
file under version control that outranks the global one, so the next run in a
different directory would silently behave differently.

Origin detection uses `os.environ` as it looked when the CLI started so later
interactive `/login` and `/model` changes do not get mislabeled as shell input.
"""

from __future__ import annotations

import os
import tempfile
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from qqcode.config import GLOBAL_CONFIG_DIR, GLOBAL_ENV_FILENAME, Config

# Keys the menu is allowed to write. Deliberately excludes API keys: a menu that
# echoes or rewrites credentials is a way to leak them into a terminal log.
MANAGED_KEYS = (
    "DEFAULT_PROVIDER",
    "DEFAULT_MODEL",
    "DEFAULT_REASONING_EFFORT",
)

# Verified against the gateway on 2026-08-09. `gpt-5.6` returns 404 ("当前模型或
# 商家不支持请求中的能力") and `o1` returned 503 for hours, so neither is offered:
# a menu that lists a model which cannot answer is worse than a shorter menu.
KNOWN_MODELS: dict[str, tuple[str, ...]] = {
    "anthropic": ("claude-opus-5", "claude-sonnet-5"),
    "openai": ("gpt-5.6-sol", "gpt-5.6-luna", "gpt-5.6-terra"),
}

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

    Mirrors `Config._read_dotenv`'s parsing so origin detection agrees with the
    configuration loader. It remains local so a startup panel can treat an
    unreadable file as absent instead of stopping the CLI.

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
        shell_env: `os.environ` as captured when the CLI started. A key present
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
        shell_env: Startup `os.environ` snapshot. Defaults to the live
            environment, which is suitable only before interactive commands
            alter provider or model settings.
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
        out.append("# managed by qqcodecli")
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
        except UnicodeDecodeError as exc:
            raise OSError(f"configuration file is not valid UTF-8: {target}") from exc

    content = merge_env_text(existing, updates)
    fd, temporary_name = tempfile.mkstemp(
        dir=target.parent,
        prefix=f".{target.name}.",
        text=True,
    )
    temporary = Path(temporary_name)
    try:
        os.fchmod(fd, _FILE_MODE)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(target)
        os.chmod(target, _FILE_MODE)
    except BaseException:
        # `fdopen` owns the descriptor after it succeeds. Closing an already
        # closed descriptor is harmlessly avoided by checking it here.
        with suppress(OSError):
            os.close(fd)
        temporary.unlink(missing_ok=True)
        raise
    return target


def _display_origin(origin: str) -> str:
    if origin in {"default", "shell"}:
        return "built-in defaults" if origin == "default" else "shell environment"
    try:
        relative = Path(origin).expanduser().relative_to(Path.home())
    except ValueError:
        return origin
    return str(Path("~") / relative)


def _configuration_origin(settings: dict[str, Setting]) -> str:
    """Summarize setting provenance without repeating the same path per row."""
    origins = list(
        dict.fromkeys(
            setting.origin
            for setting in settings.values()
            if setting.is_set and setting.origin != "default"
        )
    )
    if not origins:
        return "built-in defaults"
    if len(origins) == 1:
        return _display_origin(origins[0])
    if "shell" in origins:
        return "mixed (shell and config file)"
    return "mixed config files"


def _configured_providers(config: Config | None) -> str:
    if config is None:
        return "not inspected"
    labels = []
    for name, label in (("openai", "OpenAI"), ("anthropic", "Anthropic")):
        ready = getattr(config, name) is not None
        state = "[green]ready[/green]" if ready else "[dim]not configured[/dim]"
        labels.append(f"{label} {state}")
    return "  ".join(labels)


def render_panel(
    settings: dict[str, Setting],
    console: Console,
    *,
    repo: Path | None = None,
    config: Config | None = None,
    mode: str = "auto",
) -> None:
    """Print a compact startup dashboard without exposing credentials."""
    provider = settings["DEFAULT_PROVIDER"]
    model = settings["DEFAULT_MODEL"]
    effort = settings["DEFAULT_REASONING_EFFORT"]

    details = Table.grid(padding=(0, 2))
    details.add_column(style="dim", no_wrap=True)
    details.add_column()

    provider_label = {
        "openai": "OpenAI-compatible",
        "anthropic": "Anthropic-compatible",
    }.get(provider.value, provider.value)
    details.add_row("provider", f"[cyan]{provider_label}[/cyan]")

    if model.is_set:
        details.add_row("model", f"[cyan]{model.value}[/cyan] [dim](all tiers)[/dim]")
    else:
        details.add_row(
            "model",
            "[yellow]not configured[/yellow] [dim](use /model)[/dim]",
        )

    details.add_row(
        "effort",
        f"[cyan]{effort.value}[/cyan]" if effort.is_set else "[dim]provider default[/dim]",
    )
    details.add_row("routing", mode)
    if repo is not None:
        details.add_row("repo", str(repo))
    details.add_row("providers", _configured_providers(config))
    details.add_row("config", _configuration_origin(settings))

    cat = Text(" /\\_/\\\n( o.o )\n > ^ <", style="dark_orange")
    layout = Table.grid(padding=(0, 3))
    layout.add_column(no_wrap=True)
    layout.add_column()
    layout.add_row(cat, details)
    layout.add_row(
        "",
        Text("/login credentials   /model model & effort   /help commands", style="dim"),
    )

    console.print()
    console.print(
        Panel(
            layout,
            title="[bold cyan]QQCode Agent[/bold cyan]",
            border_style="cyan",
            expand=False,
            padding=(1, 2),
        )
    )

    if any(setting.origin == "shell" for setting in settings.values()):
        console.print(
            "[yellow]Note:[/yellow] [dim]a shell variable is in effect and outranks "
            "both config files. Values saved by /login or /model will not take "
            "effect in this shell until you unset the override.[/dim]"
        )


def show_splash(
    console: Console,
    *,
    shell_env: dict[str, str] | None = None,
    repo: Path | None = None,
    cwd: Path | None = None,
    config: Config | None = None,
    mode: str = "auto",
) -> None:
    """Show effective startup configuration without reading from stdin.

    The first input after launch belongs to the Agent. Provider credentials and
    model defaults are changed later through `/login` and `/model`.
    """
    settings = describe_config(shell_env=shell_env, cwd=cwd)
    if (
        config is not None
        and settings["DEFAULT_PROVIDER"].origin == "default"
        and config.default_provider != settings["DEFAULT_PROVIDER"].value
    ):
        settings["DEFAULT_PROVIDER"] = Setting(
            "DEFAULT_PROVIDER", config.default_provider, "default"
        )
    if config is not None:
        effective = {
            "DEFAULT_PROVIDER": config.default_provider,
            "DEFAULT_MODEL": config.default_model or "",
            "DEFAULT_REASONING_EFFORT": config.default_reasoning_effort or "",
        }
        for key, value in effective.items():
            if settings[key].value != value:
                settings[key] = Setting(key, value, "default")
    render_panel(settings, console, repo=repo, config=config, mode=mode)
