"""Keyboard model selector tests; no real terminal or provider calls."""

from __future__ import annotations

import io
import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from rich.console import Console

from qqcode.config import Config, ProviderConfig
from qqcode.model_selector import available_choices, select_model
from qqcode.splash import KNOWN_MODELS, parse_env_file


def _config(*, anthropic: bool = True, openai: bool = True) -> Config:
    return Config(
        anthropic=ProviderConfig(api_key="a") if anthropic else None,
        openai=ProviderConfig(api_key="o") if openai else None,
        default_provider="openai" if openai else "anthropic",
    )


def _console() -> Console:
    return Console(file=io.StringIO(), force_terminal=False, width=120)


def _keys(*values: str) -> Iterator[str]:
    return iter(values)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("DEFAULT_PROVIDER", "DEFAULT_MODEL", "DEFAULT_REASONING_EFFORT"):
        monkeypatch.delenv(key, raising=False)


def test_choices_only_include_configured_providers() -> None:
    choices = available_choices(_config(anthropic=False))
    assert {choice.provider for choice in choices} == {"openai"}


def test_choices_never_offer_unconfigured_provider_defaults() -> None:
    choices = available_choices(_config())
    assert choices
    assert all(choice.model is not None for choice in choices)


def test_arrows_change_model_and_effort_for_this_session() -> None:
    keys = _keys("down", "right", "session")
    selection = select_model(
        _console(),
        _config(),
        current_provider="openai",
        current_model=KNOWN_MODELS["openai"][0],
        current_effort="medium",
        key_reader=lambda: next(keys),
    )

    assert selection is not None
    assert selection.model == KNOWN_MODELS["openai"][1]
    assert selection.reasoning_effort == "high"
    assert selection.persisted is False


def test_right_arrow_reaches_xhigh() -> None:
    keys = _keys("right", "session")
    selection = select_model(
        _console(),
        _config(),
        current_provider="openai",
        current_model=KNOWN_MODELS["openai"][0],
        current_effort="high",
        key_reader=lambda: next(keys),
    )
    assert selection is not None
    assert selection.reasoning_effort == "xhigh"


def test_arrows_change_effort_for_anthropic() -> None:
    keys = _keys("right", "session")
    selection = select_model(
        _console(),
        _config(),
        current_provider="anthropic",
        current_model=KNOWN_MODELS["anthropic"][0],
        current_effort="high",
        key_reader=lambda: next(keys),
    )
    assert selection is not None
    assert selection.reasoning_effort == "xhigh"


def test_escape_cancels_without_a_selection() -> None:
    assert (
        select_model(
            _console(),
            _config(),
            current_provider="openai",
            current_model=None,
            current_effort=None,
            key_reader=lambda: "esc",
        )
        is None
    )


def test_enter_persists_provider_model_and_effort(tmp_path: Path) -> None:
    target = tmp_path / "env"
    selection = select_model(
        _console(),
        _config(),
        current_provider="openai",
        current_model=KNOWN_MODELS["openai"][0],
        current_effort="high",
        key_reader=lambda: "enter",
        env_path=target,
    )

    assert selection is not None
    assert selection.persisted is True
    assert parse_env_file(target) == {
        "DEFAULT_PROVIDER": "openai",
        "DEFAULT_MODEL": KNOWN_MODELS["openai"][0],
        "DEFAULT_REASONING_EFFORT": "high",
    }
    assert os.environ["DEFAULT_REASONING_EFFORT"] == "high"


def test_enter_persists_anthropic_effort(tmp_path: Path) -> None:
    target = tmp_path / "env"
    selection = select_model(
        _console(),
        _config(),
        current_provider="anthropic",
        current_model=KNOWN_MODELS["anthropic"][0],
        current_effort="medium",
        key_reader=lambda: "enter",
        env_path=target,
    )

    assert selection is not None
    assert selection.reasoning_effort == "medium"
    assert parse_env_file(target) == {
        "DEFAULT_PROVIDER": "anthropic",
        "DEFAULT_MODEL": KNOWN_MODELS["anthropic"][0],
        "DEFAULT_REASONING_EFFORT": "medium",
    }


def test_enter_without_a_current_model_persists_the_first_provider_model(
    tmp_path: Path,
) -> None:
    target = tmp_path / "env"
    target.write_text(
        "DEFAULT_PROVIDER=openai\n"
        "DEFAULT_MODEL=old\n"
        "DEFAULT_REASONING_EFFORT=high\n"
    )
    os.environ["DEFAULT_MODEL"] = "old"
    os.environ["DEFAULT_REASONING_EFFORT"] = "high"

    selection = select_model(
        _console(),
        _config(),
        current_provider="openai",
        current_model=None,
        current_effort=None,
        key_reader=lambda: "enter",
        env_path=target,
    )

    assert selection is not None
    parsed = parse_env_file(target)
    assert parsed["DEFAULT_MODEL"] == KNOWN_MODELS["openai"][0]
    assert parsed["DEFAULT_REASONING_EFFORT"] == ""
    assert os.environ["DEFAULT_MODEL"] == KNOWN_MODELS["openai"][0]
    assert "DEFAULT_REASONING_EFFORT" not in os.environ
