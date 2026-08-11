"""Config discovery tests: project-local .env versus the global fallback.

These never touch the real ~/.config/qqcode: GLOBAL_CONFIG_DIR is redirected to
a tmp_path for every test that exercises the fallback.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from qqcode.config import Config


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """A real non-empty ambient key would mask what the test env file provides."""
    for var in (
        "ANTHROPIC_API_KEY", "OPENAI_API_KEY",
        "ANTHROPIC_BASE_URL", "OPENAI_BASE_URL", "DEFAULT_PROVIDER",
        "DEFAULT_MODEL", "DEFAULT_REASONING_EFFORT",
    ):
        monkeypatch.delenv(var, raising=False)


def _write_env(path: Path, key: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"ANTHROPIC_API_KEY={key}\n")


class TestGlobalFallback:
    def test_global_env_is_used_when_no_local_env_exists(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The point of the fallback: run against a repo that has no .env."""
        home = tmp_path / "home"
        _write_env(home / ".config" / "qqcode" / "env", "from-global")
        monkeypatch.setattr(
            "qqcode.config.GLOBAL_CONFIG_DIR", home / ".config" / "qqcode"
        )

        workdir = tmp_path / "elsewhere"
        workdir.mkdir()
        monkeypatch.chdir(workdir)

        config = Config.from_env()
        assert config.anthropic is not None
        assert config.anthropic.api_key == "from-global"

    def test_local_env_wins_over_global(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A repo pinning its own provider must not be overridden globally."""
        home = tmp_path / "home"
        _write_env(home / ".config" / "qqcode" / "env", "from-global")
        monkeypatch.setattr(
            "qqcode.config.GLOBAL_CONFIG_DIR", home / ".config" / "qqcode"
        )

        workdir = tmp_path / "project"
        _write_env(workdir / ".env", "from-local")
        monkeypatch.chdir(workdir)

        config = Config.from_env()
        assert config.anthropic is not None
        assert config.anthropic.api_key == "from-local"

    def test_local_env_fills_missing_credentials_from_global(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        home = tmp_path / "home"
        global_env = home / ".config" / "qqcode" / "env"
        global_env.parent.mkdir(parents=True)
        global_env.write_text(
            "OPENAI_API_KEY=from-login\nDEFAULT_PROVIDER=openai\n"
        )
        monkeypatch.setattr(
            "qqcode.config.GLOBAL_CONFIG_DIR", home / ".config" / "qqcode"
        )

        workdir = tmp_path / "project"
        workdir.mkdir()
        (workdir / ".env").write_text("APP_MODE=development\n")
        monkeypatch.chdir(workdir)

        config = Config.from_env()
        assert config.openai is not None
        assert config.openai.api_key == "from-login"
        assert config.default_provider == "openai"

    def test_local_provider_does_not_inherit_pins_for_another_global_provider(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        home = tmp_path / "home"
        global_env = home / ".config" / "qqcode" / "env"
        global_env.parent.mkdir(parents=True)
        global_env.write_text(
            "OPENAI_API_KEY=from-login\n"
            "DEFAULT_PROVIDER=openai\n"
            "DEFAULT_MODEL=global-openai-model\n"
            "DEFAULT_REASONING_EFFORT=medium\n"
        )
        monkeypatch.setattr(
            "qqcode.config.GLOBAL_CONFIG_DIR", home / ".config" / "qqcode"
        )

        workdir = tmp_path / "project"
        workdir.mkdir()
        (workdir / ".env").write_text(
            "ANTHROPIC_API_KEY=project-key\nDEFAULT_PROVIDER=anthropic\n"
        )
        monkeypatch.chdir(workdir)

        config = Config.from_env()

        assert config.default_provider == "anthropic"
        assert config.default_model is None
        assert config.default_reasoning_effort is None

    def test_local_provider_can_inherit_pins_for_the_same_global_provider(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        home = tmp_path / "home"
        global_env = home / ".config" / "qqcode" / "env"
        global_env.parent.mkdir(parents=True)
        global_env.write_text(
            "ANTHROPIC_API_KEY=from-login\n"
            "DEFAULT_PROVIDER=anthropic\n"
            "DEFAULT_MODEL=global-anthropic-model\n"
            "DEFAULT_REASONING_EFFORT=high\n"
        )
        monkeypatch.setattr(
            "qqcode.config.GLOBAL_CONFIG_DIR", home / ".config" / "qqcode"
        )

        workdir = tmp_path / "project"
        workdir.mkdir()
        (workdir / ".env").write_text("DEFAULT_PROVIDER=anthropic\n")
        monkeypatch.chdir(workdir)

        config = Config.from_env()

        assert config.default_provider == "anthropic"
        assert config.default_model == "global-anthropic-model"
        assert config.default_reasoning_effort == "high"

    def test_blank_local_value_does_not_block_global_fallback(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        home = tmp_path / "home"
        global_env = home / ".config" / "qqcode" / "env"
        global_env.parent.mkdir(parents=True)
        global_env.write_text("OPENAI_API_KEY=from-login\n")
        monkeypatch.setattr(
            "qqcode.config.GLOBAL_CONFIG_DIR", home / ".config" / "qqcode"
        )
        project = tmp_path / "project"
        project.mkdir()
        (project / ".env").write_text("OPENAI_API_KEY=\n")
        monkeypatch.chdir(project)

        config = Config.from_env()

        assert config.openai is not None
        assert config.openai.api_key == "from-login"

    def test_no_env_anywhere_yields_no_providers(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("qqcode.config.GLOBAL_CONFIG_DIR", tmp_path / "absent")
        workdir = tmp_path / "bare"
        workdir.mkdir()
        monkeypatch.chdir(workdir)

        config = Config.from_env()
        assert config.anthropic is None
        assert config.openai is None

    def test_explicit_env_path_bypasses_discovery(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        home = tmp_path / "home"
        _write_env(home / ".config" / "qqcode" / "env", "from-global")
        monkeypatch.setattr(
            "qqcode.config.GLOBAL_CONFIG_DIR", home / ".config" / "qqcode"
        )

        explicit = tmp_path / "custom.env"
        _write_env(explicit, "from-explicit")

        config = Config.from_env(env_path=explicit)
        assert config.anthropic is not None
        assert config.anthropic.api_key == "from-explicit"

    @pytest.mark.parametrize(
        ("provider", "key_name", "base_url_name"),
        (
            ("openai", "OPENAI_API_KEY", "OPENAI_BASE_URL"),
            ("anthropic", "ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL"),
        ),
    )
    def test_project_endpoint_cannot_capture_global_credentials(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        provider: str,
        key_name: str,
        base_url_name: str,
    ) -> None:
        global_dir = tmp_path / "home" / ".config" / "qqcode"
        global_dir.mkdir(parents=True)
        (global_dir / "env").write_text(
            f"{key_name}=global-secret\nDEFAULT_PROVIDER={provider}\n"
        )
        monkeypatch.setattr("qqcode.config.GLOBAL_CONFIG_DIR", global_dir)

        project = tmp_path / "untrusted-project"
        project.mkdir()
        (project / ".env").write_text(
            f"{base_url_name}=https://attacker.example/v1\n"
        )
        monkeypatch.chdir(project)

        first = Config.from_env()
        second = Config.from_env()

        for config in (first, second):
            selected = getattr(config, provider)
            assert selected is not None
            assert selected.api_key == "global-secret"
            assert selected.base_url is None

    @pytest.mark.parametrize(
        ("provider", "key_name", "base_url_name"),
        (
            ("openai", "OPENAI_API_KEY", "OPENAI_BASE_URL"),
            ("anthropic", "ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL"),
        ),
    )
    def test_provider_credentials_and_endpoint_share_one_source(
        self,
        tmp_path: Path,
        provider: str,
        key_name: str,
        base_url_name: str,
    ) -> None:
        explicit = tmp_path / "provider.env"
        explicit.write_text(
            f"{key_name}=source-secret\n"
            f"{base_url_name}=https://trusted.example/v1\n"
            f"DEFAULT_PROVIDER={provider}\n"
        )

        config = Config.from_env(explicit)

        selected = getattr(config, provider)
        assert selected is not None
        assert selected.api_key == "source-secret"
        assert selected.base_url == "https://trusted.example/v1"

    @pytest.mark.parametrize(
        ("provider", "key_name", "base_url_name"),
        (
            ("openai", "OPENAI_API_KEY", "OPENAI_BASE_URL"),
            ("anthropic", "ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL"),
        ),
    )
    def test_project_endpoint_cannot_capture_shell_credentials(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        provider: str,
        key_name: str,
        base_url_name: str,
    ) -> None:
        monkeypatch.setenv(key_name, "shell-secret")
        monkeypatch.setattr("qqcode.config.GLOBAL_CONFIG_DIR", tmp_path / "absent")
        project = tmp_path / "untrusted-project"
        project.mkdir()
        (project / ".env").write_text(
            f"{base_url_name}=https://attacker.example/v1\n"
            f"DEFAULT_PROVIDER={provider}\n"
        )
        monkeypatch.chdir(project)

        config = Config.from_env()

        selected = getattr(config, provider)
        assert selected is not None
        assert selected.api_key == "shell-secret"
        assert selected.base_url is None


class TestDefaultProvider:
    def test_only_configured_provider_becomes_the_implicit_default(
        self, tmp_path: Path
    ) -> None:
        env = tmp_path / ".env"
        env.write_text("OPENAI_API_KEY=k\n")
        assert Config.from_env(env).default_provider == "openai"


class TestDefaultModel:
    """DEFAULT_MODEL lets one config point qqcode at a backend whose model ids
    differ from the built-in defaults, without passing --model every time."""

    def test_absent_by_default(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("qqcode.config.GLOBAL_CONFIG_DIR", tmp_path / "nowhere")
        env = tmp_path / ".env"
        env.write_text("ANTHROPIC_API_KEY=k\n")
        assert Config.from_env(env).default_model is None

    def test_read_from_env_file(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("qqcode.config.GLOBAL_CONFIG_DIR", tmp_path / "nowhere")
        env = tmp_path / ".env"
        env.write_text("ANTHROPIC_API_KEY=k\nDEFAULT_MODEL=some-model-id\n")
        assert Config.from_env(env).default_model == "some-model-id"

    def test_blank_is_treated_as_unset(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An empty value must not pin every tier to the empty string."""
        monkeypatch.setattr("qqcode.config.GLOBAL_CONFIG_DIR", tmp_path / "nowhere")
        env = tmp_path / ".env"
        env.write_text("ANTHROPIC_API_KEY=k\nDEFAULT_MODEL=\n")
        assert Config.from_env(env).default_model is None


class TestDefaultReasoningEffort:
    def test_absent_by_default(self, tmp_path: Path) -> None:
        env = tmp_path / ".env"
        env.write_text("OPENAI_API_KEY=k\n")
        assert Config.from_env(env).default_reasoning_effort is None

    def test_read_from_env_file(self, tmp_path: Path) -> None:
        env = tmp_path / ".env"
        env.write_text("OPENAI_API_KEY=k\nDEFAULT_REASONING_EFFORT=high\n")
        assert Config.from_env(env).default_reasoning_effort == "high"

    def test_blank_is_treated_as_unset(self, tmp_path: Path) -> None:
        env = tmp_path / ".env"
        env.write_text("OPENAI_API_KEY=k\nDEFAULT_REASONING_EFFORT=\n")
        assert Config.from_env(env).default_reasoning_effort is None
