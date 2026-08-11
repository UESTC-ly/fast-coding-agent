"""Configuration loader for QQCode.

Reads API credentials and base URLs from environment variables and env files.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

# Global fallback fills keys absent from the nearest project `.env`. Without it
# the bare `qqcodecli` command would only work inside a directory tree that
# happens to hold credentials, which is the wrong constraint for a tool meant
# to be pointed at arbitrary repositories.
GLOBAL_CONFIG_DIR = Path.home() / ".config" / "qqcode"
GLOBAL_ENV_FILENAME = "env"


@dataclass(frozen=True)
class ProviderConfig:
    """Configuration for one model provider."""

    api_key: str
    base_url: str | None = None


@dataclass(frozen=True)
class Config:
    """Application configuration."""

    anthropic: ProviderConfig | None
    openai: ProviderConfig | None
    default_provider: str
    debug: bool = False
    # Pins every tier to one model when set, equivalent to passing --model on
    # every invocation. Exists because a proxied or self-hosted endpoint often
    # serves a single model under its own name. None means no model has been
    # selected; the product entrypoints reject a request before building a client.
    default_model: str | None = None
    # Provider-neutral reasoning control. None leaves the provider default in
    # effect; each adapter translates a configured level to its wire format.
    default_reasoning_effort: str | None = None

    @classmethod
    def from_env(cls, env_path: Path | None = None) -> Config:
        """Load configuration from environment.

        Args:
            env_path: Optional path to one env file. If None, loads the nearest
                project `.env` first, then fills missing keys from the global
                configuration file.
        """
        # Non-empty project settings outrank the global fallback. Loading both
        # matters: an unrelated project `.env` must not make credentials saved
        # by `/login` disappear.
        env_paths: tuple[Path, ...]
        if env_path is not None:
            env_paths = (env_path,)
        else:
            project_env = cls._find_project_dotenv()
            global_env = GLOBAL_CONFIG_DIR / GLOBAL_ENV_FILENAME
            env_paths = tuple(
                path
                for path in (project_env, global_env)
                if path is not None and path.is_file()
            )

        # Retain source boundaries. In particular, a repository-controlled
        # BASE_URL must never be combined with an API key from the user's global
        # config: that would send the credential to an endpoint selected by the
        # repository. Model and effort pins also remain provider-scoped.
        env_sources: list[dict[str, str]] = [dict(os.environ)]
        for path in env_paths:
            env_sources.append(cls._read_dotenv(path))

        anthropic = cls._provider_config("anthropic", env_sources)
        openai = cls._provider_config("openai", env_sources)

        configured_provider = cls._first_value("DEFAULT_PROVIDER", env_sources)
        default_provider = configured_provider or (
            "anthropic" if anthropic is not None or openai is None else "openai"
        )
        if default_provider not in {"anthropic", "openai"}:
            raise ValueError(f"Invalid DEFAULT_PROVIDER: {default_provider}")

        debug = cls._first_value("DEBUG", env_sources).lower() in {"1", "true", "yes"}

        # Empty or whitespace-only is treated as unset. Product entrypoints then
        # require an explicit model rather than silently choosing adapter defaults.
        provider_source = cls._provider_source_index(default_provider, env_sources)
        default_model = cls._provider_scoped_value(
            "DEFAULT_MODEL", default_provider, provider_source, env_sources
        )
        default_reasoning_effort = cls._provider_scoped_value(
            "DEFAULT_REASONING_EFFORT",
            default_provider,
            provider_source,
            env_sources,
        )

        return cls(
            anthropic=anthropic,
            openai=openai,
            default_provider=default_provider,
            debug=debug,
            default_model=default_model,
            default_reasoning_effort=default_reasoning_effort,
        )

    @staticmethod
    def _find_project_dotenv() -> Path | None:
        """Locate the nearest project `.env` at or above the current directory."""
        cwd = Path.cwd()
        for parent in [cwd, *cwd.parents]:
            candidate = parent / ".env"
            if candidate.is_file():
                return candidate
        return None

    @classmethod
    def _find_dotenv(cls) -> Path | None:
        """Locate the highest-precedence env file.

        A project-local `.env` wins over the global one: a repository that
        pins its own provider or base URL should not be overridden by whatever
        the user configured globally. The global file is the fallback that lets
        `qqcode` run against a repository that has no .env of its own.
        """
        project_env = cls._find_project_dotenv()
        if project_env is not None:
            return project_env

        global_env = GLOBAL_CONFIG_DIR / GLOBAL_ENV_FILENAME
        if global_env.is_file():
            return global_env
        return None

    @staticmethod
    def _read_dotenv(path: Path) -> dict[str, str]:
        """Parse one env file using the same first-non-empty semantics as loading."""
        values: dict[str, str] = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip()
            # Remove surrounding quotes if present
            if value and value[0] in {'"', "'"} and value[0] == value[-1]:
                value = value[1:-1]
            if key and not (values.get(key) or "").strip():
                values[key] = value
        return values

    @staticmethod
    def _env_value(source: dict[str, str], key: str) -> str:
        return (source.get(key) or "").strip()

    @classmethod
    def _first_value(cls, key: str, sources: list[dict[str, str]]) -> str:
        """Return the first non-empty value in precedence order."""
        for source in sources:
            value = cls._env_value(source, key)
            if value:
                return value
        return ""

    @classmethod
    def _provider_config(
        cls, provider: str, sources: list[dict[str, str]]
    ) -> ProviderConfig | None:
        """Build one provider without joining credentials across sources."""
        prefix = "ANTHROPIC" if provider == "anthropic" else "OPENAI"
        for source in sources:
            api_key = cls._env_value(source, f"{prefix}_API_KEY")
            if api_key:
                return ProviderConfig(
                    api_key=api_key,
                    base_url=cls._env_value(source, f"{prefix}_BASE_URL") or None,
                )
        return None

    @classmethod
    def _source_provider(cls, source: dict[str, str]) -> str | None:
        explicit = cls._env_value(source, "DEFAULT_PROVIDER")
        if explicit:
            return explicit
        if cls._env_value(source, "ANTHROPIC_API_KEY"):
            return "anthropic"
        if cls._env_value(source, "OPENAI_API_KEY"):
            return "openai"
        return None

    @classmethod
    def _provider_source_index(
        cls, provider: str, sources: list[dict[str, str]]
    ) -> int:
        """Locate the source that selected or implicitly supplied the provider."""
        for index, source in enumerate(sources):
            if cls._env_value(source, "DEFAULT_PROVIDER"):
                return index

        credential_name = (
            "ANTHROPIC_API_KEY" if provider == "anthropic" else "OPENAI_API_KEY"
        )
        for index, source in enumerate(sources):
            if cls._env_value(source, credential_name):
                return index
        return len(sources)

    @classmethod
    def _provider_scoped_value(
        cls,
        key: str,
        provider: str,
        provider_source: int,
        sources: list[dict[str, str]],
    ) -> str | None:
        """Resolve a pin without borrowing it from an incompatible provider scope."""
        for index, source in enumerate(sources):
            value = cls._env_value(source, key)
            if not value:
                continue
            if index <= provider_source or cls._source_provider(source) == provider:
                return value
        return None
