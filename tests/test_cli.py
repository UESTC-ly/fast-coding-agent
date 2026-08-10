"""CLI wiring tests for the conversational startup path.

The splash and REPL have their own behavior tests.  These checks cover the
seam in ``cli.run``: when the splash is eligible, whether it may prompt, and
which configuration reaches the REPL afterward.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import typer

import qqcode.cli as cli
import qqcode.repl as repl
import qqcode.splash as splash
from qqcode.config import Config, ProviderConfig


class _Store:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


def _config(provider: str = "anthropic", model: str | None = None) -> Config:
    return Config(
        anthropic=ProviderConfig(api_key="test"),
        openai=ProviderConfig(api_key="test"),
        default_provider=provider,
        default_model=model,
    )


@pytest.fixture
def chat_wiring(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Config, _Store, _Store, list[dict[str, Any]]]:
    initial = _config()
    trace_store = _Store()
    session_store = _Store()
    repl_calls: list[dict[str, Any]] = []

    monkeypatch.setattr(
        cli.Config, "from_env", classmethod(lambda _cls: initial)
    )
    monkeypatch.setattr(
        cli.TraceStore,
        "for_repo",
        classmethod(lambda _cls, _repo: trace_store),
    )
    monkeypatch.setattr(
        cli.SessionStore,
        "for_repo",
        classmethod(lambda _cls, _repo: session_store),
    )
    monkeypatch.setattr(cli, "_resolve_session", lambda *_args, **_kwargs: None)

    def capture_repl(repo: Path, config: Config, **kwargs: Any) -> None:
        repl_calls.append({"repo": repo, "config": config, **kwargs})

    monkeypatch.setattr(repl, "run_repl", capture_repl)
    return initial, trace_store, session_store, repl_calls


def _run_chat(repo: Path, *, provider: str = "", model: str = "") -> None:
    ctx = SimpleNamespace(invoked_subcommand=None)
    with pytest.raises(typer.Exit) as raised:
        cli.run(
            ctx=ctx,  # type: ignore[arg-type]
            repo=repo,
            chat=True,
            provider=provider,
            model=model,
        )
    assert raised.value.exit_code == 0


@pytest.mark.parametrize(
    ("provider", "model"),
    [("openai", ""), ("", "gpt-test")],
)
def test_explicit_provider_or_model_skips_splash(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    chat_wiring: tuple[Config, _Store, _Store, list[dict[str, Any]]],
    provider: str,
    model: str,
) -> None:
    initial, trace_store, session_store, repl_calls = chat_wiring

    def unexpected_splash(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("explicit provider/model must bypass the splash")

    monkeypatch.setattr(splash, "show_splash", unexpected_splash)

    _run_chat(tmp_path, provider=provider, model=model)

    assert repl_calls[0]["config"] is initial
    assert repl_calls[0]["provider"] == (provider or None)
    assert repl_calls[0]["model"] == (model or None)
    assert trace_store.closed
    assert session_store.closed


def test_non_tty_marks_splash_non_interactive(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    chat_wiring: tuple[Config, _Store, _Store, list[dict[str, Any]]],
) -> None:
    initial, trace_store, session_store, repl_calls = chat_wiring
    seen: dict[str, Any] = {}

    def capture_splash(_console: Any, **kwargs: Any) -> None:
        seen.update(kwargs)

    monkeypatch.setattr(splash, "show_splash", capture_splash)
    monkeypatch.setattr(cli.sys, "stdin", SimpleNamespace(isatty=lambda: False))

    _run_chat(tmp_path)

    assert seen["interactive"] is False
    assert seen["shell_env"] is cli.SHELL_ENV
    assert repl_calls[0]["config"] is initial
    assert trace_store.closed
    assert session_store.closed


def test_splash_configuration_replaces_initial_config_for_repl(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    chat_wiring: tuple[Config, _Store, _Store, list[dict[str, Any]]],
) -> None:
    initial, trace_store, session_store, repl_calls = chat_wiring
    changed = _config(provider="openai", model="menu-model")
    seen: dict[str, Any] = {}

    def change_config(_console: Any, **kwargs: Any) -> Config:
        seen.update(kwargs)
        return changed

    monkeypatch.setattr(splash, "show_splash", change_config)
    monkeypatch.setattr(cli.sys, "stdin", SimpleNamespace(isatty=lambda: True))

    _run_chat(tmp_path)

    assert initial is not changed
    assert seen["interactive"] is True
    assert seen["repo"] == tmp_path.resolve()
    assert seen["shell_env"] is cli.SHELL_ENV
    assert repl_calls[0]["config"] is changed
    assert trace_store.closed
    assert session_store.closed
