"""Splash panel and model-configuration menu tests.

These never touch the real `~/.config/qqcode`: every test that writes redirects
`splash.global_env_path` to a tmp_path, or passes `env_path=` explicitly.

The properties worth holding are about *precedence and preservation*, not about
which words the panel prints:

- a shell variable must be reported as coming from the shell, because it
  outranks both files and a menu change will not appear to take effect
- a project `.env` must outrank the global file
- writing must not destroy credentials that share the file
"""

from __future__ import annotations

import io
import os
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console

from qqcode import splash
from qqcode.splash import (
    Setting,
    describe_config,
    merge_env_text,
    parse_env_file,
    render_panel,
    resolve_setting,
    write_global_env,
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """`run_menu` writes into `os.environ`; leaking that would order-couple tests."""
    for var in ("DEFAULT_PROVIDER", "DEFAULT_MODEL"):
        monkeypatch.delenv(var, raising=False)


@pytest.fixture
def console() -> Console:
    """A console that renders into memory.

    `width` is pinned because the panel's table would otherwise wrap according to
    the developer's terminal, making assertions on its text flaky.
    """
    return Console(file=io.StringIO(), width=100, force_terminal=False)


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# --------------------------------------------------------------------------
# parsing
# --------------------------------------------------------------------------


class TestParseEnvFile:
    def test_reads_key_value_pairs(self, tmp_path: Path) -> None:
        env = _write(tmp_path / "env", "DEFAULT_PROVIDER=openai\nDEFAULT_MODEL=gpt-5.6-sol\n")
        assert parse_env_file(env) == {
            "DEFAULT_PROVIDER": "openai",
            "DEFAULT_MODEL": "gpt-5.6-sol",
        }

    def test_skips_comments_and_blanks(self, tmp_path: Path) -> None:
        env = _write(tmp_path / "env", "# a comment\n\nDEFAULT_PROVIDER=openai\n")
        assert parse_env_file(env) == {"DEFAULT_PROVIDER": "openai"}

    def test_strips_matching_quotes(self, tmp_path: Path) -> None:
        env = _write(tmp_path / "env", 'DEFAULT_MODEL="gpt-5.6-luna"\n')
        assert parse_env_file(env) == {"DEFAULT_MODEL": "gpt-5.6-luna"}

    def test_missing_file_yields_empty_not_error(self, tmp_path: Path) -> None:
        """A splash panel must never be the reason the tool fails to start."""
        assert parse_env_file(tmp_path / "absent") == {}

    def test_unreadable_file_yields_empty_not_error(self, tmp_path: Path) -> None:
        """A directory where a file was expected raises OSError on read."""
        target = tmp_path / "isdir"
        target.mkdir()
        assert parse_env_file(target) == {}


# --------------------------------------------------------------------------
# origin resolution — the reason this module exists
# --------------------------------------------------------------------------


class TestResolveSetting:
    def test_shell_wins_over_both_files(self, tmp_path: Path) -> None:
        """`_load_dotenv` skips keys already in os.environ, so an exported value
        beats every file. Reporting the file's value would tell the user their
        config is active while it is being ignored."""
        project = _write(tmp_path / "proj" / ".env", "DEFAULT_MODEL=from-project\n")
        glob = _write(tmp_path / "global" / "env", "DEFAULT_MODEL=from-global\n")

        got = resolve_setting(
            "DEFAULT_MODEL",
            shell_env={"DEFAULT_MODEL": "from-shell"},
            project_env=project,
            global_env=glob,
        )
        assert got == Setting("DEFAULT_MODEL", "from-shell", "shell")

    def test_project_wins_over_global(self, tmp_path: Path) -> None:
        project = _write(tmp_path / "proj" / ".env", "DEFAULT_MODEL=from-project\n")
        glob = _write(tmp_path / "global" / "env", "DEFAULT_MODEL=from-global\n")

        got = resolve_setting(
            "DEFAULT_MODEL", shell_env={}, project_env=project, global_env=glob
        )
        assert got.value == "from-project"
        assert got.origin == str(project)

    def test_global_used_when_no_project_env(self, tmp_path: Path) -> None:
        glob = _write(tmp_path / "global" / "env", "DEFAULT_MODEL=from-global\n")

        got = resolve_setting(
            "DEFAULT_MODEL", shell_env={}, project_env=None, global_env=glob
        )
        assert got.value == "from-global"
        assert got.origin == str(glob)

    def test_default_reported_when_set_nowhere(self, tmp_path: Path) -> None:
        got = resolve_setting(
            "DEFAULT_PROVIDER",
            shell_env={},
            project_env=None,
            global_env=tmp_path / "absent",
            default="anthropic",
        )
        assert got == Setting("DEFAULT_PROVIDER", "anthropic", "default")
        assert got.is_set

    def test_empty_shell_value_falls_through_to_files(self, tmp_path: Path) -> None:
        """An exported but empty `DEFAULT_MODEL=` means unset, matching config.py's
        treatment of a bare `DEFAULT_MODEL=` in a file."""
        glob = _write(tmp_path / "global" / "env", "DEFAULT_MODEL=from-global\n")

        got = resolve_setting(
            "DEFAULT_MODEL",
            shell_env={"DEFAULT_MODEL": "   "},
            project_env=None,
            global_env=glob,
        )
        assert got.value == "from-global"

    def test_empty_file_value_falls_through(self, tmp_path: Path) -> None:
        project = _write(tmp_path / "proj" / ".env", "DEFAULT_MODEL=\n")
        glob = _write(tmp_path / "global" / "env", "DEFAULT_MODEL=from-global\n")

        got = resolve_setting(
            "DEFAULT_MODEL", shell_env={}, project_env=project, global_env=glob
        )
        assert got.value == "from-global"


class TestDescribeConfig:
    def test_resolves_every_managed_key(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        glob = _write(tmp_path / "global" / "env", "DEFAULT_PROVIDER=openai\n")
        monkeypatch.setattr(splash, "global_env_path", lambda: glob)

        settings = describe_config(shell_env={}, cwd=tmp_path / "nowhere")

        assert set(settings) == {"DEFAULT_PROVIDER", "DEFAULT_MODEL"}
        assert settings["DEFAULT_PROVIDER"].value == "openai"
        # An unset model is not an error; it means the per-tier defaults apply.
        assert settings["DEFAULT_MODEL"].value == ""
        assert settings["DEFAULT_MODEL"].origin == "default"

    def test_provider_defaults_to_anthropic(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Mirrors config.py:80's `os.getenv("DEFAULT_PROVIDER", "anthropic")`."""
        monkeypatch.setattr(splash, "global_env_path", lambda: tmp_path / "absent")
        settings = describe_config(shell_env={}, cwd=tmp_path / "nowhere")
        assert settings["DEFAULT_PROVIDER"] == Setting(
            "DEFAULT_PROVIDER", "anthropic", "default"
        )


# --------------------------------------------------------------------------
# writing — must not destroy credentials
# --------------------------------------------------------------------------


class TestMergeEnvText:
    def test_rewrites_existing_key_in_place(self) -> None:
        existing = "DEFAULT_PROVIDER=anthropic\nDEFAULT_MODEL=old\n"
        got = merge_env_text(existing, {"DEFAULT_MODEL": "new"})
        assert "DEFAULT_MODEL=new" in got
        assert "DEFAULT_MODEL=old" not in got
        assert "DEFAULT_PROVIDER=anthropic" in got

    def test_preserves_unrelated_keys_and_comments(self) -> None:
        """The global file holds API keys. Losing them to a menu write would be
        the worst possible outcome of changing a model."""
        existing = (
            "# my config\n"
            "ANTHROPIC_API_KEY=sk-ant-REDACTED\n"
            "OPENAI_BASE_URL=https://example.invalid/v1\n"
            "DEFAULT_MODEL=old\n"
        )
        got = merge_env_text(existing, {"DEFAULT_MODEL": "new"})
        assert "# my config" in got
        assert "ANTHROPIC_API_KEY=sk-ant-REDACTED" in got
        assert "OPENAI_BASE_URL=https://example.invalid/v1" in got

    def test_appends_key_that_was_absent(self) -> None:
        got = merge_env_text("ANTHROPIC_API_KEY=sk-ant-REDACTED\n", {"DEFAULT_MODEL": "new"})
        assert "ANTHROPIC_API_KEY=sk-ant-REDACTED" in got
        assert "DEFAULT_MODEL=new" in got

    def test_collapses_duplicate_keys(self) -> None:
        """`_load_dotenv` honours the first occurrence, so a surviving second one
        would show a value in the file that has no effect."""
        existing = "DEFAULT_MODEL=first\nDEFAULT_MODEL=second\n"
        got = merge_env_text(existing, {"DEFAULT_MODEL": "new"})
        assert got.count("DEFAULT_MODEL=") == 1
        assert "DEFAULT_MODEL=new" in got

    def test_empty_value_is_written_as_bare_key(self) -> None:
        """Choosing per-tier defaults clears DEFAULT_MODEL, and config.py treats a
        bare `DEFAULT_MODEL=` as unset."""
        got = merge_env_text("DEFAULT_MODEL=pinned\n", {"DEFAULT_MODEL": ""})
        assert "DEFAULT_MODEL=" in got
        assert "pinned" not in got

    def test_result_ends_with_newline(self) -> None:
        assert merge_env_text("", {"DEFAULT_MODEL": "x"}).endswith("\n")

    def test_empty_input_produces_parseable_output(self, tmp_path: Path) -> None:
        text = merge_env_text(
            "", {"DEFAULT_PROVIDER": "openai", "DEFAULT_MODEL": "gpt-5.6-sol"}
        )
        env = _write(tmp_path / "env", text)
        assert parse_env_file(env) == {
            "DEFAULT_PROVIDER": "openai",
            "DEFAULT_MODEL": "gpt-5.6-sol",
        }


class TestWriteGlobalEnv:
    def test_creates_file_and_parent(self, tmp_path: Path) -> None:
        target = tmp_path / "cfg" / "qqcode" / "env"
        written = write_global_env({"DEFAULT_PROVIDER": "openai"}, path=target)
        assert written == target
        assert parse_env_file(target)["DEFAULT_PROVIDER"] == "openai"

    def test_file_is_user_only(self, tmp_path: Path) -> None:
        """It sits beside API keys."""
        target = tmp_path / "env"
        write_global_env({"DEFAULT_PROVIDER": "openai"}, path=target)
        assert target.stat().st_mode & 0o777 == 0o600

    def test_round_trip_preserves_credentials(self, tmp_path: Path) -> None:
        target = _write(tmp_path / "env", "ANTHROPIC_API_KEY=sk-ant-REDACTED\n")
        write_global_env({"DEFAULT_MODEL": "gpt-5.6-luna"}, path=target)

        parsed = parse_env_file(target)
        assert parsed["ANTHROPIC_API_KEY"] == "sk-ant-REDACTED"
        assert parsed["DEFAULT_MODEL"] == "gpt-5.6-luna"

    def test_repeated_writes_do_not_accumulate_keys(self, tmp_path: Path) -> None:
        target = tmp_path / "env"
        for model in ("gpt-5.6-sol", "gpt-5.6-luna", "gpt-5.6-terra"):
            write_global_env({"DEFAULT_MODEL": model}, path=target)

        assert target.read_text().count("DEFAULT_MODEL=") == 1
        assert parse_env_file(target)["DEFAULT_MODEL"] == "gpt-5.6-terra"


# --------------------------------------------------------------------------
# panel and menu
# --------------------------------------------------------------------------


class TestRenderPanel:
    def test_renders_when_model_pinned(self, console: Console) -> None:
        settings = {
            "DEFAULT_PROVIDER": Setting("DEFAULT_PROVIDER", "openai", "shell"),
            "DEFAULT_MODEL": Setting("DEFAULT_MODEL", "gpt-5.6-sol", "shell"),
        }
        render_panel(settings, console, repo=Path("/tmp/repo"))

    def test_renders_tier_defaults_when_model_unset(self, console: Console) -> None:
        settings = {
            "DEFAULT_PROVIDER": Setting("DEFAULT_PROVIDER", "anthropic", "default"),
            "DEFAULT_MODEL": Setting("DEFAULT_MODEL", "", "default"),
        }
        render_panel(settings, console)

    def test_shell_origin_produces_a_warning(self) -> None:
        """The one case where the panel must say more than the value: a shell
        variable means a menu change will look like it did nothing."""
        recorder = Console(record=True, width=100, force_terminal=False)
        settings = {
            "DEFAULT_PROVIDER": Setting("DEFAULT_PROVIDER", "openai", "shell"),
            "DEFAULT_MODEL": Setting("DEFAULT_MODEL", "", "default"),
        }
        render_panel(settings, recorder)
        assert "shell variable" in recorder.export_text()

    def test_file_origin_produces_no_warning(self, tmp_path: Path) -> None:
        recorder = Console(record=True, width=100, force_terminal=False)
        settings = {
            "DEFAULT_PROVIDER": Setting(
                "DEFAULT_PROVIDER", "openai", str(tmp_path / "env")
            ),
            "DEFAULT_MODEL": Setting("DEFAULT_MODEL", "", "default"),
        }
        render_panel(settings, recorder)
        assert "shell variable" not in recorder.export_text()


class _ScriptedConsole(Console):
    """A console whose `input` replays a fixed list of answers."""

    def __init__(self, answers: list[str]) -> None:
        super().__init__(file=io.StringIO(), width=100, force_terminal=False)
        self._answers = list(answers)
        self.prompts = 0

    def input(self, *args: Any, **kwargs: Any) -> str:  # type: ignore[override]
        self.prompts += 1
        return self._answers.pop(0) if self._answers else ""


def _default_settings() -> dict[str, Setting]:
    return {
        "DEFAULT_PROVIDER": Setting("DEFAULT_PROVIDER", "anthropic", "default"),
        "DEFAULT_MODEL": Setting("DEFAULT_MODEL", "", "default"),
    }


class TestRunMenu:
    def test_writes_chosen_provider_and_model(self, tmp_path: Path) -> None:
        target = tmp_path / "env"
        # option 2 = openai; then option 1 = its first known model
        con = _ScriptedConsole(["2", "1"])

        updates = splash.run_menu(_default_settings(), con, env_path=target)

        assert updates == {
            "DEFAULT_PROVIDER": "openai",
            "DEFAULT_MODEL": splash.KNOWN_MODELS["openai"][0],
        }
        assert parse_env_file(target)["DEFAULT_PROVIDER"] == "openai"

    def test_applies_choice_to_os_environ(self, tmp_path: Path) -> None:
        """Written but not applied would mean the choice takes effect only on the
        next launch, since `_load_dotenv` will not overwrite an existing key."""
        con = _ScriptedConsole(["2", "1"])
        splash.run_menu(_default_settings(), con, env_path=tmp_path / "env")
        assert os.environ["DEFAULT_PROVIDER"] == "openai"
        assert os.environ["DEFAULT_MODEL"] == splash.KNOWN_MODELS["openai"][0]

    def test_per_tier_option_clears_default_model(self, tmp_path: Path) -> None:
        target = tmp_path / "env"
        os.environ["DEFAULT_MODEL"] = "leftover"
        last = len(splash.KNOWN_MODELS["openai"]) + 1  # trailing "defaults" option
        con = _ScriptedConsole(["2", str(last)])

        updates = splash.run_menu(_default_settings(), con, env_path=target)

        assert updates is not None
        assert updates["DEFAULT_MODEL"] == ""
        assert "DEFAULT_MODEL" not in os.environ

    def test_blank_at_provider_cancels(self, tmp_path: Path) -> None:
        target = tmp_path / "env"
        con = _ScriptedConsole([""])
        assert splash.run_menu(_default_settings(), con, env_path=target) is None
        assert not target.exists()

    def test_blank_at_model_cancels_without_writing(self, tmp_path: Path) -> None:
        target = tmp_path / "env"
        con = _ScriptedConsole(["2", ""])
        assert splash.run_menu(_default_settings(), con, env_path=target) is None
        assert not target.exists()

    def test_non_numeric_answer_cancels(self, tmp_path: Path) -> None:
        target = tmp_path / "env"
        con = _ScriptedConsole(["banana"])
        assert splash.run_menu(_default_settings(), con, env_path=target) is None
        assert not target.exists()

    def test_out_of_range_answer_cancels(self, tmp_path: Path) -> None:
        target = tmp_path / "env"
        con = _ScriptedConsole(["99"])
        assert splash.run_menu(_default_settings(), con, env_path=target) is None
        assert not target.exists()

    def test_unwritable_path_reports_and_returns_none(self, tmp_path: Path) -> None:
        """A menu that silently fails to save is worse than one that errors: the
        next run looks unchanged for no visible reason."""
        blocker = tmp_path / "blocker"
        blocker.write_text("not a directory")
        con = _ScriptedConsole(["2", "1"])

        assert splash.run_menu(_default_settings(), con, env_path=blocker / "env") is None

    def test_only_verified_models_are_offered(self) -> None:
        """gpt-5.6 returns 404 and o1 returned 503; offering either would be a
        menu entry that cannot answer."""
        offered = {m for models in splash.KNOWN_MODELS.values() for m in models}
        assert "gpt-5.6" not in offered
        assert "o1" not in offered


def _show(console: Console, tmp_path: Path, *, interactive: bool) -> object:
    """Call show_splash with test-safe paths."""
    return splash.show_splash(
        console,
        shell_env={},
        cwd=tmp_path / "nowhere",
        interactive=interactive,
        env_path=tmp_path / "env",
    )


class TestShowSplash:
    def test_non_interactive_never_prompts(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(splash, "global_env_path", lambda: tmp_path / "absent")
        con = _ScriptedConsole([])
        assert _show(con, tmp_path, interactive=False) is None
        assert con.prompts == 0

    def test_enter_continues_without_menu(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(splash, "global_env_path", lambda: tmp_path / "absent")
        con = _ScriptedConsole([""])
        assert _show(con, tmp_path, interactive=True) is None
        assert con.prompts == 1

    def test_non_m_key_continues_without_menu(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(splash, "global_env_path", lambda: tmp_path / "absent")
        con = _ScriptedConsole(["x"])
        assert _show(con, tmp_path, interactive=True) is None
        assert con.prompts == 1

    def test_m_opens_the_menu_and_reloads_config(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """m, then provider 2, then model 1 — three prompts, and a reloaded Config
        because something changed."""
        target = tmp_path / "env"
        _write(target, "OPENAI_API_KEY=sk-REDACTED\n")
        monkeypatch.setattr(splash, "global_env_path", lambda: target)
        con = _ScriptedConsole(["m", "2", "1"])

        got = splash.show_splash(
            con,
            shell_env={},
            cwd=tmp_path / "nowhere",
            interactive=True,
            env_path=target,
        )

        assert con.prompts == 3
        assert got is not None
        assert got.default_provider == "openai"

    def test_cancelled_menu_returns_none(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(splash, "global_env_path", lambda: tmp_path / "absent")
        con = _ScriptedConsole(["m", ""])
        assert _show(con, tmp_path, interactive=True) is None
