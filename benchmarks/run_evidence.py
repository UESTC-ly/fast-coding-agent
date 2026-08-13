"""Per-turn event and candidate-patch evidence for one benchmark trajectory.

Two properties matter more than completeness here.

First, evidence must survive the shadow. A candidate workspace is a temporary
git worktree that is deleted when the agent's context manager exits, and it is
deleted whether the attempt succeeded, escalated, got stuck, hit `max_turns`, or
raised. Anything not copied out before that point is unrecoverable, so a patch
is written at every checkpoint rather than once at the end.

Second, evidence must survive the process. Each event is flushed and fsynced as
it arrives and each patch is renamed into place atomically, so a kill between
turns truncates nothing: what is on disk is a prefix of what happened, never a
corrupt record of it.

Nothing here inspects a task id, model name, or error text. It records whatever
the run reports.
"""

from __future__ import annotations

import configparser
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Any, Final, TextIO

SCHEMA_VERSION: Final = 1

EVENTS_FILE: Final = "events.jsonl"
CANDIDATES_DIR: Final = "candidates"
CANDIDATE_INDEX_FILE: Final = "index.json"

# A checkpoint diff must not be able to hang a run. Shadow trees are small, so
# this only bounds pathological cases.
_GIT_TIMEOUT: Final = 60

_DIFF_HEADER_RE: Final = re.compile(r"^diff --git ", re.MULTILINE)
_UNSAFE_GIT_SECTIONS: Final = (
    "alias",
    "credential",
    "diff",
    "filter",
    "include",
    "url",
)
_UNSAFE_CORE_KEYS: Final = {
    "askpass",
    "attributesfile",
    "editor",
    "fsmonitor",
    "hookspath",
    "pager",
    "sshcommand",
}


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _write_bytes_atomic(path: Path, payload: bytes) -> None:
    """Rename a fully-written temporary file into place."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


@dataclass(frozen=True)
class CandidateDiff:
    """One candidate workspace's diff against its own seed commit."""

    text: str
    changed_files: int
    truncated: bool = False
    error: str = ""

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()


def _safe_git_object_directory(root: Path) -> tuple[Path | None, str]:
    """Resolve a Git object directory or explain why invocation is unsafe.

    Candidate Git metadata is runner state.  A model-controlled filter, diff
    driver, include, alias, credential helper, or hook path can turn a benign
    `git add`/`git diff` into host code execution.  Parse the local config
    without invoking Git and fail closed before evidence collection.
    """
    marker = root / ".git"
    if marker.is_symlink():
        return None, ".git is a symbolic link"
    if marker.is_dir():
        metadata = marker
        common = marker
    elif marker.is_file():
        try:
            line = marker.read_text(encoding="utf-8").strip()
        except OSError as exc:
            return None, f"cannot read linked-worktree metadata: {exc}"
        if not line.startswith("gitdir: "):
            return None, ".git file is not a Git worktree pointer"
        raw_metadata = Path(line.removeprefix("gitdir: "))
        metadata = (
            raw_metadata
            if raw_metadata.is_absolute()
            else root / raw_metadata
        ).resolve()
        if not metadata.is_dir():
            return None, "linked-worktree Git directory is missing"
        commondir = metadata / "commondir"
        if not commondir.is_file() or commondir.is_symlink():
            return None, "linked-worktree common directory is missing"
        common = (metadata / commondir.read_text().strip()).resolve()
        if not common.is_dir():
            return None, "linked-worktree common directory is invalid"
    else:
        return None, ".git metadata is missing"
    for prohibited in (
        metadata / "config.worktree",
        common / "objects" / "info" / "alternates",
    ):
        if prohibited.exists() or prohibited.is_symlink():
            return None, f"prohibited Git metadata: {prohibited.name}"
    config_path = common / "config"
    try:
        parser = configparser.RawConfigParser(interpolation=None, strict=True)
        with config_path.open(encoding="utf-8") as handle:
            parser.read_file(handle)
    except (OSError, configparser.Error) as exc:
        return None, f"cannot parse local Git config: {exc}"
    for section in parser.sections():
        base = section.split(maxsplit=1)[0].lower()
        if base.startswith(_UNSAFE_GIT_SECTIONS):
            return None, f"unsafe Git config section: {section}"
        if base == "core":
            unsafe = _UNSAFE_CORE_KEYS.intersection(
                key.lower() for key, _ in parser.items(section, raw=True)
            )
            if unsafe:
                return None, f"unsafe core Git config: {sorted(unsafe)[0]}"
    return common / "objects", ""


