"""Project-provided deterministic checks for FastPath candidates.

The checker intentionally has no model-facing surface. It discovers a small,
structured set of existing project commands, runs applicable commands in the
shadow workspace, and returns bounded diagnostics for escalation.
"""

from __future__ import annotations

import hashlib
import os
import re
import stat
import time
import tomllib
from dataclasses import dataclass
from pathlib import Path

from qqcode.workspace.protocol import Workspace
from qqcode.workspace.worktree import WorktreeWorkspace

MAX_CHECK_TIMEOUT = 120.0
MAX_OUTPUT_CHARS = 2400
CHECK_CONFIG = Path(".qqcode/checks.toml")
_DOC_SUFFIXES = frozenset({".md", ".mdx", ".rst", ".txt", ".adoc"})
_SHELL_TOKENS = frozenset({"|", ">", ">>", "<", ";", "&&", "||"})
_SECRET_RE = re.compile(
    r"(?i)(api[_ -]?key|token|secret|password|credential)(\s*[:=]\s*)[^\s,;]+"
)
_RUNNER_ARTIFACTS = frozenset(
    {"__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache"}
)


class ProjectCheckConfigError(ValueError):
    """A project check configuration is invalid or unreadable."""


@dataclass(frozen=True)
class ProjectCheck:
    name: str
    paths: tuple[str, ...]
    command: tuple[str, ...]
    timeout: float = 30.0

    def applies_to(self, changed_files: frozenset[str]) -> bool:
        return any(_matches(path, pattern) for path in changed_files for pattern in self.paths)


@dataclass(frozen=True)
class CheckResult:
    name: str
    argv: tuple[str, ...]
    status: str
    exit_code: int | None
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    duration_ms: int = 0


@dataclass(frozen=True)
class VerificationResult:
    status: str
    checks: tuple[CheckResult, ...] = ()
    diagnostic: str = ""

    @property
    def verified(self) -> bool:
        return self.status == "verified"


def load_project_checks(repo: Path) -> tuple[ProjectCheck, ...]:
    """Load explicit checks, or conservative pytest metadata from pyproject."""
    explicit = repo / CHECK_CONFIG
    if explicit.exists():
        return _parse_explicit(explicit)

    pyproject = repo / "pyproject.toml"
    if pyproject.exists():
        try:
            with pyproject.open("rb") as handle:
                data = tomllib.load(handle)
        except (OSError, tomllib.TOMLDecodeError) as exc:
            raise ProjectCheckConfigError(f"invalid pyproject.toml: {exc}") from exc
        tool = data.get("tool", {})
        if not isinstance(tool, dict):
            return ()
        pytest_table = tool.get("pytest", {})
        if not isinstance(pytest_table, dict):
            return ()
        pytest_options = pytest_table.get("ini_options", {})
        if isinstance(pytest_options, dict) and isinstance(pytest_options.get("testpaths"), list):
            testpaths = pytest_options["testpaths"]
            if testpaths and all(isinstance(path, str) and path for path in testpaths):
                return (
                    ProjectCheck(
                        name="python-tests",
                        paths=tuple(f"{path}/**/*" for path in testpaths) + ("**/*.py",),
                        command=("python", "-m", "pytest", "-q"),
                        timeout=120.0,
                    ),
                )
    return ()


def verification_capability(repo: Path, changed_files: frozenset[str]) -> str:
    """Return ``checks``, ``review_only``, or an unavailable/error marker."""
    try:
        checks = load_project_checks(repo)
    except ProjectCheckConfigError:
        return "verification_error"
    applicable = tuple(check for check in checks if check.applies_to(changed_files))
    if applicable:
        return "checks"
    if changed_files and all(Path(path).suffix.lower() in _DOC_SUFFIXES for path in changed_files):
        return "review_only"
    return "verification_unavailable"


