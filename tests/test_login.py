"""Interactive `/login` tests; no provider API calls are made."""

from __future__ import annotations

import io
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console

from qqcode.login import configure_provider
from qqcode.splash import parse_env_file


class _ScriptedConsole(Console):
    def __init__(self, answers: list[str]) -> None:
        super().__init__(file=io.StringIO(), force_terminal=False, width=120)
        self.answers = list(answers)
        self.input_options: list[dict[str, Any]] = []
        self.input_prompts: list[str] = []

    def input(self, *args: Any, **kwargs: Any) -> str:  # type: ignore[override]
        self.input_options.append(kwargs)
        self.input_prompts.append(str(args[0]) if args else "")
        return self.answers.pop(0)

    @property
    def output(self) -> str:
        return self.file.getvalue()  # type: ignore[union-attr]


def _keys(*values: str) -> Iterator[str]:
    return iter(values)


@pytest.fixture(autouse=True)
def _clean_provider_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_BASE_URL",
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
        "DEFAULT_PROVIDER",
        "DEFAULT_MODEL",
        "DEFAULT_REASONING_EFFORT",
    ):
        monkeypatch.delenv(key, raising=False)


def test_openai_login_saves_and_activates_configuration(tmp_path: Path) -> None:
    target = tmp_path / "qqcode" / "env"
    console = _ScriptedConsole(["https://gateway.example/v1", "top-secret-openai-key"])
    keys = _keys("down", "up", "enter")

    result = configure_provider(
        console,
        env_path=target,
        provider_key_reader=lambda: next(keys),
    )

    assert result is not None
    assert result.provider == "openai"
    assert result.provider_config.api_key == "top-secret-openai-key"
    assert result.provider_config.base_url == "https://gateway.example/v1"
    assert parse_env_file(target) == {
        "DEFAULT_PROVIDER": "openai",
        "OPENAI_API_KEY": "top-secret-openai-key",
        "OPENAI_BASE_URL": "https://gateway.example/v1",
    }
    assert target.stat().st_mode & 0o777 == 0o600
    assert os.environ["OPENAI_API_KEY"] == "top-secret-openai-key"
    assert all(options.get("password") is not True for options in console.input_options)
    assert any("visible; paste is supported" in prompt for prompt in console.input_prompts)
    assert "Configuration saved" in console.output
    assert "top-secret-openai-key" not in console.output
    assert "next request" in console.output


def test_anthropic_login_can_use_provider_default_endpoint(tmp_path: Path) -> None:
    target = tmp_path / "env"
    console = _ScriptedConsole(["", "anthropic-secret"])
    keys = _keys("down", "enter")

    result = configure_provider(
        console,
        env_path=target,
        provider_key_reader=lambda: next(keys),
    )

    assert result is not None
    assert result.provider == "anthropic"
    assert result.provider_config.base_url is None
    assert parse_env_file(target)["ANTHROPIC_BASE_URL"] == ""
    assert "ANTHROPIC_BASE_URL" not in os.environ


def test_invalid_base_url_is_explained_and_reprompted(tmp_path: Path) -> None:
    console = _ScriptedConsole(["gateway.example/v1", "https://gateway.example/v1", "secret"])

    result = configure_provider(console, provider="openai", env_path=tmp_path / "env")

    assert result is not None
    assert result.provider_config.base_url == "https://gateway.example/v1"
    assert "must start with http:// or https://" in console.output


def test_base_url_cannot_embed_visible_credentials(tmp_path: Path) -> None:
    console = _ScriptedConsole(["https://secret@host.example/v1", "https://host.example/v1", "key"])

    result = configure_provider(console, provider="openai", env_path=tmp_path / "env")

    assert result is not None
    assert result.provider_config.base_url == "https://host.example/v1"
    assert "must not contain credentials" in console.output


def test_invalid_saved_base_url_is_not_echoed(tmp_path: Path) -> None:
    target = tmp_path / "env"
    target.write_text(
        "DEFAULT_PROVIDER=openai\n"
        "OPENAI_API_KEY=saved-key\n"
        "OPENAI_BASE_URL=https://visible-secret@host.example/v1\n"
    )
    console = _ScriptedConsole(["https://host.example/v1", ""])

    result = configure_provider(console, provider="openai", env_path=target)

    assert result is not None
    assert "visible-secret" not in console.output
    assert "saved Base URL is invalid" in console.output


def test_switching_provider_clears_incompatible_model_defaults(tmp_path: Path) -> None:
    target = tmp_path / "env"
    target.write_text(
        "DEFAULT_PROVIDER=openai\n"
        "DEFAULT_MODEL=custom-openai-model\n"
        "DEFAULT_REASONING_EFFORT=high\n"
        "OPENAI_API_KEY=openai-key\n"
    )
    os.environ["DEFAULT_MODEL"] = "custom-openai-model"
    os.environ["DEFAULT_REASONING_EFFORT"] = "high"
    console = _ScriptedConsole(["", "anthropic-key"])

    result = configure_provider(console, provider="anthropic", env_path=target)

    assert result is not None and result.model_reset
    parsed = parse_env_file(target)
    assert parsed["DEFAULT_MODEL"] == ""
    assert parsed["DEFAULT_REASONING_EFFORT"] == ""
    assert "DEFAULT_MODEL" not in os.environ
    assert "DEFAULT_REASONING_EFFORT" not in os.environ
    assert "not configured" in console.output
    assert "Run /model" in console.output


def test_refreshing_same_provider_keeps_model_defaults(tmp_path: Path) -> None:
    target = tmp_path / "env"
    target.write_text(
        "DEFAULT_PROVIDER=openai\nDEFAULT_MODEL=custom-openai-model\nOPENAI_API_KEY=openai-key\n"
    )
    console = _ScriptedConsole(["", ""])

    result = configure_provider(console, provider="openai", env_path=target)

    assert result is not None and not result.model_reset
    assert parse_env_file(target)["DEFAULT_MODEL"] == "custom-openai-model"


def test_blank_key_keeps_an_existing_saved_credential(tmp_path: Path) -> None:
    target = tmp_path / "env"
    target.write_text(
        "DEFAULT_PROVIDER=openai\n"
        "OPENAI_API_KEY=already-saved-secret\n"
        "OPENAI_BASE_URL=https://old.example/v1\n"
    )
    console = _ScriptedConsole(["", ""])

    result = configure_provider(console, provider="openai", env_path=target)

    assert result is not None
    assert result.provider_config.api_key == "already-saved-secret"
    assert result.provider_config.base_url == "https://old.example/v1"
    assert "already-saved-secret" not in console.output


def test_escape_from_provider_picker_cancels_without_writing(tmp_path: Path) -> None:
    target = tmp_path / "env"
    console = _ScriptedConsole([])
    keys = _keys("esc")

    assert (
        configure_provider(
            console,
            env_path=target,
            provider_key_reader=lambda: next(keys),
        )
        is None
    )
    assert not target.exists()
    assert "Login cancelled" in console.output


def test_missing_first_api_key_does_not_write_partial_configuration(tmp_path: Path) -> None:
    target = tmp_path / "env"
    console = _ScriptedConsole(["", ""])

    assert configure_provider(console, provider="openai", env_path=target) is None
    assert not target.exists()
    assert "API key is required" in console.output


def test_write_failure_is_reported_without_echoing_the_key(tmp_path: Path) -> None:
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("blocked")
    console = _ScriptedConsole(["", "secret-that-must-not-print"])

    result = configure_provider(console, provider="openai", env_path=blocker / "env")

    assert result is None
    assert "Configuration was not saved" in console.output
    assert "secret-that-must-not-print" not in console.output