def capture_candidate_diff(root: Path, *, max_bytes: int = 4_000_000) -> CandidateDiff:
    """Diff a candidate workspace, including files the agent newly created.

    A plain `git diff HEAD` would omit untracked files, which is exactly what a
    task that adds a module produces. Staging into the real index would instead
    mutate state the agent may still be using, so the diff is computed against a
    scratch index in a temporary file and the workspace index is left untouched.

    Never raises: a workspace that is not a git repository, or a git that fails,
    yields an empty diff carrying the reason.
    """
    if not root.is_dir():
        return CandidateDiff(
            text="", changed_files=0, error=f"missing workspace: {root}"
        )

    scratch = Path(tempfile.mkdtemp(prefix="qqcode_diff_index_"))
    try:
        git_objects, unsafe = _safe_git_object_directory(root)
        if unsafe:
            return CandidateDiff(
                text="", changed_files=0, error=f"unsafe git metadata: {unsafe}"
            )
        assert git_objects is not None
        object_dir = scratch / "objects"
        object_dir.mkdir()
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "LANG": "C",
            "LC_ALL": "C",
            "HOME": str(scratch),
                "GIT_INDEX_FILE": str(scratch / "index"),
                "GIT_OBJECT_DIRECTORY": str(object_dir),
                "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(git_objects),
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_SYSTEM": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_PAGER": "",
        }
        staged = subprocess.run(
            [
                "git",
                "-c",
                "core.hooksPath=/dev/null",
                "-c",
                "core.fsmonitor=false",
                "-c",
                "credential.helper=",
                "-C",
                str(root),
                "add",
                "-A",
            ],
            capture_output=True,
            text=True,
            timeout=_GIT_TIMEOUT,
            check=False,
            env=env,
        )
        if staged.returncode != 0:
            return CandidateDiff(
                text="",
                changed_files=0,
                error=(
                    f"git add failed ({staged.returncode}): "
                    f"{staged.stderr.strip()[:400]}"
                ),
            )
        diffed = subprocess.run(
            [
                "git",
                "-c",
                "core.hooksPath=/dev/null",
                "-c",
                "core.fsmonitor=false",
                "-c",
                "credential.helper=",
                "-C",
                str(root),
                "diff",
                "--no-ext-diff",
                "--no-textconv",
                "--binary",
                "--cached",
                "HEAD",
            ],
            capture_output=True,
            text=True,
            timeout=_GIT_TIMEOUT,
            check=False,
            env=env,
        )
        if diffed.returncode != 0:
            return CandidateDiff(
                text="",
                changed_files=0,
                error=(
                    f"git diff failed ({diffed.returncode}): "
                    f"{diffed.stderr.strip()[:400]}"
                ),
            )
        text = diffed.stdout
        encoded = text.encode("utf-8")
        truncated = len(encoded) > max_bytes
        if truncated:
            text = encoded[:max_bytes].decode("utf-8", "ignore")
        return CandidateDiff(
            text=text,
            changed_files=len(_DIFF_HEADER_RE.findall(text)),
            truncated=truncated,
        )
    except (subprocess.SubprocessError, OSError) as exc:
        return CandidateDiff(
            text="", changed_files=0, error=f"{type(exc).__name__}: {exc}"
        )
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