def _candidate_fingerprint(root: Path) -> dict[str, tuple[str, int, str]]:
    """Fingerprint semantic state while ignoring disposable runner caches."""
    fingerprint: dict[str, tuple[str, int, str]] = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if ".git" in relative.parts or any(
            part in _RUNNER_ARTIFACTS for part in relative.parts
        ):
            continue
        if path.suffix == ".pyc":
            continue
        metadata = path.lstat()
        mode = stat.S_IMODE(metadata.st_mode)
        if path.is_symlink():
            kind = "symlink"
            content = os.readlink(path)
        elif path.is_dir():
            kind = "directory"
            content = ""
        elif path.is_file():
            kind = "file"
            content = hashlib.sha256(path.read_bytes()).hexdigest()
        else:
            kind = f"special:{stat.S_IFMT(metadata.st_mode)}"
            content = ""
        fingerprint[relative.as_posix()] = (kind, mode, content)
    return fingerprint


def _fingerprint_changes(
    before: dict[str, tuple[str, int, str]],
    after: dict[str, tuple[str, int, str]],
) -> list[str]:
    return sorted(
        path
        for path in before.keys() | after.keys()
        if before.get(path) != after.get(path)
    )


def verify_project_candidate(
    source_repo: Path,
    workspace: Workspace,
    changed_files: frozenset[str],
    *,
    env: dict[str, str] | None = None,
) -> VerificationResult:
    """Run all checks applicable to the candidate in ``workspace``."""
    try:
        checks = load_project_checks(source_repo)
    except ProjectCheckConfigError as exc:
        return VerificationResult(status="verification_error", diagnostic=str(exc))

    applicable = tuple(check for check in checks if check.applies_to(changed_files))
    if not applicable:
        if changed_files and all(Path(path).suffix.lower() in _DOC_SUFFIXES for path in changed_files):
            return VerificationResult(status="review_only")
        return VerificationResult(
            status="verification_unavailable",
            diagnostic="no reliable project check applies to the changed files",
        )

    results: list[CheckResult] = []
    try:
        verification_workspace = WorktreeWorkspace(
            Path(workspace.root),
            use_git=False,
            copy_ignore_patterns=(".git",),
            command_isolation=getattr(workspace, "command_isolation", None),
        )
    except (OSError, PermissionError) as exc:
        return VerificationResult(
            status="verification_error",
            diagnostic=f"cannot isolate project check: {type(exc).__name__}: {exc}",
        )

    with verification_workspace:
        for check in applicable:
            try:
                before_check = _candidate_fingerprint(
                    verification_workspace.root
                )
            except OSError as exc:
                return VerificationResult(
                    status="verification_error",
                    checks=tuple(results),
                    diagnostic=(
                        "cannot fingerprint project check workspace: "
                        f"{type(exc).__name__}: {exc}"
                    ),
                )
            started = time.monotonic()
            check_env = _verification_env(source_repo, env)
            try:
                exit_code, stdout, stderr = verification_workspace.run_command(
                    list(check.command), timeout=check.timeout, env=check_env
                )
                duration_ms = int(max(0.0, time.monotonic() - started) * 1000)
                result = CheckResult(
                    name=check.name,
                    argv=check.command,
                    status=(
                        "passed"
                        if exit_code == 0
                        else "error"
                        if exit_code == 127
                        else "failed"
                    ),
                    exit_code=exit_code,
                    stdout=_sanitize_output(stdout),
                    stderr=_sanitize_output(stderr),
                    duration_ms=duration_ms,
                )
            except TimeoutError as exc:
                result = CheckResult(
                    name=check.name,
                    argv=check.command,
                    status="timeout",
                    exit_code=None,
                    stderr=_sanitize_output(str(exc)),
                    timed_out=True,
                    duration_ms=int(
                        max(0.0, time.monotonic() - started) * 1000
                    ),
                )
            except (FileNotFoundError, PermissionError, OSError) as exc:
                result = CheckResult(
                    name=check.name,
                    argv=check.command,
                    status="error",
                    exit_code=None,
                    stderr=_sanitize_output(
                        f"{type(exc).__name__}: {exc}"
                    ),
                    duration_ms=int(
                        max(0.0, time.monotonic() - started) * 1000
                    ),
                )
            results.append(result)
            try:
                mutations = _fingerprint_changes(
                    before_check,
                    _candidate_fingerprint(verification_workspace.root),
                )
            except OSError as exc:
                return VerificationResult(
                    status="verification_error",
                    checks=tuple(results),
                    diagnostic=(
                        "cannot fingerprint project check workspace: "
                        f"{type(exc).__name__}: {exc}"
                    ),
                )
            if mutations:
                paths = ", ".join(mutations[:20])
                suffix = " ..." if len(mutations) > 20 else ""
                return VerificationResult(
                    status="verification_error",
                    checks=tuple(results),
                    diagnostic=(
                        "project check modified candidate state: "
                        f"{paths}{suffix}"
                    ),
                )
            if result.status != "passed":
                status = (
                    "failed"
                    if result.status == "failed"
                    else "verification_error"
                )
                return VerificationResult(status=status, checks=tuple(results))

    return VerificationResult(status="verified", checks=tuple(results))


