"""CLI wiring tests for the unified interactive startup path.

The splash and REPL have their own behavior tests.  These checks cover the
seam in ``cli.run``: when the splash is eligible, whether it may prompt, and
which configuration reaches the REPL afterward.
"""

from __future__ import annotations

import io
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
import typer
from rich.console import Console

import qqcode.cli as cli
import qqcode.repl as repl
import qqcode.splash as splash
from qqcode.config import Config, ProviderConfig
from qqcode.models.protocol import CostLedger
from qqcode.orchestrator import RunResult


class _Store:
    def __init__(self) -> None:
        self.closed = False
        self.saved: list[object] = []

    def save(self, record: object) -> None:
        self.saved.append(record)

    def close(self) -> None:
        self.closed = True


def _config(provider: str = "anthropic", model: str | None = "test-model") -> Config:
    return Config(
        anthropic=ProviderConfig(api_key="test"),
        openai=ProviderConfig(api_key="test"),
        default_provider=provider,
        default_model=model,
    )


@pytest.fixture
def interactive_wiring(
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


def _run_interactive(
    repo: Path,
    *,
    provider: str = "",
    model: str = "",
    effort: str = "",
) -> None:
    ctx = SimpleNamespace(invoked_subcommand=None)
    with pytest.raises(typer.Exit) as raised:
        cli.run(
            ctx=ctx,  # type: ignore[arg-type]
            repo=repo,
            provider=provider,
            model=model,
            effort=effort,
        )
    assert raised.value.exit_code == 0


@pytest.mark.parametrize(
    ("provider", "model", "effort"),
    [("openai", "", ""), ("", "gpt-test", ""), ("", "", "high")],
)
def test_explicit_model_configuration_skips_splash(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    interactive_wiring: tuple[Config, _Store, _Store, list[dict[str, Any]]],
    provider: str,
    model: str,
    effort: str,
) -> None:
    initial, trace_store, session_store, repl_calls = interactive_wiring

    def unexpected_splash(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("explicit model configuration must bypass the splash")

    monkeypatch.setattr(splash, "show_splash", unexpected_splash)

    _run_interactive(tmp_path, provider=provider, model=model, effort=effort)

    assert repl_calls[0]["config"] is initial
    assert repl_calls[0]["provider"] == (provider or None)
    assert repl_calls[0]["model"] == (model or None)
    assert repl_calls[0]["reasoning_effort"] == (effort or None)
    assert trace_store.closed
    assert session_store.closed


def test_startup_panel_is_display_only(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    interactive_wiring: tuple[Config, _Store, _Store, list[dict[str, Any]]],
) -> None:
    initial, trace_store, session_store, repl_calls = interactive_wiring
    seen: dict[str, Any] = {}

    def capture_splash(_console: Any, **kwargs: Any) -> None:
        seen.update(kwargs)

    monkeypatch.setattr(splash, "show_splash", capture_splash)
    _run_interactive(tmp_path)

    assert seen["shell_env"] is cli.SHELL_ENV
    assert seen["repo"] == tmp_path.resolve()
    assert seen["config"] is initial
    assert seen["mode"] == "auto"
    assert repl_calls[0]["config"] is initial
    assert repl_calls[0]["show_brand"] is False
    assert trace_store.closed
    assert session_store.closed


def test_interactive_startup_without_credentials_still_reaches_login_capable_repl(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    interactive_wiring: tuple[Config, _Store, _Store, list[dict[str, Any]]],
) -> None:
    _initial, trace_store, session_store, repl_calls = interactive_wiring
    empty = Config(anthropic=None, openai=None, default_provider="anthropic")
    monkeypatch.setattr(
        cli.Config, "from_env", classmethod(lambda _cls: empty)
    )
    monkeypatch.setattr(splash, "show_splash", lambda *_args, **_kwargs: None)

    _run_interactive(tmp_path)

    assert repl_calls[0]["config"] is empty
    assert trace_store.closed
    assert session_store.closed


def test_one_shot_without_credentials_fails_with_login_instruction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = io.StringIO()
    test_console = Console(file=output, force_terminal=False, width=100)
    monkeypatch.setattr(cli, "console", test_console)
    monkeypatch.setattr(
        cli.Config,
        "from_env",
        classmethod(
            lambda _cls: Config(
                anthropic=None,
                openai=None,
                default_provider="anthropic",
            )
        ),
    )
    mocked_run_task = Mock()
    monkeypatch.setattr(cli, "run_task", mocked_run_task)

    with pytest.raises(typer.Exit) as raised:
        cli.run(
            ctx=SimpleNamespace(invoked_subcommand=None),  # type: ignore[arg-type]
            task="do something",
            repo=tmp_path,
        )

    assert raised.value.exit_code == 1
    mocked_run_task.assert_not_called()
    assert "qqcodecli" in output.getvalue()
    assert "/login" in output.getvalue()


def test_startup_does_not_consume_the_first_request(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The first prompt belongs to the Agent, not to startup configuration."""
    output = io.StringIO()
    scripted = iter(["hello", "/quit"])
    test_console = Console(file=output, force_terminal=False, width=100)
    test_console.input = lambda *_args, **_kwargs: next(scripted)  # type: ignore[method-assign]
    trace_store = _Store()
    session_store = _Store()

    monkeypatch.setattr(cli, "console", test_console)
    monkeypatch.setattr(
        cli.Config, "from_env", classmethod(lambda _cls: _config())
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
    mocked_run_task = Mock(
        return_value=RunResult(
            success=True,
            mode_used="fullagent",
            finish_reason="direct_response",
            changed_files=frozenset(),
            reasoning="Hello.",
            ledger=CostLedger(),
        )
    )
    monkeypatch.setattr(repl, "run_task", mocked_run_task)

    _run_interactive(tmp_path)

    assert mocked_run_task.call_args.args[0] == "hello"
    assert trace_store.closed
    assert session_store.closed


def test_one_shot_direct_response_is_not_reported_as_committed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    output = io.StringIO()
    monkeypatch.setattr(
        cli, "console", Console(file=output, force_terminal=False, width=100)
    )
    result = RunResult(
        success=True,
        mode_used="fullagent",
        finish_reason="direct_response",
        changed_files=frozenset(),
        reasoning="Hello from QQCode.",
        ledger=CostLedger(),
    )

    cli._display_result(result)  # noqa: SLF001

    rendered = output.getvalue()
    assert "Answer" in rendered
    assert "Hello from QQCode." in rendered
    assert "committed to repo" not in rendered


def test_one_shot_direct_response_is_not_truncated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    output = io.StringIO()
    monkeypatch.setattr(
        cli, "console", Console(file=output, force_terminal=False, width=100)
    )
    response = "x" * 600
    cli._display_result(  # noqa: SLF001
        RunResult(
            success=True,
            mode_used="fullagent",
            finish_reason="direct_response",
            changed_files=frozenset(),
            reasoning=response,
            ledger=CostLedger(),
        )
    )

    rendered = "".join(output.getvalue().splitlines())
    assert response in rendered