class EvidenceRecorder:
    """Append-only event log plus per-checkpoint candidate patches.

    The recorder is deliberately failure-tolerant. It observes a run; it must
    never be the reason a run dies. A recording fault is written into the
    checkpoint index instead of raised, so a lost patch is visible rather than
    silent.
    """

    def __init__(self, run_dir: Path) -> None:
        self.run_dir = run_dir
        self.events_path = run_dir / EVENTS_FILE
        self.candidates_dir = run_dir / CANDIDATES_DIR
        self.index_path = self.candidates_dir / CANDIDATE_INDEX_FILE
        self._event_seq = 0
        self._checkpoint_seq = 0
        self._checkpoints: list[dict[str, Any]] = []
        self._handle: TextIO | None = None
        self._observer_seconds = 0.0

        # Create both artefacts up front so an aborted run is distinguishable
        # from a run that was never instrumented.
        self.candidates_dir.mkdir(parents=True, exist_ok=True)
        self._handle = self.events_path.open("a", encoding="utf-8")
        self._flush_index()

    # -- events ----------------------------------------------------------

    def record_event(self, event: Any) -> None:
        """Persist one agent event, flushing it before returning.

        Accepts anything exposing the `AgentEvent` fields, so this module does
        not import the agent package.
        """
        self._event_seq += 1
        payload = {
            "schema_version": SCHEMA_VERSION,
            "seq": self._event_seq,
            "kind": getattr(event, "kind", ""),
            "turn": int(getattr(event, "turn", 0) or 0),
            "tool": getattr(event, "tool", ""),
            "detail": getattr(event, "detail", ""),
            "is_error": bool(getattr(event, "is_error", False)),
            "meta": dict(getattr(event, "meta", {}) or {}),
            "at": _utc_now(),
        }
        handle = self._handle
        if handle is None:
            return
        handle.write(json.dumps(payload, ensure_ascii=False) + "\n")
        # An event stream that is only flushed at close cannot describe the run
        # that was killed mid-turn, which is the run most in need of a record.
        handle.flush()
        os.fsync(handle.fileno())

    # -- candidate patches -----------------------------------------------

    def checkpoint(self, label: str, root: Path, *, turn: int = 0) -> dict[str, Any]:
        """Copy the candidate patch out of a workspace that may soon vanish."""
        self._checkpoint_seq += 1
        seq = self._checkpoint_seq
        safe_label = re.sub(r"[^A-Za-z0-9._-]+", "-", label).strip("-") or "checkpoint"
        patch_name = f"{seq:03d}-{safe_label}.patch"
        entry: dict[str, Any] = {
            "seq": seq,
            "label": label,
            "turn": int(turn),
            "patch_file": patch_name,
            "at": _utc_now(),
        }
        try:
            diff = capture_candidate_diff(root)
            _write_bytes_atomic(
                self.candidates_dir / patch_name, diff.text.encode("utf-8")
            )
            entry.update(
                {
                    "sha256": diff.sha256,
                    "bytes": len(diff.text.encode("utf-8")),
                    "changed_files": diff.changed_files,
                    "truncated": diff.truncated,
                    "error": diff.error,
                }
            )
        except Exception as exc:  # observer must not kill the run
            entry.update(
                {
                    "sha256": "",
                    "bytes": 0,
                    "changed_files": 0,
                    "truncated": False,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
        self._checkpoints.append(entry)
        self._flush_index()
        return entry

    @property
    def checkpoints(self) -> list[dict[str, Any]]:
        return [dict(item) for item in self._checkpoints]

    @property
    def final_patch_sha256(self) -> str:
        """Digest of the last checkpoint that produced a non-empty patch."""
        for entry in reversed(self._checkpoints):
            if entry.get("sha256") and entry.get("bytes"):
                return str(entry["sha256"])
        return ""

    def summary(self) -> dict[str, Any]:
        """Receipt fields describing what evidence this run produced."""
        return {
            "schema_version": SCHEMA_VERSION,
            "events": self._event_seq,
            "checkpoints": len(self._checkpoints),
            "candidate_patches": sum(
                1 for entry in self._checkpoints if entry.get("bytes")
            ),
            "checkpoint_errors": sum(
                1 for entry in self._checkpoints if entry.get("error")
            ),
            "final_patch_sha256": self.final_patch_sha256,
        }

    def _flush_index(self) -> None:
        payload = {
            "schema_version": SCHEMA_VERSION,
            "checkpoints": self._checkpoints,
        }
        _write_bytes_atomic(
            self.index_path,
            (json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode("utf-8"),
        )

    # -- lifecycle -------------------------------------------------------

    def close(self) -> None:
        handle, self._handle = self._handle, None
        if handle is not None:
            handle.close()

    def __enter__(self) -> EvidenceRecorder:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()
