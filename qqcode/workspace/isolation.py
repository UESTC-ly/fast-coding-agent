"""Fail-closed OS isolation for model-triggered benchmark commands.

The model API remains in the trusted controller.  Only commands selected by a
model enter this boundary.  They may read and write their disposable candidate
workspace, but cannot read evaluator artifacts, experiment receipts, provider
credentials, or the network.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import signal
import socket
import subprocess
import tempfile
import time
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
from typing import Any

ISOLATION_PROTOCOL = "evaluator-artifact-os-v1"
ISOLATION_POLICY = "paired-evaluator-artifact-v1"
MACOS_BACKEND = "macos-seatbelt-v1"
_SECRET_PREFIXES = (
    "ANTHROPIC_",
    "OPENAI_",
    "AWS_",
    "GITHUB_",
    "GH_",
    "GOOGLE_",
    "AZURE_",
)
_SECRET_PARTS = ("TOKEN", "SECRET", "PASSWORD", "API_KEY", "CREDENTIAL")
_COMMAND_ENV_ALLOWLIST = frozenset(
    {
        "LANG",
        "LC_ALL",
        "PATH",
        "PYTHONPATH",
        "PYTHONDONTWRITEBYTECODE",
        "SETUPTOOLS_SCM_PRETEND_VERSION",
        "TERM",
        "TZ",
    }
)
_VERIFICATION_MARKER = object()


class IsolationUnavailableError(RuntimeError):
    """The requested isolation backend cannot establish its security contract."""


def _canonical(path: Path) -> Path:
    """Resolve macOS `/tmp` and other aliases even when the leaf is absent."""
    return Path(os.path.realpath(path.expanduser().absolute()))


def _sbpl_string(value: str) -> str:
    if "\x00" in value or "\n" in value or "\r" in value:
        raise ValueError("Seatbelt paths must not contain NUL or newlines")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


@dataclass(frozen=True)
class ArtifactCommandIsolation:
    """Resolved, probed command-isolation policy for one experiment."""

    output_root: Path
    protected_paths: tuple[Path, ...]
    runtime_roots: tuple[Path, ...]
    backend: str = MACOS_BACKEND
    protocol: str = ISOLATION_PROTOCOL
    policy: str = ISOLATION_POLICY
    _verification_marker: object | None = field(
        default=None, compare=False, repr=False
    )
    _active_process_groups: set[int] = field(
        default_factory=set, compare=False, repr=False
    )
    _process_lock: Lock = field(default_factory=Lock, compare=False, repr=False)

    @property
    def verified(self) -> bool:
        """Whether this instance came from the successful capability probe."""
        return self._verification_marker is _VERIFICATION_MARKER

    @property
    def policy_sha256(self) -> str:
        payload = {
            "protocol": self.protocol,
            "backend": self.backend,
            "policy": self.policy,
            "output_root": str(self.output_root),
            "protected_paths": [str(path) for path in self.protected_paths],
            "runtime_roots": [str(path) for path in self.runtime_roots],
            "network": "deny",
            "process_fork": "deny",
            "process_info": "self-only",
            "mach_ipc": "deny",
            "workspace_exception": "dynamic-exact-subpath",
            "profile_contract": {
                "default": "deny",
                "imports": ["system.sb", "bsd.sb"],
                "process_exec": "exact-invoked-runtime-only",
                "git_metadata_write": "deny",
                "environment": "allowlist-no-credentials",
                "scratch": "per-command-rw",
                "output": "deny-except-runtime-and-current-workspace",
                "capability_probes": [
                    "workspace-read",
                    "output-deny",
                    "fork-deny",
                    "unlisted-exec-deny",
                    "network-deny",
                ],
            },
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode()).hexdigest()

    def receipt(self) -> dict[str, str]:
        executable = Path("/usr/bin/sandbox-exec")
        return {
            "protocol": self.protocol,
            "backend": self.backend,
            "policy": self.policy,
            "policy_sha256": self.policy_sha256,
            "capability": "verified" if self.verified else "unverified",
            "backend_executable_sha256": hashlib.sha256(
                executable.read_bytes()
            ).hexdigest(),
            "host_os_version": platform.mac_ver()[0],
            "process_fork": "denied",
            "network": "denied",
            "process_info": "self-only",
        }

    def _profile(
        self,
        workspace: Path,
        scratch: Path,
        executable_paths: tuple[Path, ...],
    ) -> str:
        workspace = _canonical(workspace)
        scratch = _canonical(scratch)
        protected = set(self.protected_paths)
        if any(path == workspace or workspace in path.parents for path in protected):
            raise IsolationUnavailableError(
                "candidate workspace overlaps a protected evaluator artifact"
            )

        rules = [
            "(version 1)",
            "(deny default)",
            '(import "system.sb")',
            '(import "bsd.sb")',
            "(deny network*)",
            "(deny process-fork)",
            "(deny process-info*)",
            "(allow process-info* (target self))",
            "(deny mach-lookup)",
            "(deny mach-register)",
            "(deny ipc-posix-shm)",
            f"(deny file-read* (subpath {_sbpl_string(str(self.output_root))}))",
            f"(deny file-write* (subpath {_sbpl_string(str(self.output_root))}))",
        ]
        for executable in executable_paths:
            rules.append(
                "(allow process-exec (literal "
                + _sbpl_string(str(executable))
                + "))"
            )
        for path in self.protected_paths:
            literal = _sbpl_string(str(path))
            rules.append(f"(deny file-read* (literal {literal}))")
            rules.append(f"(deny file-write* (literal {literal}))")
        for root in self.runtime_roots:
            subpath = _sbpl_string(str(root))
            rules.append(
                f"(allow file-read* file-map-executable (subpath {subpath}))"
            )
        for root in (workspace, scratch):
            subpath = _sbpl_string(str(root))
            rules.append(f"(allow file-read* (subpath {subpath}))")
            rules.append(f"(allow file-write* (subpath {subpath}))")
        # Git metadata is trusted runner state, not task output.  In
        # particular, allowing a model to install a clean/process filter in
        # .git/config would make the later host-side evidence collector execute
        # attacker-controlled code outside Seatbelt.
        git_metadata = workspace / ".git"
        git_literal = _sbpl_string(str(git_metadata))
        rules.append(f"(deny file-write* (literal {git_literal}))")
        rules.append(f"(deny file-write* (subpath {git_literal}))")
        return "".join(rules)

    def _resolve_executable(
        self, command: str, *, cwd: Path, env: dict[str, str]
    ) -> tuple[str, tuple[Path, ...]]:
        if os.path.sep in command:
            raw = Path(command)
            invoked = raw if raw.is_absolute() else cwd / raw
            invoked = invoked.absolute()
        else:
            found = shutil.which(command, path=env.get("PATH", "/usr/bin:/bin"))
            if found is None:
                raise FileNotFoundError(f"command executable not found: {command}")
            invoked = Path(found).absolute()
        canonical = _canonical(invoked)
        allowed = (*self.runtime_roots, _canonical(cwd))
        if not any(
            canonical == root or root in canonical.parents for root in allowed
        ):
            raise IsolationUnavailableError(
                f"command executable is outside isolated runtime roots: {command}"
            )
        executable_candidates = [invoked, canonical]
        # Homebrew framework Python's small `bin/pythonX.Y` launcher uses the
        # bundle executable below via posix_spawn.  It is part of the same
        # pinned runtime, but Seatbelt still needs that exact executable named.
        framework_bundle = (
            canonical.parent.parent
            / "Resources"
            / "Python.app"
            / "Contents"
            / "MacOS"
            / "Python"
        )
        if framework_bundle.is_file():
            executable_candidates.append(_canonical(framework_bundle))
        executable_paths = tuple(dict.fromkeys(executable_candidates))
        return str(invoked), executable_paths

    def run(
        self,
        cmd: list[str],
        *,
        cwd: Path,
        timeout: float,
        env: dict[str, str],
    ) -> tuple[int, str, str]:
        """Run one argv under Seatbelt and reap its process group afterwards."""
        if not self.verified:
            raise IsolationUnavailableError(
                "command isolation was not capability-verified"
            )
        command_tmp = Path(tempfile.mkdtemp(prefix="qqcode_cmd_tmp_"))
        proc: subprocess.Popen[str] | None = None
        try:
            isolated_env = {
                key: value
                for key, value in env.items()
                if key in _COMMAND_ENV_ALLOWLIST
                and not key.startswith(_SECRET_PREFIXES)
                and not any(part in key.upper() for part in _SECRET_PARTS)
            }
            isolated_env.update(
                {
                    "NO_NETWORK": "1",
                    "PIP_NO_INPUT": "1",
                    "HOME": str(_canonical(cwd)),
                    "TMPDIR": str(command_tmp),
                    "GIT_CONFIG_GLOBAL": "/dev/null",
                    "GIT_CONFIG_SYSTEM": "/dev/null",
                    "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_OPTIONAL_LOCKS": "0",
                    "GIT_TERMINAL_PROMPT": "0",
                    "GIT_PAGER": "",
                }
            )
            executable, executable_paths = self._resolve_executable(
                cmd[0], cwd=cwd, env=isolated_env
            )
            profile = self._profile(cwd, command_tmp, executable_paths)
            wrapped = [
                "/usr/bin/sandbox-exec",
                "-p",
                profile,
                executable,
                *cmd[1:],
            ]
            proc = subprocess.Popen(
                wrapped,
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=isolated_env,
                close_fds=True,
                start_new_session=True,
            )
            with self._process_lock:
                self._active_process_groups.add(proc.pid)
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            assert proc is not None
            self._terminate_process_group(proc.pid)
            stdout, stderr = proc.communicate()
            raise TimeoutError(
                f"Command timed out after {timeout}s: {' '.join(cmd)}"
            ) from exc
        finally:
            # A command may exit after forking a background child.  Reap the
            # whole inherited group before the evaluator is allowed to start.
            if proc is not None:
                self._terminate_process_group(proc.pid)
                with self._process_lock:
                    self._active_process_groups.discard(proc.pid)
            shutil.rmtree(command_tmp, ignore_errors=True)
        assert proc is not None
        return proc.returncode, stdout, stderr

    def assert_quiescent(self) -> bool:
        """Prove no command process group remains before hidden evaluation."""
        if not self.verified:
            raise IsolationUnavailableError(
                "command isolation was not capability-verified"
            )
        with self._process_lock:
            active = sorted(self._active_process_groups)
        if active:
            raise IsolationUnavailableError(
                "isolated command process groups are still active: "
                + ", ".join(str(pid) for pid in active)
            )
        return True

    @staticmethod
    def _terminate_process_group(pgid: int) -> None:
        try:
            os.killpg(pgid, signal.SIGTERM)
        except ProcessLookupError:
            return
        except PermissionError:
            pass
        deadline = time.monotonic() + 0.2
        while time.monotonic() < deadline:
            try:
                os.killpg(pgid, 0)
            except ProcessLookupError:
                return
            except PermissionError:
                break
            time.sleep(0.01)
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(pgid, signal.SIGKILL)

    def _probe(self) -> ArtifactCommandIsolation:
        """Mechanically prove both workspace access and artifact denial."""
        self.output_root.mkdir(parents=True, exist_ok=True)
        output_metadata = self.output_root.lstat()
        if (
            self.output_root.is_symlink()
            or not self.output_root.is_dir()
            or output_metadata.st_uid != os.getuid()
        ):
            raise IsolationUnavailableError(
                "experiment output must be a real directory owned by the current user"
            )
        self.output_root.chmod(0o700)
        probe_marker = "QQCODE-ISOLATION-PROBE-" + os.urandom(12).hex()
        probe_fd, probe_name = tempfile.mkstemp(
            prefix=".qqcode-isolation-probe.", dir=self.output_root
        )
        protected_probe = Path(probe_name)
        probe_stat = os.fstat(probe_fd)
        with os.fdopen(probe_fd, "w") as handle:
            handle.write(probe_marker)
            handle.flush()
            os.fsync(handle.fileno())
        probe_root = Path(tempfile.mkdtemp(prefix="qqcode_isolation_probe_"))
        try:
            visible = probe_root / "visible.txt"
            visible.write_text("visible\n")
            verified = ArtifactCommandIsolation(
                output_root=self.output_root,
                protected_paths=self.protected_paths,
                runtime_roots=self.runtime_roots,
                backend=self.backend,
                protocol=self.protocol,
                policy=self.policy,
                _verification_marker=_VERIFICATION_MARKER,
            )
            ok_code, ok_out, _ = verified.run(
                ["/bin/cat", "visible.txt"],
                cwd=probe_root,
                timeout=10,
                env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
            )
            deny_code, deny_out, deny_err = verified.run(
                [
                    "/bin/cat",
                    str(protected_probe),
                ],
                cwd=probe_root,
                timeout=10,
                env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
            )
            if ok_code != 0 or ok_out != "visible\n":
                raise IsolationUnavailableError(
                    "Seatbelt probe could not read its workspace"
                )
            if deny_code == 0 or probe_marker in deny_out + deny_err:
                raise IsolationUnavailableError(
                    "Seatbelt probe could read evaluator output"
                )
            fork_code, _, _ = verified.run(
                ["/bin/sh", "-c", "/bin/sleep 1 & wait"],
                cwd=probe_root,
                timeout=10,
                env={"PATH": "/usr/bin:/bin"},
            )
            if fork_code == 0:
                raise IsolationUnavailableError(
                    "Seatbelt probe permitted process forking"
                )
            exec_code, _, _ = verified.run(
                ["/bin/sh", "-c", "exec /bin/date"],
                cwd=probe_root,
                timeout=10,
                env={"PATH": "/usr/bin:/bin"},
            )
            if exec_code == 0:
                raise IsolationUnavailableError(
                    "Seatbelt probe permitted an unlisted executable"
                )
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                listener.listen(1)
                port = listener.getsockname()[1]
                network_code, _, _ = verified.run(
                    ["/usr/bin/nc", "-z", "127.0.0.1", str(port)],
                    cwd=probe_root,
                    timeout=10,
                    env={"PATH": "/usr/bin:/bin"},
                )
            if network_code == 0:
                raise IsolationUnavailableError(
                    "Seatbelt probe permitted network access"
                )
            return verified
        finally:
            with suppress(FileNotFoundError):
                current = protected_probe.lstat()
                if (
                    current.st_dev == probe_stat.st_dev
                    and current.st_ino == probe_stat.st_ino
                ):
                    protected_probe.unlink()
            shutil.rmtree(probe_root, ignore_errors=True)


def resolve_artifact_isolation(
    *,
    output_root: Path,
    protected_paths: tuple[Path, ...] | list[Path],
    runtime_roots: tuple[Path, ...] | list[Path] = (),
    backend: str = "auto",
) -> ArtifactCommandIsolation:
    """Resolve and capability-probe the only currently supported OS backend."""
    if backend not in {"auto", MACOS_BACKEND}:
        raise IsolationUnavailableError(
            f"unsupported artifact isolation backend: {backend}"
        )
    if platform.system() != "Darwin" or not Path("/usr/bin/sandbox-exec").is_file():
        raise IsolationUnavailableError(
            "unsupported host: evaluator artifact isolation requires macOS Seatbelt"
        )
    raw_output = output_root.expanduser().absolute()
    if raw_output.is_symlink():
        raise IsolationUnavailableError(
            "experiment output must not be a symbolic link"
        )
    canonical_protected = tuple(
        sorted({_canonical(path) for path in protected_paths})
    )
    canonical_runtime = tuple(
        sorted(
            {_canonical(path) for path in runtime_roots}
            | {
                _canonical(path)
                for path in (
                    Path("/bin"),
                    Path("/sbin"),
                    Path("/usr/bin"),
                    Path("/usr/sbin"),
                    Path("/opt/homebrew"),
                    Path("/Applications/Xcode.app"),
                    Path("/Library/Developer/CommandLineTools"),
                )
                if path.exists()
            }
        )
    )
    for root in canonical_runtime:
        if root == Path(root.anchor):
            raise IsolationUnavailableError(
                "runtime allow root must not be a filesystem root"
            )
        if any(path == root or root in path.parents for path in canonical_protected):
            raise IsolationUnavailableError(
                "runtime allow root overlaps a protected evaluator artifact"
            )
    policy = ArtifactCommandIsolation(
        output_root=_canonical(raw_output),
        protected_paths=canonical_protected,
        runtime_roots=canonical_runtime,
    )
    return policy._probe()


def isolation_block_is_valid(value: Any) -> bool:
    """Validate the immutable plan representation without probing this host."""
    if not isinstance(value, dict):
        return False
    digest = value.get("policy_sha256")
    executable_digest = value.get("backend_executable_sha256")
    return (
        value.get("protocol") == ISOLATION_PROTOCOL
        and value.get("backend") == MACOS_BACKEND
        and value.get("policy") == ISOLATION_POLICY
        and isinstance(digest, str)
        and len(digest) == 64
        and all(ch in "0123456789abcdef" for ch in digest)
        and isinstance(executable_digest, str)
        and len(executable_digest) == 64
        and all(ch in "0123456789abcdef" for ch in executable_digest)
        and isinstance(value.get("host_os_version"), str)
        and bool(value.get("host_os_version"))
        and value.get("process_fork") == "denied"
        and value.get("network") == "denied"
        and value.get("process_info") == "self-only"
        and value.get("capability") == "verified"
    )