def _parse_explicit(path: Path) -> tuple[ProjectCheck, ...]:
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ProjectCheckConfigError(f"invalid checks.toml: {exc}") from exc
    if data.get("version") != 1:
        raise ProjectCheckConfigError("checks.toml version must be 1")
    raw_checks = data.get("checks")
    if not isinstance(raw_checks, list) or not raw_checks:
        raise ProjectCheckConfigError("checks must be a non-empty array")

    parsed: list[ProjectCheck] = []
    for index, raw in enumerate(raw_checks):
        if not isinstance(raw, dict):
            raise ProjectCheckConfigError(f"checks[{index}] must be a table")
        name = raw.get("name")
        paths = raw.get("paths")
        command = raw.get("command")
        timeout = raw.get("timeout", 30)
        if not isinstance(name, str) or not name.strip():
            raise ProjectCheckConfigError(f"checks[{index}].name must be a non-empty string")
        if not isinstance(paths, list) or not paths or not all(isinstance(p, str) and p for p in paths):
            raise ProjectCheckConfigError(f"checks[{index}].paths must be a non-empty array of strings")
        if (
            not isinstance(command, list)
            or not command
            or not all(isinstance(arg, str) and arg for arg in command)
        ):
            raise ProjectCheckConfigError(f"checks[{index}].command must be a non-empty argv array")
        if any(arg in _SHELL_TOKENS for arg in command):
            raise ProjectCheckConfigError(f"checks[{index}].command must not contain shell operators")
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
            raise ProjectCheckConfigError(f"checks[{index}].timeout must be a number")
        if timeout <= 0 or timeout > MAX_CHECK_TIMEOUT:
            raise ProjectCheckConfigError(
                f"checks[{index}].timeout must be between 0 and {MAX_CHECK_TIMEOUT} seconds"
            )
        parsed.append(
            ProjectCheck(
                name=name.strip(),
                paths=tuple(paths),
                command=tuple(command),
                timeout=float(timeout),
            )
        )
    return tuple(parsed)


def _matches(path: str, pattern: str) -> bool:
    normalized = path.replace(os.sep, "/").lstrip("./")
    pattern = pattern.replace(os.sep, "/").lstrip("./")
    # ``Path.match`` and ``fnmatch`` disagree about whether ``**/`` may match
    # zero directories. Project check patterns conventionally expect both
    # ``app.py`` and ``src/app.py`` to match ``**/*.py``.
    pieces: list[str] = []
    index = 0
    while index < len(pattern):
        if pattern.startswith("**/", index):
            pieces.append("(?:.*/)?")
            index += 3
        elif pattern.startswith("**", index):
            pieces.append(".*")
            index += 2
        elif pattern[index] == "*":
            pieces.append("[^/]*")
            index += 1
        elif pattern[index] == "?":
            pieces.append("[^/]")
            index += 1
        else:
            pieces.append(re.escape(pattern[index]))
            index += 1
    return re.fullmatch("".join(pieces), normalized) is not None


def _verification_env(
    source_repo: Path, base_env: dict[str, str] | None = None
) -> dict[str, str]:
    env = dict(base_env or {})
    venv_bin = source_repo / ".venv" / "bin"
    if venv_bin.is_dir():
        current_path = env.get("PATH", os.environ.get("PATH", ""))
        env["PATH"] = f"{venv_bin}{os.pathsep}{current_path}" if current_path else str(venv_bin)
    return env


def _sanitize_output(value: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    text = _SECRET_RE.sub(r"\1=<redacted>", value or "")
    text = re.sub(r"(?i)\b(?:sk|xoxb)-[A-Za-z0-9_-]+", "<redacted>", text)
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return text[:limit] + "..."
