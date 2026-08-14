"""QQCode AB/BA Benchmark Runner.

Runs real coding tasks from tasks/real_tasks_v2.json against QQCode in
automatic mode vs /full mode using AB/BA crossover design.

Usage:
    # Validate fixtures without spending tokens:
    python benchmarks/qqcode_benchmark.py --verify-fixtures

    # Full AB/BA experiment (all eligible tasks):
    python benchmarks/qqcode_benchmark.py --execute

    # Single task:
    python benchmarks/qqcode_benchmark.py --execute --task flask-config-file-mode

    # Specify model (required for publishable results):
    python benchmarks/qqcode_benchmark.py --execute --model claude-sonnet-5
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from benchmarks import sealed_protocol, suite_lifecycle, task_contract  # noqa: E402
from benchmarks.qqcode_benchmark_audit import (  # noqa: E402
    audit_receipts,
    build_plan,
    canonical_digest,
    capture_git_fingerprint,
    file_receipt,
    write_json_atomic,
)
from benchmarks.run_evidence import EvidenceRecorder  # noqa: E402
from benchmarks.suite_lifecycle import SuiteLifecycle  # noqa: E402
from qqcode.config import Config  # noqa: E402
from qqcode.memory.trace import TraceStore  # noqa: E402
from qqcode.models.errors import StructuredOutputError  # noqa: E402
from qqcode.orchestrator import Mode, RunResult, run_task  # noqa: E402
from qqcode.workspace.isolation import ArtifactCommandIsolation  # noqa: E402

TASKS_DIR = Path(__file__).parent / "tasks"
SHARED_TASKS_PATH = TASKS_DIR / "real_tasks_v2.json"
EXPANDED_TASKS_PATH = TASKS_DIR / "real_tasks_expansion_v1.json"
TASKS_PATH = TASKS_DIR / "qqcode_suite_v4.json"

# Derivability audit. Kept in its own file because SHARED_TASKS_PATH is a symlink to
# another project's shared fixture definition — annotating it there would
# silently change what every run in both projects measures.
DERIVABILITY_PATH = Path(__file__).parent / "tasks" / "derivability.json"

# Only "derivable" fixtures can measure capability. The rest fail for reasons
# the agent cannot control, so averaging over them reports fixture-authoring
# artifacts as agent incapacity.
DERIVABILITY_VERDICTS = frozenset(
    {"derivable", "not_derivable", "whole_file_granularity", "unverified"}
)
MEASURABLE_VERDICT = "derivable"
# The shared v2 manifest is a read-only symlink. Suites may repair local runtime
# metadata, but this allowlist deliberately prevents prompt or acceptance changes.
RUNTIME_OVERRIDE_FIELDS = frozenset(
    {"runtime_key", "runtime_python", "runtime_packages", "runtime_environment"}
)
TASK_REPLACEMENT_FIELDS = frozenset(
    {
        "source_task_id",
        "id",
        "source_statement",
        "acceptance_command",
        "fixture_overrides",
    }
)
LOCAL_PATCH_FIELDS = frozenset(
    {
        "source_patch_file",
        "source_patch_sha256",
        "test_patch_file",
        "test_patch_sha256",
        "upstream_test_patch_sha256",
    }
)


def _resolve_local_test_patches(
    tasks: list[dict[str, Any]],
    *,
    origins: dict[str, Path],
    inputs: list[Path],
) -> None:
    """Resolve local hidden-test patches and freeze them as benchmark inputs."""
    for task in tasks:
        fixture = task.get("fixture")
        if not isinstance(fixture, dict) or "test_patch_file" not in fixture:
            continue
        task_id = task["id"]
        origin = origins[task_id]
        root = origin.parent.resolve()
        fixture_type = fixture.get("type", "swebench_lite")
        patch_fields = ["test_patch_file"]
        if fixture_type == "local_artifact":
            patch_fields.insert(0, "source_patch_file")
        for patch_field in patch_fields:
            raw_path = fixture.get(patch_field)
            if not isinstance(raw_path, str) or not raw_path:
                raise ValueError(
                    f"{task_id}: {patch_field} must be a relative path"
                )
            relative = Path(raw_path)
            if relative.is_absolute():
                raise ValueError(
                    f"{task_id}: {patch_field} must be a relative path"
                )
            unresolved_patch = root / relative
            if unresolved_patch.is_symlink():
                raise ValueError(
                    f"{task_id}: {patch_field} must not be a symlink"
                )
            patch_path = unresolved_patch.resolve()
            try:
                patch_path.relative_to(root)
            except ValueError as exc:
                raise ValueError(
                    f"{task_id}: {patch_field} escapes manifest directory"
                ) from exc
            if not patch_path.is_file():
                raise ValueError(
                    f"{task_id}: local patch not found for {patch_field}: {relative}"
                )
            fixture[patch_field] = str(patch_path)
            if patch_path not in inputs:
                inputs.append(patch_path)
        if fixture_type != "local_artifact" and not fixture.get(
            "upstream_test_patch_sha256"
        ):
            raise ValueError(
                f"{task_id}: local test patch requires upstream_test_patch_sha256"
            )
        if fixture_type == "local_artifact" and not fixture.get(
            "source_patch_sha256"
        ):
            raise ValueError(
                f"{task_id}: local source patch requires source_patch_sha256"
            )
        if not fixture.get("test_patch_sha256"):
            raise ValueError(f"{task_id}: local test patch requires test_patch_sha256")


def _local_artifact_task_ids(tasks: list[dict[str, Any]]) -> list[str]:
    """Return tasks whose external patches lack a real-model OS sandbox."""
    return [
        str(task.get("id", "<unknown>"))
        for task in tasks
        if isinstance(task.get("fixture"), dict)
        and task["fixture"].get("type") == "local_artifact"
    ]


def suite_schema_default(path: Path) -> int:
    """The schema version a manifest's tasks inherit when they omit one.

    Read separately from `_load_task_bundle` so contract auditing applies at the
    live-run boundary without changing what offline loading returns: a cohort
    whose tasks are inadmissible must still be readable for provenance.
    """
    data = json.loads(path.absolute().read_text())
    raw = data.get("schema_version", task_contract.SCHEMA_V1)
    if not isinstance(raw, int) or isinstance(raw, bool):
        raise ValueError(f"{path}: schema_version must be an integer")
    if raw not in task_contract.KNOWN_SCHEMA_VERSIONS:
        raise ValueError(
            f"{path}: unknown schema_version {raw} "
            f"(known: {sorted(task_contract.KNOWN_SCHEMA_VERSIONS)})"
        )
    return raw


def _load_task_bundle(
    path: Path,
) -> tuple[list[dict[str, Any]], list[Path], list[SuiteLifecycle]]:
    """Load a task manifest or a declarative suite of task manifests.

    Returns (tasks, inputs, lifecycles). Every manifest's lifecycle is parsed
    so a retired child cannot be laundered by wrapping it in a fresh suite.
    """
    manifest = path.absolute()
    data = json.loads(manifest.read_text())
    lifecycles = [suite_lifecycle.parse_lifecycle(manifest, data)]

    if "tasks" in data:
        direct_tasks = list(data["tasks"])
        direct_inputs = [manifest]
        direct_origins = {task["id"]: manifest for task in direct_tasks}
        _resolve_local_test_patches(
            direct_tasks, origins=direct_origins, inputs=direct_inputs
        )
        return direct_tasks, direct_inputs, lifecycles

    includes = data.get("task_files")
    if not isinstance(includes, list) or not includes:
        raise ValueError(f"{manifest}: expected non-empty tasks or task_files")

    tasks: list[dict[str, Any]] = []
    inputs = [manifest]
    origins: dict[str, Path] = {}
    for include in includes:
        child = (manifest.parent / str(include)).absolute()
        child_data = json.loads(child.read_text())
        if "task_files" in child_data:
            raise ValueError(f"{child}: nested task suites are not supported")
        child_tasks = child_data.get("tasks", [])
        tasks.extend(child_tasks)
        origins.update({task["id"]: child for task in child_tasks})
        inputs.append(child)
        lifecycles.append(suite_lifecycle.parse_lifecycle(child, child_data))

    ids = [task["id"] for task in tasks]
    duplicates = sorted(task_id for task_id in set(ids) if ids.count(task_id) > 1)
    if duplicates:
        raise ValueError(f"duplicate task ids across manifests: {duplicates}")

    overrides = data.get("runtime_overrides", {})
    if not isinstance(overrides, dict):
        raise ValueError(f"{manifest}: runtime_overrides must be an object")
    by_id = {task["id"]: task for task in tasks}
    unknown_overrides = sorted(set(overrides) - set(by_id))
    if unknown_overrides:
        raise ValueError(f"unknown runtime override ids: {unknown_overrides}")
    for task_id, override in overrides.items():
        if not isinstance(override, dict):
            raise ValueError(f"{task_id}: runtime override must be an object")
        unsupported = sorted(set(override) - RUNTIME_OVERRIDE_FIELDS)
        if unsupported:
            raise ValueError(
                f"{task_id}: unsupported runtime override fields: {unsupported}"
            )
        fixture = by_id[task_id].get("fixture")
        if not isinstance(fixture, dict):
            raise ValueError(f"{task_id}: runtime override requires fixture metadata")
        fixture.update(override)

    replacements = data.get("task_replacements", [])
    if not isinstance(replacements, list):
        raise ValueError(f"{manifest}: task_replacements must be a list")
    replaced_sources: set[str] = set()
    for replacement in replacements:
        if not isinstance(replacement, dict):
            raise ValueError("task replacement must be an object")
        unsupported = sorted(set(replacement) - TASK_REPLACEMENT_FIELDS)
        if unsupported:
            raise ValueError(
                f"unsupported task replacement fields: {unsupported}"
            )
        source_id = replacement.get("source_task_id")
        replacement_id = replacement.get("id")
        if not isinstance(source_id, str) or source_id not in by_id:
            raise ValueError(f"unknown replacement source task id: {source_id!r}")
        if source_id in replaced_sources:
            raise ValueError(f"task already replaced: {source_id}")
        if not isinstance(replacement_id, str) or not replacement_id:
            raise ValueError(f"{source_id}: replacement id must be non-empty")
        if replacement_id == source_id or replacement_id in by_id:
            raise ValueError(f"duplicate replacement task id: {replacement_id}")

        repaired = copy.deepcopy(by_id[source_id])
        repaired["id"] = replacement_id
        if "source_statement" in replacement:
            statement = replacement["source_statement"]
            if not isinstance(statement, str) or not statement.strip():
                raise ValueError(f"{replacement_id}: source_statement must be non-empty")
            repaired["source_statement"] = statement
        if "acceptance_command" in replacement:
            command = replacement["acceptance_command"]
            if not isinstance(command, list) or not command:
                raise ValueError(f"{replacement_id}: acceptance_command must be non-empty")
            repaired["acceptance_command"] = command

        fixture_overrides = replacement.get("fixture_overrides", {})
        if not isinstance(fixture_overrides, dict):
            raise ValueError(f"{replacement_id}: fixture_overrides must be an object")
        unsupported_fixture = sorted(
            set(fixture_overrides) - LOCAL_PATCH_FIELDS
        )
        if unsupported_fixture:
            raise ValueError(
                f"{replacement_id}: unsupported fixture replacement fields: "
                f"{unsupported_fixture}"
            )
        fixture = repaired.get("fixture")
        if fixture_overrides:
            if not isinstance(fixture, dict):
                raise ValueError(
                    f"{replacement_id}: fixture overrides require metadata"
                )
            fixture.update(fixture_overrides)

        index = next(i for i, task in enumerate(tasks) if task["id"] == source_id)
        tasks[index] = repaired
        del by_id[source_id]
        by_id[replacement_id] = repaired
        origins.pop(source_id)
        origins[replacement_id] = manifest
        replaced_sources.add(source_id)

    _resolve_local_test_patches(tasks, origins=origins, inputs=inputs)
    return tasks, inputs, lifecycles


def load_tasks(path: Path | None = None) -> list[dict[str, Any]]:
    """Task definitions from the local composed suite by default."""
    tasks, _inputs, _lifecycles = _load_task_bundle(path or TASKS_PATH)
    return tasks


def load_derivability(path: Path | None = None) -> dict[str, str]:
    """`{task_id: verdict}` from the audit file; empty when it is absent.

    An empty result means no exclusions are applied, so a missing audit file
    degrades to the previous all-fixtures behaviour rather than to zero
    measurable tasks — a silent zero would look like catastrophic incapacity.
    """
    target = path or DERIVABILITY_PATH
    if not target.exists():
        return {}
    raw = json.loads(target.read_text())
    return {task_id: entry["verdict"] for task_id, entry in raw["verdicts"].items()}
RESULTS_ROOT = Path(__file__).parent / "results"

# Shared caches live OUTSIDE any single run directory so repeated invocations
# reuse them. A per-run cache re-cloned ~20MB per repo every time, which is the
# main reason transient network faults kept burning tasks.
CACHE_ROOT = Path(__file__).parent / ".cache"
REPO_CACHE_DIR = CACHE_ROOT / "repos"
VENV_CACHE_DIR = CACHE_ROOT / "venvs"

_HF_ENDPOINT = "https://datasets-server.huggingface.co/rows"
_FETCH_ATTEMPTS = 3
_ACCEPT_TIMEOUT = 180  # seconds per acceptance command
_MODE_MAP: dict[str, Mode] = {"automatic": "auto", "full": "full"}
ScheduleMode = Literal["both", "automatic", "full"]

# Retry policy for network-bound git operations. Only transient network faults
# are retried; a bad commit hash or corrupt repo fails immediately.
_NET_ATTEMPTS = 4
_NET_BACKOFF = (1.0, 2.0, 4.0)  # seconds before attempts 2, 3, 4


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------


@dataclass
class RunRecord:
    """Outcome of one agent run against one task."""

    task_id: str
    category: str
    mode: str              # "automatic" | "full"
    order: str             # "AB" | "BA" | "preflight"
    cycle: int
    # Agent outcome
    agent_success: bool
    mode_used: str         # "fastpath" | "fullagent" | "error"
    finish_reason: str
    fastpath_attempted: bool
    fastpath_success: bool
    turns_used: int
    tokens_total: int
    tokens_routing: int
    tokens_fastpath: int
    tokens_fullagent: int
    tokens_subagent: int
    duration_ms: float
    # Evaluator outcome
    behavioral_complete: bool    # hidden acceptance passed
    acceptance_output: str       # truncated stdout+stderr
    # Errors
    error: str | None = None
    # Provider call counts from CostLedger (0 when ledger not available).
    model_calls: int = 0
    retried_calls: int = 0
    structured_output_errors: int = 0
    # Why FastPath escalated, straight from the trace DB ("" when it succeeded
    # or was never attempted).
    fastpath_reason: str = ""
    # Exact router attribution copied from the product trace. These defaults
    # keep historical JSONL receipts loadable while new runs remain auditable.
    route_layer: str = ""
    route_decision: str = ""
    l1_decision: str = ""
    l1_confidence: float = 0.0
    l2_override: bool = False
    l2_reason: str = ""
    # Incident type: set when failure is NOT due to agent capability.
    # Runs with an incident are excluded from behavioral_rate and paired comparisons.
    # None=clean | "network"=HF/git/pip unreachable | "environment"=missing dep/venv
    # | "test_conflict"=agent edited a file the hidden test patch also touches,
    #   so the behavioral question was never asked
    incident_type: str | None = None
    # Fixture readiness receipts. Populated by --verify-fixtures; None on agent
    # runs so historical records remain distinguishable from new preflights.
    baseline_failed: bool | None = None
    reference_passed: bool | None = None
    preflight_ready: bool | None = None
    # Per-turn evidence receipts. Counts what was persisted for this trajectory,
    # so a run whose shadow is gone can still be shown to have left a patch.
    # 0/"" on runs recorded before this instrumentation existed.
    events_recorded: int = 0
    candidate_checkpoints: int = 0
    candidate_patches: int = 0
    candidate_patch_errors: int = 0
    final_patch_sha256: str = ""
    # Per-checkpoint metadata: [{seq, label, turn, patch_file, sha256, changed_files,
    # bytes, error, at}, ...]. Empty when no checkpoints were recorded.
    candidate_history: list[dict[str, Any]] = field(default_factory=list)
    # Sealed protocol audit trail. SHA-256 of the .sealed.json used for this run,
    # or "" when no seal was active. Lets post-hoc analysis verify that results
    # were collected under pre-registered gates rather than tuned thresholds.
    sealed_manifest_sha256: str = ""
    # OS-isolation proof for a real-provider arm. Historical and fake
    # receipts remain loadable with an empty object, but cannot pass formal
    # gates that require evaluator secrecy.
    isolation_attestation: dict[str, Any] = field(default_factory=dict)
    # Immutable experiment plan this fixture preflight was executed under.
    # Empty on historical receipts, which remain loadable but cannot support a
    # new formal replay.
    preflight_plan_sha256: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AcceptanceOutcome:
    """What the hidden acceptance run established, if anything.

    `conflict` is the case a plain bool could not express: the hidden test
    patch did not apply, so no behavioral claim was tested. Keeping it separate
    is what lets the run be excluded from the rate rather than counted as a
    failure the agent caused.
    """

    passed: bool
    output: str
    conflict: bool = False


@dataclass(frozen=True)
class FixtureMaterial:
    test_patch: str
    source_patch: str
    agent_statement: str        # effective prompt sent to QQCode


@dataclass(frozen=True)
class FixtureVerification:
    """Two-sided fixture proof: broken before, fixed by the reference patch."""

    baseline_failed: bool
    reference_passed: bool
    ready: bool
    baseline_output: str
    reference_output: str
    incident_type: str | None = None
    error: str | None = None


def _empty_run_record(
    task: dict[str, Any],
    mode: str,
    order: str,
    cycle: int,
    sealed_manifest_sha256: str = "",
) -> RunRecord:
    """Create a neutral receipt before provisioning or agent work starts."""
    return RunRecord(
        task_id=task["id"],
        category=task.get("category", "?"),
        mode=mode,
        order=order,
        cycle=cycle,
        agent_success=False,
        mode_used="",
        finish_reason="",
        fastpath_attempted=False,
        fastpath_success=False,
        turns_used=0,
        tokens_total=0,
        tokens_routing=0,
        tokens_fastpath=0,
        tokens_fullagent=0,
        tokens_subagent=0,
        model_calls=0,
        retried_calls=0,
        duration_ms=0.0,
        behavioral_complete=False,
        acceptance_output="",
        sealed_manifest_sha256=sealed_manifest_sha256,
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _sha256(text: str | None) -> str:
    if not text:
        return ""
    return hashlib.sha256(text.encode()).hexdigest()


_SAFE_COMPONENT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")


def _safe_path_component(value: object, *, field: str) -> str:
    """Validate manifest-controlled directory names before joining paths."""
    if not isinstance(value, str) or not _SAFE_COMPONENT_RE.fullmatch(value):
        raise ValueError(
            f"{field} must contain only letters, digits, '.', '_' or '-' "
            "and be at most 128 characters"
        )
    if value in {".", ".."}:
        raise ValueError(f"{field} must not be '.' or '..'")
    return value


_NETWORK_RE = re.compile(
    r"Could not resolve|Connection refused|Network unreachable|"
    r"SSL|timed? out|Temporary failure|No route to host|"
    r"Max retries exceeded|NewConnectionError",
    re.I,
)


def _is_network_err(msg: str) -> bool:
    return bool(_NETWORK_RE.search(msg))


# Gateway/provider faults: the model API itself refused or broke the exchange.
# These say nothing about whether the agent *could* solve the task, so runs
# carrying them are excluded from behavioral_rate and paired comparisons.
#
# "No tool output found for function call fc_..." is included deliberately: the
# gateway rewrites our `call_<id>` tool-call ids to `fc_<id>` when translating
# Chat Completions -> Responses API and then fails to map them back. Captured
# request payloads confirm we send one tool result per tool call with matching
# ids, so the broken pairing originates upstream, not here.
_PROVIDER_FAULT_RE = re.compile(
    r"No tool output found for function call|"
    r"Bad gateway|origin_bad_gateway|Error code: 5\d\d|"
    r"\b50[0234]\b|overloaded_error|rate.?limit|Error code: 429|"
    r"service unavailable|upstream|InternalServerError",
    re.I,
)


def _is_provider_fault(msg: str) -> bool:
    return bool(_PROVIDER_FAULT_RE.search(msg))


def _classify_agent_exception(exc: Exception) -> str | None:
    """Classify an agent exception by typed origin before considering text.

    Structured-output attribution comes from the provider contract boundary,
    never from a task id, model name, known field, or exception-message fragment.
    """
    if isinstance(exc, StructuredOutputError):
        return "provider"
    message = str(exc)
    if _is_network_err(message):
        return "network"
    if _is_provider_fault(message):
        return "provider"
    return None


# Positive evidence that pytest got far enough to execute and report on tests.
# Deliberately a whitelist of pytest's own report markers rather than a
# blacklist of exception names: strings like FileNotFoundError or Errno appear
# legitimately inside the traceback of a test that is *supposed* to fail, so
# scanning for them mislabels correct baselines as environment incidents.
_HARNESS_RAN_RE = re.compile(
    r"short test summary info|=+ (?:FAILURES|ERRORS) =+|"
    r"^FAILED \S|^ERROR \S|\d+ (?:passed|failed|error|skipped)|"
    r"^[.FEsxX]+\s*\[\s*\d+%\]|no tests ran|INTERNALERROR",
    re.M,
)


def _harness_ran(out: str) -> bool:
    """True when pytest produced test-level results.

    Used to separate "tests ran and failed" (a valid baseline) from "the runner
    never started" (infrastructure). Only the latter is an incident.
    """
    return bool(_HARNESS_RAN_RE.search(out))


def _git(*args: str, cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=check,
        timeout=300,
    )


def _git_net(*args: str, what: str) -> None:
    """Run a network-bound git command, retrying only on transient faults.

    Raises RuntimeError with a "network error:" prefix once retries are
    exhausted, so the caller can label the run as a network incident rather
    than an agent capability failure. Deterministic failures (bad object,
    corrupt repo) are raised on the first attempt without burning retries.
    """
    last = ""
    for attempt in range(_NET_ATTEMPTS):
        r = _git(*args, check=False)
        if r.returncode == 0:
            return
        last = (r.stderr + r.stdout).strip()
        if not _is_network_err(last):
            raise RuntimeError(f"git {what} failed: {last[:300]}")
        if attempt + 1 < _NET_ATTEMPTS:
            delay = _NET_BACKOFF[min(attempt, len(_NET_BACKOFF) - 1)]
            print(
                f"    transient network fault ({what}), "
                f"retry {attempt + 2}/{_NET_ATTEMPTS} in {delay:.0f}s …",
                flush=True,
            )
            time.sleep(delay)
    raise RuntimeError(
        f"network error: {what} failed after {_NET_ATTEMPTS} attempts: {last[:300]}"
    )


def _clip(text: str, limit: int) -> str:
    """Truncate keeping BOTH ends.

    pytest prints its verdict last ("1 failed in 0.08s", "FAILED test::name",
    "short test summary info"), so head-only truncation throws away exactly the
    evidence baseline_failure_pattern needs to match. Keep a head for the
    collection/import phase and a tail for the summary.
    """
    if len(text) <= limit:
        return text
    head = limit // 3
    tail = limit - head
    omitted = len(text) - limit
    return f"{text[:head]}\n… [{omitted} chars omitted] …\n{text[-tail:]}"


def _run_cmd(
    cmd: list[str], cwd: Path, timeout: int = _ACCEPT_TIMEOUT
) -> tuple[int, str]:
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, _clip(r.stdout + r.stderr, 6000)
    except subprocess.TimeoutExpired:
        return -1, f"[timed out after {timeout}s]"
    except Exception as exc:
        return -1, f"[error: {exc}]"


# ---------------------------------------------------------------------------
# Git provisioning: bare clone cache + disposable worktrees
# ---------------------------------------------------------------------------


class RepoCache:
    """Bare clone cache: fetch once, create disposable worktrees per run."""

    def __init__(self, cache_dir: Path) -> None:
        self._dir = cache_dir
        self._dir.mkdir(parents=True, exist_ok=True)

    def _bare_path(self, url: str) -> Path:
        slug = hashlib.sha256(url.encode()).hexdigest()[:16]
        return self._dir / f"{slug}.git"

    def ensure(self, url: str, commit: str) -> Path:
        bare = self._bare_path(url)
        if not bare.exists():
            print(f"  cloning {url} …", flush=True)
            _git("init", "--bare", "--quiet", str(bare))
            _git("-C", str(bare), "remote", "add", "origin", url)
        # Check if commit is already present. On a persistent cache this is the
        # common case, so a whole run costs no network at all.
        r = _git("-C", str(bare), "cat-file", "-e", f"{commit}^{{commit}}", check=False)
        if r.returncode != 0:
            print(f"  fetching {commit[:12]} …", flush=True)
            _git_net(
                "-C", str(bare), "fetch", "--depth=1", "origin", commit,
                what=f"fetch {commit[:12]}",
            )
        return bare

    def checkout(self, url: str, commit: str, dest: Path) -> None:
        bare = self.ensure(url, commit)
        if dest.exists():
            shutil.rmtree(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        # The cache outlives individual runs, so it accumulates worktree
        # registrations pointing at deleted directories. Prune them or
        # `worktree add` eventually fails on a stale entry.
        _git("-C", str(bare), "worktree", "prune", check=False)
        _git("-C", str(bare), "worktree", "add", "--detach", "--force", str(dest), commit)

    def remove_worktree(self, url: str, dest: Path) -> None:
        bare = self._bare_path(url)
        _git("-C", str(bare), "worktree", "remove", "--force", str(dest), check=False)
        if dest.exists():
            shutil.rmtree(dest, ignore_errors=True)


INCIDENT_TEST_CONFLICT = "test_conflict"


def _apply_acceptance_result(
    record: RunRecord,
    outcome: AcceptanceOutcome,
    *,
    baseline_outcome: AcceptanceOutcome | None = None,
) -> None:
    """Record an acceptance outcome, attributing a patch conflict as an incident.

    Kept separate from `_run_acceptance` so both call sites attribute
    identically: detecting the conflict is useless if a caller still files it as
    a clean behavioral failure, because the rate is computed from
    `incident_type`, not from the outcome.
    """
    record.behavioral_complete = outcome.passed
    # _clip keeps head AND tail: pytest's verdict line is at the end, so
    # head-only truncation hides the very reason a run was scored a failure.
    record.acceptance_output = _clip(outcome.output, 1200)
    if outcome.conflict and record.incident_type is None:
        record.incident_type = INCIDENT_TEST_CONFLICT
    elif not outcome.passed and record.incident_type is None:
        # The docstring above promises both call sites attribute identically,
        # and until now only the verify path kept that promise: it screens
        # acceptance output through `_harness_ran` before calling a failure the
        # agent's, while this path charged every failure to the agent.
        #
        # Measured cost of the gap, on the 08-07 batch: all four
        # click-borrowed-pager-stdout runs recorded `agent_success=True` beside
        # `No module named pytest` — the fixture declares no runtime_packages, so
        # acceptance ran in a venv without pytest and could not pass under any
        # patch — yet each was filed as a clean behavioral failure with
        # `incident_type=None`, and so counted against the agent in every rate.
        # A load-dependent 180s acceptance timeout reaches this branch the same
        # way.
        #
        # Only failures are screened. A pass is never reclassified: pytest that
        # reports success has self-evidently run, and re-deciding that from
        # output text could only ever discard a real result.
        #
        # `_harness_ran` is a whitelist of pytest's own report markers rather
        # than a blacklist of exception names, so a test that fails *because* of
        # a FileNotFoundError still reads as "the harness ran" and stays the
        # agent's failure. That direction matters: this branch must not become a
        # way for genuine failures to be excused as infrastructure.
        baseline_proves_harness = baseline_outcome is not None and (
            baseline_outcome.passed or _harness_ran(baseline_outcome.output)
        )
        if not _harness_ran(outcome.output) and not baseline_proves_harness:
            record.incident_type = "environment"


class TestPatchConflictError(RuntimeError):
    """The hidden test patch would not apply to the agent's workspace.

    Distinct from a patch failure on the *source* side: it means the agent
    edited a file the hidden test patch also touches, so the measurement never
    ran. That is an apparatus fault, not a verdict on the agent's fix.
    """


def _apply_patch(workspace: Path, patch_text: str, *, is_test_patch: bool = False) -> None:
    r = subprocess.run(
        ["git", "apply", "--whitespace=nowarn", "-"],
        input=patch_text, cwd=workspace, capture_output=True, text=True,
    )
    if r.returncode != 0:
        detail = f"patch failed: {r.stderr[:400]}"
        raise TestPatchConflictError(detail) if is_test_patch else RuntimeError(detail)


def _candidate_tree_sha256(workspace: Path) -> str:
    """Hash the immutable candidate surface evaluated by hidden acceptance.

    Paths, file types, modes, symlink targets, and contents are all bound. Git
    metadata and disposable runner caches are excluded because finalization and
    evaluation exclude them too. Special files are rejected rather than opened.
    """
    ignored = {".git", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache"}
    entries: list[tuple[str, str, int, str]] = []
    for path in sorted(workspace.rglob("*")):
        relative = path.relative_to(workspace)
        if any(part in ignored for part in relative.parts) or path.suffix == ".pyc":
            continue
        metadata = path.lstat()
        mode = stat.S_IMODE(metadata.st_mode)
        if path.is_symlink():
            kind, content = "symlink", os.readlink(path)
        elif path.is_dir():
            kind, content = "directory", ""
        elif path.is_file():
            kind = "file"
            content = hashlib.sha256(path.read_bytes()).hexdigest()
        else:
            raise RuntimeError(
                f"candidate contains unsupported special file: {relative.as_posix()}"
            )
        entries.append((relative.as_posix(), kind, mode, content))
    payload = json.dumps(entries, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()


# ---------------------------------------------------------------------------
# Fixture fetch: SWE-bench (HuggingFace) + upstream_commit (git diff)
# ---------------------------------------------------------------------------


def _fetch_upstream_commit(task: dict[str, Any], cache: RepoCache) -> FixtureMaterial:
    """For upstream_commit fixtures: clone repo, git diff base→fix for patches."""
    fx = task["fixture"]
    fix_commit = fx["fix_commit"]
    base_commit = task["base_commit"]
    test_paths: list[str] = fx.get("test_paths", [])

    # Ensure both base and fix commits are available in the bare repo
    bare = cache.ensure(task["repository_url"], base_commit)
    cache.ensure(task["repository_url"], fix_commit)  # fetch fix_commit too

    # test_patch: diff base→fix limited to test paths
    test_cmd = ["git", "-C", str(bare), "diff", "--binary", base_commit, fix_commit, "--", *test_paths]
    test_r = subprocess.run(test_cmd, capture_output=True, text=True, check=True)
    test_patch = test_r.stdout

    # Validate the historical manifest digest against the complete upstream
    # commit diff, then expose only declared source paths to the reference
    # verifier. Applying the complete diff would also apply hidden tests, and
    # `_run_acceptance` would apply those tests a second time.
    full_src_cmd = [
        "git", "-C", str(bare), "diff", "--binary", base_commit, fix_commit
    ]
    full_src_r = subprocess.run(
        full_src_cmd, capture_output=True, text=True, check=True
    )
    full_source_patch = full_src_r.stdout
    source_paths: list[str] = task.get("allowed_paths", [])
    if not source_paths:
        raise RuntimeError(
            f"{task['id']}: upstream_commit requires declared allowed_paths"
        )
    source_cmd = [
        "git",
        "-C",
        str(bare),
        "diff",
        "--binary",
        base_commit,
        fix_commit,
        "--",
        *source_paths,
    ]
    source_r = subprocess.run(
        source_cmd, capture_output=True, text=True, check=True
    )
    source_patch = source_r.stdout

    if _sha256(full_source_patch) != fx.get("source_patch_sha256", ""):
        raise RuntimeError(f"{task['id']}: source patch digest mismatch (upstream_commit)")
    if _sha256(test_patch) != fx.get("test_patch_sha256", ""):
        raise RuntimeError(f"{task['id']}: test patch digest mismatch (upstream_commit)")

    statement = fx.get("agent_statement") or task.get("source_statement", "")
    return FixtureMaterial(
        test_patch=test_patch,
        source_patch=source_patch,
        agent_statement=statement,
    )


def _fetch_fixture(task: dict[str, Any], cache: RepoCache | None = None) -> FixtureMaterial:
    fx_type = task["fixture"].get("type", "swebench_lite")
    if fx_type == "upstream_commit":
        if cache is None:
            raise ValueError("upstream_commit requires a RepoCache")
        return _fetch_upstream_commit(task, cache)
    if fx_type == "local_artifact":
        return _fetch_local_artifact(task)
    return _fetch_swebench(task)


def _fetch_local_artifact(task: dict[str, Any]) -> FixtureMaterial:
    """Load fake-calibration patches kept outside the baseline Git repository."""
    fixture = task["fixture"]
    source_patch = Path(str(fixture["source_patch_file"])).read_text()
    test_patch = Path(str(fixture["test_patch_file"])).read_text()
    if _sha256(source_patch) != fixture.get("source_patch_sha256", ""):
        raise RuntimeError(
            f"{task['id']}: source patch digest mismatch (local_artifact)"
        )
    if _sha256(test_patch) != fixture.get("test_patch_sha256", ""):
        raise RuntimeError(
            f"{task['id']}: test patch digest mismatch (local_artifact)"
        )
    statement = fixture.get("agent_statement") or task.get("source_statement", "")
    return FixtureMaterial(
        test_patch=test_patch,
        source_patch=source_patch,
        agent_statement=statement,
    )


def _fetch_swebench(task: dict[str, Any]) -> FixtureMaterial:
    fx = task["fixture"]
    query = urllib.parse.urlencode({
        "dataset": fx["dataset_id"], "config": fx["config"],
        "split": fx["split"], "offset": fx["row_index"],
        "length": 1, "revision": fx["revision"],
    })
    url = f"{_HF_ENDPOINT}?{query}"
    payload = None
    for attempt in range(_FETCH_ATTEMPTS):
        try:
            with urllib.request.urlopen(url, timeout=30) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            break
        except Exception:
            if attempt + 1 < _FETCH_ATTEMPTS:
                time.sleep(attempt + 1)
    if payload is None:
        raise RuntimeError(f"{task['id']}: HuggingFace fetch failed after {_FETCH_ATTEMPTS} attempts")

    rows = payload.get("rows", [])
    if len(rows) != 1:
        raise RuntimeError(f"{task['id']}: unexpected row count {len(rows)}")
    row = rows[0]["row"]

    source_patch = row.get("patch", "")
    upstream_test_patch = row.get("test_patch", "")
    problem_statement = row.get("problem_statement", "")

    if _sha256(source_patch) != fx.get("source_patch_sha256", ""):
        raise RuntimeError(f"{task['id']}: source patch digest mismatch")
    local_patch_file = fx.get("test_patch_file")
    if local_patch_file:
        if _sha256(upstream_test_patch) != fx.get(
            "upstream_test_patch_sha256", ""
        ):
            raise RuntimeError(
                f"{task['id']}: upstream test patch digest mismatch"
            )
        test_patch = Path(str(local_patch_file)).read_text()
        if _sha256(test_patch) != fx.get("test_patch_sha256", ""):
            raise RuntimeError(f"{task['id']}: local test patch digest mismatch")
    else:
        test_patch = upstream_test_patch
        if _sha256(test_patch) != fx.get("test_patch_sha256", ""):
            raise RuntimeError(f"{task['id']}: test patch digest mismatch")

    statement = fx.get("agent_statement") or task.get("source_statement") or problem_statement
    return FixtureMaterial(
        test_patch=test_patch,
        source_patch=source_patch,
        agent_statement=statement,
    )


# ---------------------------------------------------------------------------
# Runtime venv: one cached venv per runtime_key
# ---------------------------------------------------------------------------


_PY_KEY_RE = re.compile(r"py(\d)(\d+)")


def _interpreter_version(exe: str) -> str | None:
    """Return the actual 'X.Y' of an interpreter, or None if it won't run."""
    try:
        r = subprocess.run(
            [exe, "-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
            capture_output=True, text=True, timeout=60,
        )
    except Exception:
        return None
    return r.stdout.strip() or None if r.returncode == 0 else None


def _required_python(fx: dict[str, Any]) -> str | None:
    """Requested interpreter 'X.Y' from runtime_python, else from runtime_key."""
    explicit = fx.get("runtime_python")
    if explicit:
        return str(explicit).strip()
    if m := _PY_KEY_RE.search(fx.get("runtime_key", "")):
        return f"{m.group(1)}.{m.group(2)}"
    return None


def _resolve_python(want: str | None) -> str:
    """Resolve an interpreter matching `want`, or raise.

    Never substitute a different minor version: runtime_packages are pinned to
    versions that are version-sensitive (setuptools 65.5.1 touches
    pkgutil.ImpImporter, removed in 3.12), so a silent downgrade surfaces later
    as a bogus environment incident instead of a clear setup failure.
    """
    if not want:
        return sys.executable
    for cand in (sys.executable, shutil.which(f"python{want}")):
        if cand and _interpreter_version(cand) == want:
            return cand
    uv = shutil.which("uv")
    if uv:
        for install_first in (False, True):
            if install_first:
                print(f"  uv python install {want} …", flush=True)
                subprocess.run(
                    [uv, "python", "install", want],
                    capture_output=True, text=True, timeout=900,
                )
            found = subprocess.run(
                [uv, "python", "find", want],
                capture_output=True, text=True, timeout=300,
            )
            cand = found.stdout.strip()
            if found.returncode == 0 and cand and _interpreter_version(cand) == want:
                return cand
    raise RuntimeError(
        f"python{want} unavailable but required by pinned runtime_packages; "
        f"install it (e.g. `uv python install {want}`). Refusing to substitute "
        f"python{_interpreter_version(sys.executable)}"
    )


def _ensure_venv(
    task: dict[str, Any],
    venv_cache: Path,
    *,
    allow_create: bool = True,
) -> Path:
    fx = task["fixture"]
    key = _safe_path_component(
        fx.get("runtime_key", "default"), field="fixture.runtime_key"
    )
    packages = fx.get("runtime_packages", [])
    python_exe = _resolve_python(_required_python(fx))

    venv = venv_cache / key
    stamp = venv / ".packages_stamp"
    # Interpreter identity is part of the cache key: a venv built with the wrong
    # minor version must be rebuilt rather than reused.
    pkg_hash = _sha256(json.dumps(
        {"packages": sorted(packages), "python": _interpreter_version(python_exe)},
        sort_keys=True,
    ))

    if not venv.exists() or not stamp.exists() or stamp.read_text().strip() != pkg_hash:
        # Isolated runs may still create a standard-library-only environment:
        # `venv` uses the trusted interpreter and executes no fixture-declared
        # package code. Third-party runtimes must already exist before evaluator
        # artifacts are exposed, because installing them executes build hooks.
        if not allow_create and packages:
            raise RuntimeError(
                "isolated experiments require a matching pre-provisioned runtime; "
                f"refusing to execute package installers after evaluator artifacts "
                f"exist: {key}"
            )
        if venv.exists():
            shutil.rmtree(venv)
        subprocess.run([python_exe, "-m", "venv", str(venv)], check=True)
        pip = venv / "bin" / "pip"
        if packages:
            subprocess.run(
                [str(pip), "install", "-q", "--no-deps", *packages], check=True
            )
            # Re-install with deps to resolve transitive requirements
            subprocess.run([str(pip), "install", "-q", *packages], check=True)
        stamp.write_text(pkg_hash)

    return venv / "bin" / "python"


def _workspace_env(task: dict[str, Any], workspace: Path) -> dict[str, str]:
    """Environment for any command run against a workspace tree.

    PYTHONPATH points at the workspace (and src/ when present) on purpose:
    acceptance must exercise the source the agent edited, not an installed
    copy. That is also why setuptools-scm would otherwise try `git describe`
    on a shallow worktree and invent a 0.1.dev version — the manifest's
    runtime_environment (SETUPTOOLS_SCM_PRETEND_VERSION) pins it instead.
    """
    env = os.environ.copy()
    env.update(task["fixture"].get("runtime_environment", {}))

    python_paths = [str(workspace)]
    src_dir = workspace / "src"
    if src_dir.is_dir():
        python_paths.append(str(src_dir))
    env["PYTHONPATH"] = os.pathsep.join(python_paths)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _agent_command_env(
    task: dict[str, Any], venv_python: Path
) -> dict[str, str]:
    """Bind agent-selected checks to the task's pre-provisioned runtime."""
    env = dict(task["fixture"].get("runtime_environment", {}))
    current_path = os.environ.get("PATH", "")
    runtime_bin = str(venv_python.parent)
    env["PATH"] = (
        f"{runtime_bin}{os.pathsep}{current_path}"
        if current_path
        else runtime_bin
    )
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _run_prepare_commands(
    task: dict[str, Any],
    workspace: Path,
    venv_python: Path,
    env: dict[str, str],
    command_isolation: ArtifactCommandIsolation | None = None,
) -> None:
    """Run manifest prepare_commands (e.g. `setup.py --version`).

    These exist to materialise build-time artefacts such as _version.py before
    any timed or evaluated command runs. A failure here is a setup failure, not
    a test result, so it raises.
    """
    for raw_cmd in task.get("prepare_commands", []):
        cmd = [str(venv_python) if c == "{python}" else c for c in raw_cmd]
        if command_isolation is not None:
            code, stdout, stderr = command_isolation.run(
                cmd,
                cwd=workspace,
                timeout=_ACCEPT_TIMEOUT,
                env=env,
            )
        else:
            r = subprocess.run(
                cmd, cwd=workspace, capture_output=True, text=True,
                timeout=_ACCEPT_TIMEOUT, env=env,
            )
            code, stdout, stderr = r.returncode, r.stdout, r.stderr
        if code != 0:
            raise RuntimeError(
                f"prepare command {cmd[1:]} failed: {(stderr + stdout)[:400]}"
            )


# ---------------------------------------------------------------------------
# Acceptance check
# ---------------------------------------------------------------------------


def _run_acceptance(
    task: dict[str, Any],
    workspace: Path,
    test_patch: str,
    venv_python: Path,
    command_isolation: ArtifactCommandIsolation | None = None,
) -> AcceptanceOutcome:
    """Copy workspace, apply hidden test patch, run acceptance command.

    Returns an outcome that distinguishes "tests ran and failed" from "the
    hidden test patch could not be applied". Collapsing the two into one bool
    attributed apparatus faults to the agent: a run whose fix was correct but
    which also touched a test file scored exactly like a wrong fix.
    """
    eval_dir = workspace.parent / f"{workspace.name}-eval"
    if eval_dir.exists():
        shutil.rmtree(eval_dir)
    shutil.copytree(workspace, eval_dir, symlinks=True)
    try:
        _apply_patch(eval_dir, test_patch, is_test_patch=True)

        env = _workspace_env(task, eval_dir)
        _run_prepare_commands(
            task,
            eval_dir,
            venv_python,
            env,
            command_isolation,
        )

        cmd = [
            str(venv_python) if c == "{python}" else c
            for c in task["acceptance_command"]
        ]

        try:
            if command_isolation is not None:
                code, stdout, stderr = command_isolation.run(
                    cmd,
                    cwd=eval_dir,
                    timeout=_ACCEPT_TIMEOUT,
                    env=env,
                )
            else:
                r = subprocess.run(
                    cmd, cwd=eval_dir, capture_output=True, text=True,
                    timeout=_ACCEPT_TIMEOUT, env=env,
                )
                code, stdout, stderr = r.returncode, r.stdout, r.stderr
            out = _clip(stdout + stderr, 6000)
        except (subprocess.TimeoutExpired, TimeoutError):
            code, out = -1, f"[timed out after {_ACCEPT_TIMEOUT}s]"

        return AcceptanceOutcome(passed=code == 0, output=out)
    except TestPatchConflictError as exc:
        # The agent edited a file the hidden test patch also touches, so the
        # behavioral question was never asked. Report it instead of answering
        # "no" on the measurement's behalf.
        return AcceptanceOutcome(
            passed=False, output=f"[test patch conflict: {exc}]", conflict=True
        )
    except Exception as exc:
        return AcceptanceOutcome(passed=False, output=f"[acceptance setup error: {exc}]")
    finally:
        shutil.rmtree(eval_dir, ignore_errors=True)


def _invoke_acceptance(
    task: dict[str, Any],
    workspace: Path,
    test_patch: str,
    venv_python: Path,
    command_isolation: ArtifactCommandIsolation | None,
) -> AcceptanceOutcome:
    """Preserve the historical four-argument evaluator seam when unisolated."""
    if command_isolation is None:
        return _run_acceptance(task, workspace, test_patch, venv_python)
    return _run_acceptance(
        task, workspace, test_patch, venv_python, command_isolation
    )


def _verify_fixture(
    task: dict[str, Any],
    workspace: Path,
    fixture: FixtureMaterial,
    venv_python: Path,
    command_isolation: ArtifactCommandIsolation | None = None,
) -> FixtureVerification:
    """Prove a fixture fails at baseline and passes its pinned reference fix.

    This is a generic apparatus check.  It uses only the task's declared
    baseline pattern, source patch, hidden test patch, and acceptance command;
    it contains no task-id or model-specific exceptions.
    """
    try:
        baseline = _invoke_acceptance(
            task, workspace, fixture.test_patch, venv_python, command_isolation
        )
    except Exception as exc:
        return FixtureVerification(
            baseline_failed=False,
            reference_passed=False,
            ready=False,
            baseline_output=f"[baseline eval error: {exc}]",
            reference_output="",
            incident_type="environment",
            error=f"baseline acceptance setup failed: {exc}",
        )

    pattern = task.get("fixture", {}).get("baseline_failure_pattern", "")
    pattern_matches = bool(pattern and re.search(pattern, baseline.output))
    if baseline.conflict:
        return FixtureVerification(
            baseline_failed=False,
            reference_passed=False,
            ready=False,
            baseline_output=baseline.output,
            reference_output="",
            incident_type="fixture",
            error="test patch does not apply to the pinned baseline",
        )
    if baseline.passed:
        return FixtureVerification(
            baseline_failed=False,
            reference_passed=False,
            ready=False,
            baseline_output=baseline.output,
            reference_output="",
            incident_type="fixture",
            error="acceptance already passes on the pinned baseline",
        )
    if pattern and not pattern_matches:
        incident = "environment" if not _harness_ran(baseline.output) else "fixture"
        return FixtureVerification(
            baseline_failed=False,
            reference_passed=False,
            ready=False,
            baseline_output=baseline.output,
            reference_output="",
            incident_type=incident,
            error="baseline failure did not match the declared pattern",
        )
    if not pattern and not _harness_ran(baseline.output):
        return FixtureVerification(
            baseline_failed=False,
            reference_passed=False,
            ready=False,
            baseline_output=baseline.output,
            reference_output="",
            incident_type="environment",
            error="acceptance harness did not produce a test result at baseline",
        )

    reference = workspace.parent / f"{workspace.name}-reference"
    shutil.rmtree(reference, ignore_errors=True)
    try:
        if not fixture.source_patch.strip():
            raise RuntimeError("reference source patch is empty")
        shutil.copytree(workspace, reference, symlinks=True)
        _apply_patch(reference, fixture.source_patch, is_test_patch=False)
        reference_outcome = _invoke_acceptance(
            task, reference, fixture.test_patch, venv_python, command_isolation
        )
    except Exception as exc:
        return FixtureVerification(
            baseline_failed=True,
            reference_passed=False,
            ready=False,
            baseline_output=baseline.output,
            reference_output=f"[reference eval error: {exc}]",
            incident_type="fixture",
            error=f"reference patch could not be evaluated: {exc}",
        )
    finally:
        shutil.rmtree(reference, ignore_errors=True)

    if reference_outcome.passed:
        return FixtureVerification(
            baseline_failed=True,
            reference_passed=True,
            ready=True,
            baseline_output=baseline.output,
            reference_output=reference_outcome.output,
        )

    if reference_outcome.conflict:
        incident = "fixture"
        error = "hidden test patch conflicts with the pinned reference patch"
    elif not _harness_ran(reference_outcome.output):
        incident = "environment"
        error = "acceptance harness did not produce a reference test result"
    else:
        incident = "fixture"
        error = "pinned reference patch does not pass acceptance"
    return FixtureVerification(
        baseline_failed=True,
        reference_passed=False,
        ready=False,
        baseline_output=baseline.output,
        reference_output=reference_outcome.output,
        incident_type=incident,
        error=error,
    )


# ---------------------------------------------------------------------------
# QQCode agent invocation
# ---------------------------------------------------------------------------


def _apply_evidence(record: RunRecord, recorder: EvidenceRecorder) -> None:
    """Copy evidence counts and checkpoint history onto the run receipt.

    Applied on the failure path too: a run that died mid-agent is exactly the
    run whose surviving patch evidence needs to be visible in `runs.json`.
    """
    summary = recorder.summary()
    record.events_recorded = int(summary["events"])
    record.candidate_checkpoints = int(summary["checkpoints"])
    record.candidate_patches = int(summary["candidate_patches"])
    record.candidate_patch_errors = int(summary["checkpoint_errors"])
    record.final_patch_sha256 = str(summary["final_patch_sha256"])
    # Load the per-checkpoint metadata from the index, omitting the 'truncated'
    # field (it's an internal detail) and relativizing patch_file to the run dir.
    if recorder.index_path.exists():
        index = json.loads(recorder.index_path.read_text())
        record.candidate_history = [
            {
                k: v
                for k, v in cp.items()
                if k in ("seq", "label", "turn", "patch_file", "sha256", "changed_files", "bytes", "error", "at")
            }
            for cp in index.get("checkpoints", [])
        ]


def _run_qqcode(
    statement: str,
    workspace: Path,
    mode: Mode,
    config: Config,
    results_dir: Path,
    *,
    model: str | None = None,
    provider: str | None = None,
    reasoning_effort: str | None = None,
    on_candidate: Callable[[Path], None] | None = None,
    recorder: EvidenceRecorder | None = None,
    max_turns: int = 30,
    command_isolation: ArtifactCommandIsolation | None = None,
    command_env: dict[str, str] | None = None,
) -> tuple[RunResult, float]:
    """Run QQCode and return (RunResult, duration_ms).

    model/provider/reasoning_effort are passed explicitly rather than via env
    vars: nothing reads a MODEL env var, so setting one silently left the run on
    default tier models while the report claimed otherwise.

    The returned duration excludes time spent in ``on_candidate``. Hidden
    acceptance is evaluator work, not agent latency, and can vary substantially
    by fixture.
    """
    store_path = results_dir / "trace.db"
    store = TraceStore(store_path)
    t0 = time.monotonic()
    observer_elapsed = 0.0

    def observe_candidate(candidate: Path) -> None:
        nonlocal observer_elapsed
        started = time.monotonic()
        try:
            if on_candidate is not None:
                on_candidate(candidate)
        finally:
            observer_elapsed += time.monotonic() - started

    candidate_observer = observe_candidate if on_candidate is not None else None

    # Per-turn evidence. `run_task` already excludes observer time from the
    # duration it persists, so recording does not inflate measured agent latency.
    event_observer = recorder.record_event if recorder is not None else None

    def record_checkpoint(label: str, turn: int, root: Path) -> None:
        assert recorder is not None
        recorder.checkpoint(label, root, turn=turn)

    checkpoint_observer = record_checkpoint if recorder is not None else None

    try:
        result = run_task(
            task=statement,
            repo=workspace,
            config=config,
            mode=mode,
            dry_run=False,
            provider=provider,
            model=model,
            reasoning_effort=reasoning_effort,
            trace_store=store,
            on_event=event_observer,
            on_candidate=candidate_observer,
            on_checkpoint=checkpoint_observer,
            max_turns=max_turns,
            command_isolation=command_isolation,
            command_env=command_env,
        )
    finally:
        store.close()
    duration_ms = max(0.0, time.monotonic() - t0 - observer_elapsed) * 1000
    return result, duration_ms


# ---------------------------------------------------------------------------
# Single run: provision → agent → evaluate
# ---------------------------------------------------------------------------


def _run_one(
    task: dict[str, Any],
    fixture: FixtureMaterial,
    mode_label: str,
    order: str,
    cycle: int,
    cache: RepoCache,
    venv_python: Path,
    run_dir: Path,
    config: Config,
    execute: bool,
    model: str | None = None,
    provider: str | None = None,
    reasoning_effort: str | None = None,
    max_turns: int = 30,
    sealed_manifest_sha256: str = "",
    command_isolation: ArtifactCommandIsolation | None = None,
    isolation_plan_sha256: str = "",
) -> RunRecord:
    workspace = run_dir / "workspace"
    base = _empty_run_record(task, mode_label, order, cycle, sealed_manifest_sha256)
    if not execute:
        base.preflight_plan_sha256 = isolation_plan_sha256

    try:
        # Provision a fresh worktree
        cache.checkout(task["repository_url"], task["base_commit"], workspace)
        # Deliberately NOT `pip install -e workspace`: that uninstalls the
        # pinned runtime_packages (e.g. pytest==6.2.5) and replaces them with
        # the workspace source, which is what produced the bogus
        # "minversion requires pytest-2.0, actual pytest-0.1.dev1" failures.
        # Importability comes from PYTHONPATH in _workspace_env instead.
        # Materialise build artefacts (e.g. _version.py) before the timed run
        _run_prepare_commands(
            task,
            workspace,
            venv_python,
            _workspace_env(task, workspace),
            command_isolation,
        )
    except Exception as exc:
        err = str(exc)
        base.error = f"provision failed: {err}"
        base.incident_type = "network" if _is_network_err(err) else "environment"
        return base

    if not execute:
        verification = _verify_fixture(
            task, workspace, fixture, venv_python, command_isolation
        )
        base.baseline_failed = verification.baseline_failed
        base.reference_passed = verification.reference_passed
        base.preflight_ready = verification.ready
        base.behavioral_complete = verification.ready
        base.incident_type = verification.incident_type
        base.error = verification.error
        base.acceptance_output = _clip(
            "[baseline]\n"
            f"{verification.baseline_output}\n"
            "[reference]\n"
            f"{verification.reference_output}",
            1200,
        )
        if command_isolation is not None:
            commands_quiescent = command_isolation.assert_quiescent()
            isolation_receipt = command_isolation.receipt()
            base.isolation_attestation = {
                "status": "preflight_verified",
                "plan_sha256": isolation_plan_sha256,
                "task_id": str(task["id"]),
                "protocol": command_isolation.protocol,
                "backend": command_isolation.backend,
                "policy_sha256": command_isolation.policy_sha256,
                "backend_executable_sha256": isolation_receipt[
                    "backend_executable_sha256"
                ],
                "host_os_version": isolation_receipt["host_os_version"],
                "commands_quiescent": commands_quiescent,
            }
        return base

    # --- timed agent run ---
    qqcode_mode = _MODE_MAP.get(mode_label, "auto")
    candidate_outcome: AcceptanceOutcome | None = None
    frozen_candidate: Path | None = None
    frozen_candidate_sha256 = ""

    def evaluate_candidate(candidate: Path) -> None:
        nonlocal candidate_outcome
        try:
            candidate_outcome = _run_acceptance(
                task, candidate, fixture.test_patch, venv_python
            )
        except Exception as exc:
            candidate_outcome = AcceptanceOutcome(
                passed=False, output=f"[eval error: {exc}]"
            )

    def freeze_candidate(candidate: Path) -> None:
        """Copy the public candidate without loading any evaluator secret."""
        nonlocal frozen_candidate, frozen_candidate_sha256
        target = run_dir / "frozen_candidate"
        shutil.rmtree(target, ignore_errors=True)
        before = _candidate_tree_sha256(candidate)
        shutil.copytree(candidate, target, symlinks=True)
        after = _candidate_tree_sha256(target)
        if before != after:
            shutil.rmtree(target, ignore_errors=True)
            raise RuntimeError("candidate changed while it was being frozen")
        frozen_candidate = target
        frozen_candidate_sha256 = after

    # Opened before the run and closed in `finally`, so an exception mid-run
    # still leaves the events and candidate patches already on disk.
    recorder = EvidenceRecorder(run_dir)
    try:
        try:
            result, duration_ms = _run_qqcode(
                statement=fixture.agent_statement,
                workspace=workspace,
                mode=qqcode_mode,
                config=config,
                results_dir=run_dir,
                model=model,
                provider=provider,
                reasoning_effort=reasoning_effort,
                # With OS isolation, hidden evaluation is a strict second
                # phase after run_task has destroyed every agent shadow. The
                # finalized outer candidate is then immutable to the agent.
                on_candidate=(
                    freeze_candidate
                    if command_isolation is not None
                    else evaluate_candidate
                ),
                recorder=recorder,
                max_turns=max_turns,
                command_isolation=command_isolation,
                command_env=_agent_command_env(task, venv_python),
            )
        except Exception as exc:
            base.error = f"agent error: {exc}"
            base.mode_used = "error"
            base.incident_type = _classify_agent_exception(exc)
            _apply_evidence(base, recorder)
            return base
    finally:
        recorder.close()

    # Extract ledger metrics
    ledger = result.ledger
    s = ledger.summary()
    by_phase = s.get("by_phase", {})

    base.agent_success = result.success
    base.mode_used = result.mode_used
    base.finish_reason = result.finish_reason
    base.turns_used = result.turns_used
    if result.error:
        base.error = result.error
    base.tokens_total = s.get("automatic_total", 0)
    base.tokens_routing = by_phase.get("routing", 0)
    base.tokens_fastpath = by_phase.get("fastpath", 0)
    base.tokens_fullagent = by_phase.get("fullagent", 0)
    base.tokens_subagent = by_phase.get("subagent", 0)
    base.model_calls = s.get("calls", 0)
    base.retried_calls = s.get("retried_calls", 0)
    base.structured_output_errors = s.get("structured_output_errors", 0)
    base.duration_ms = duration_ms
    _apply_evidence(base, recorder)

    # FastPath tracking from trace DB (if available)
    try:
        store = TraceStore(run_dir / "trace.db")
        records = store.all()
        store.close()
        if records:
            t = records[-1]
            base.fastpath_attempted = t.fastpath_attempted
            base.fastpath_success = t.fastpath_success
            base.route_layer = t.route_layer
            base.route_decision = t.route_decision
            base.l1_decision = t.l1_decision
            base.l1_confidence = t.l1_confidence
            base.l2_override = t.l2_override
            base.l2_reason = t.l2_reason
            # Surface why FastPath bailed and what killed the Full Agent. Without
            # this an `error` finish_reason arrives with no diagnosable cause.
            if t.fastpath_reason and t.fastpath_reason != "ok":
                base.fastpath_reason = t.fastpath_reason
            if not base.agent_success and not base.error and t.finish_summary:
                base.error = t.finish_summary
    except Exception:
        pass

    # A run that died inside the model API tells us nothing about agent
    # capability — classify it so it is excluded from behavioral_rate.
    if base.incident_type is None and not base.agent_success and base.error:
        if _is_network_err(base.error):
            base.incident_type = "network"
        elif _is_provider_fault(base.error):
            base.incident_type = "provider"

    # --- evaluate: apply hidden test + run acceptance ---
    try:
        generation_closed_before_evaluation = False
        if command_isolation is not None:
            generation_closed_before_evaluation = (
                command_isolation.assert_quiescent()
            )
            if not getattr(result, "command_isolation_verified", False):
                raise RuntimeError(
                    "agent result lacks verified command-isolation evidence"
                )
            if not getattr(result, "standalone_git_verified", False):
                raise RuntimeError(
                    "agent result lacks standalone Git evidence"
                )
        evaluation_candidate = frozen_candidate or workspace
        candidate_sha256 = (
            frozen_candidate_sha256
            or _candidate_tree_sha256(evaluation_candidate)
        )
        if command_isolation is not None:
            isolation_receipt = command_isolation.receipt()
            base.isolation_attestation = {
                "status": "verified",
                "plan_sha256": isolation_plan_sha256,
                "arm_id": f"{task['id']}:{mode_label}:{order}",
                "protocol": command_isolation.protocol,
                "backend": command_isolation.backend,
                "policy_sha256": command_isolation.policy_sha256,
                "backend_executable_sha256": isolation_receipt[
                    "backend_executable_sha256"
                ],
                "host_os_version": isolation_receipt["host_os_version"],
                "candidate_sha256": candidate_sha256,
                "generation_closed_before_evaluation": (
                    generation_closed_before_evaluation
                ),
                "standalone_git": bool(
                    getattr(result, "standalone_git_verified", False)
                ),
            }
        outcome = candidate_outcome or _invoke_acceptance(
            task,
            evaluation_candidate,
            fixture.test_patch,
            venv_python,
            command_isolation,
        )
        if _candidate_tree_sha256(evaluation_candidate) != candidate_sha256:
            raise RuntimeError("candidate changed while hidden acceptance was running")
        if command_isolation is not None:
            base.isolation_attestation[
                "evaluated_candidate_sha256"
            ] = candidate_sha256
        baseline_outcome: AcceptanceOutcome | None = None
        if (
            candidate_outcome is not None
            and not outcome.passed
            and not outcome.conflict
            and not _harness_ran(outcome.output)
        ):
            try:
                baseline_outcome = _invoke_acceptance(
                    task,
                    evaluation_candidate,
                    fixture.test_patch,
                    venv_python,
                    command_isolation,
                )
            except Exception as exc:
                baseline_outcome = AcceptanceOutcome(
                    passed=False, output=f"[baseline eval error: {exc}]"
                )
        _apply_acceptance_result(
            base, outcome, baseline_outcome=baseline_outcome
        )
    except Exception as exc:
        base.acceptance_output = f"[eval error: {exc}]"

    return base


# ---------------------------------------------------------------------------
# AB/BA scheduler
# ---------------------------------------------------------------------------


def _schedule(
    tasks: list[dict[str, Any]],
    cycles: int,
    mode: ScheduleMode = "both",
) -> list[tuple[dict[str, Any], str, str, int]]:
    """Return (task, mode, order, cycle), optionally for one focused arm.

    full_only tasks run only in full mode (no AB/BA pairing).
    """
    runs: list[tuple[dict[str, Any], str, str, int]] = []
    for task in tasks:
        cat = task.get("category", "")
        for cycle in range(1, cycles + 1):
            if cat == "full_only":
                if mode in {"both", "full"}:
                    runs.append((task, "full", "only", cycle))
            elif mode == "both":
                runs.append((task, "automatic", "AB", cycle))
                runs.append((task, "full",      "AB", cycle))
                runs.append((task, "full",      "BA", cycle))
                runs.append((task, "automatic", "BA", cycle))
            elif mode == "automatic":
                runs.append((task, "automatic", "AB", cycle))
                runs.append((task, "automatic", "BA", cycle))
            else:
                runs.append((task, "full", "AB", cycle))
                runs.append((task, "full", "BA", cycle))
    return runs


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


def _fixture_preflight_summary(records: list[RunRecord]) -> dict[str, Any]:
    """Summarize readiness without conflating it with agent completion."""
    return {
        "attempted": len(records),
        "baseline_failed": sum(record.baseline_failed is True for record in records),
        "reference_passed": sum(
            record.reference_passed is True for record in records
        ),
        "ready": sum(record.preflight_ready is True for record in records),
        "not_ready": [
            {
                "task_id": record.task_id,
                "baseline_failed": record.baseline_failed,
                "reference_passed": record.reference_passed,
                "incident_type": record.incident_type,
                "error": record.error,
            }
            for record in records
            if record.preflight_ready is not True
        ],
    }


def _routing_by_difficulty(records: list[RunRecord]) -> dict[str, dict[str, Any]]:
    """Separate routing decisions from behavioral completion by task difficulty.

    Simple and medium tasks use automatic-mode runs as the policy cohort.  A
    ``full_only`` task is intentionally ineligible for FastPath, so complex
    rows expose the forced-FullAgent cohort without inventing a zero-percent
    FastPath rate.
    """
    category_to_difficulty = {
        "simple": "simple",
        "medium": "medium",
        "full_only": "complex",
    }
    derivability = load_derivability()
    result: dict[str, dict[str, Any]] = {}

    def cohort_metrics(cohort: list[RunRecord]) -> dict[str, Any]:
        automatic = [record for record in cohort if record.mode == "automatic"]
        forced_full = [record for record in cohort if record.mode == "full"]
        fastpath = [
            record for record in automatic if record.mode_used == "fastpath"
        ]
        direct_fullagent = [
            record
            for record in automatic
            if record.mode_used == "fullagent" and not record.fastpath_attempted
        ]
        fallback_fullagent = [
            record
            for record in automatic
            if record.mode_used == "fullagent" and record.fastpath_attempted
        ]
        routed_ids = {
            id(record)
            for record in fastpath + direct_fullagent + fallback_fullagent
        }
        routing_errors = [
            record for record in automatic if id(record) not in routed_ids
        ]
        completed = sum(record.behavioral_complete for record in automatic)
        forced_full_completed = sum(
            record.behavioral_complete for record in forced_full
        )
        return {
            "automatic_attempted": len(automatic),
            "fastpath_hits": len(fastpath),
            "fastpath_hit_rate": (
                len(fastpath) / len(automatic) if automatic else None
            ),
            "direct_fullagent": len(direct_fullagent),
            "fallback_fullagent": len(fallback_fullagent),
            "routing_errors": len(routing_errors),
            "completed": completed,
            "completion_rate": completed / len(automatic) if automatic else None,
            "completed_by_path": {
                "fastpath": sum(record.behavioral_complete for record in fastpath),
                "direct_fullagent": sum(
                    record.behavioral_complete for record in direct_fullagent
                ),
                "fallback_fullagent": sum(
                    record.behavioral_complete for record in fallback_fullagent
                ),
            },
            "forced_full_attempted": len(forced_full),
            "forced_full_completed": forced_full_completed,
            "forced_full_completion_rate": (
                forced_full_completed / len(forced_full) if forced_full else None
            ),
        }

    for difficulty in ("simple", "medium", "complex"):
        matching = [
            record
            for record in records
            if category_to_difficulty.get(record.category) == difficulty
        ]
        clean = [record for record in matching if record.incident_type is None]
        measurable = [
            record
            for record in clean
            if derivability.get(record.task_id, MEASURABLE_VERDICT)
            == MEASURABLE_VERDICT
        ]
        all_metrics = cohort_metrics(matching)
        clean_metrics = cohort_metrics(clean)
        measurable_metrics = cohort_metrics(measurable)

        result[difficulty] = {
            "fastpath_eligible": difficulty != "complex",
            # Flat fields are retained for existing report consumers. New
            # analyses should select an explicit cohort below.
            "automatic_attempted": all_metrics["automatic_attempted"],
            "automatic_incidents": (
                all_metrics["automatic_attempted"]
                - clean_metrics["automatic_attempted"]
            ),
            "fastpath_hits": all_metrics["fastpath_hits"],
            "fastpath_hit_rate": all_metrics["fastpath_hit_rate"],
            "direct_fullagent": all_metrics["direct_fullagent"],
            "fallback_fullagent": all_metrics["fallback_fullagent"],
            "routing_errors": all_metrics["routing_errors"],
            "completed": all_metrics["completed"],
            "completion_rate_all": all_metrics["completion_rate"],
            "completed_clean": clean_metrics["completed"],
            "completion_rate_clean": clean_metrics["completion_rate"],
            "completed_by_path": all_metrics["completed_by_path"],
            "forced_full_attempted": all_metrics["forced_full_attempted"],
            "forced_full_incidents": sum(
                record.incident_type is not None
                for record in matching
                if record.mode == "full"
            ),
            "forced_full_completed": all_metrics["forced_full_completed"],
            "forced_full_completion_rate_all": all_metrics[
                "forced_full_completion_rate"
            ],
            "cohorts": {
                "all": all_metrics,
                "clean": clean_metrics,
                "measurable": measurable_metrics,
            },
        }

    return result


def _build_report(
    records: list[RunRecord],
    config_meta: dict[str, Any],
) -> dict[str, Any]:
    auto_recs = [r for r in records if r.mode == "automatic"]
    full_recs  = [r for r in records if r.mode == "full"]
    # Exclude incident runs from capability rates (keep in attempted count)
    clean_auto = [r for r in auto_recs if r.incident_type is None]
    clean_full  = [r for r in full_recs  if r.incident_type is None]

    def _rate(recs: list[RunRecord], attr: str) -> float:
        return sum(1 for r in recs if getattr(r, attr)) / len(recs) if recs else 0.0

    def _mean(recs: list[RunRecord], attr: str) -> float:
        vals = [getattr(r, attr) for r in recs]
        return sum(vals) / len(vals) if vals else 0.0

    # Paired: both modes clean and behaviorally complete for same (task, cycle, order)
    auto_map = {(r.task_id, r.cycle, r.order): r
                for r in clean_auto if r.behavioral_complete}
    full_map  = {(r.task_id, r.cycle, r.order): r
                 for r in clean_full  if r.behavioral_complete}
    pairs = [(auto_map[k], full_map[k]) for k in auto_map if k in full_map]

    def _delta(attr: str) -> float:
        return (sum(getattr(f, attr) - getattr(a, attr) for a, f in pairs) / len(pairs)
                if pairs else 0.0)

    fp_attempted = sum(1 for r in clean_auto if r.fastpath_attempted)
    terminal_fastpath = [
        r
        for r in clean_auto
        if r.mode_used == "fastpath" and r.finish_reason == "fastpath_ok"
    ]
    fp_terminal = len(terminal_fastpath)
    fp_completed = sum(r.behavioral_complete for r in terminal_fastpath)
    direct_fullagent = sum(
        1
        for r in clean_auto
        if r.mode_used == "fullagent" and not r.fastpath_attempted
    )
    fallback_fullagent = sum(
        1
        for r in clean_auto
        if r.mode_used == "fullagent" and r.fastpath_attempted
    )
    routed = fp_terminal + direct_fullagent + fallback_fullagent
    incidents_by_type: dict[str, int] = {}
    for r in records:
        if r.incident_type:
            incidents_by_type[r.incident_type] = incidents_by_type.get(r.incident_type, 0) + 1

    # Derivability: a fixture whose hidden assertion the statement never implies
    # cannot measure capability. Averaging over those reports fixture-authoring
    # artifacts as agent incapacity, so they get their own, honest denominator.
    audit = load_derivability()
    excluded = {
        r.task_id: audit[r.task_id]
        for r in records
        if r.task_id in audit and audit[r.task_id] != MEASURABLE_VERDICT
    }
    measurable = [
        r for r in clean_auto
        if audit.get(r.task_id, MEASURABLE_VERDICT) == MEASURABLE_VERDICT
    ]
    measurable_full = [
        r for r in clean_full
        if audit.get(r.task_id, MEASURABLE_VERDICT) == MEASURABLE_VERDICT
    ]
    preflight = [record for record in records if record.order == "preflight"]

    return {
        "config": config_meta,
        "fixture_preflight": _fixture_preflight_summary(preflight),
        "derivability": {
            "measurable_tasks": len({r.task_id for r in measurable}),
            "excluded": excluded,
            "excluded_count": len(excluded),
            "behavioral_rate_measurable": _rate(measurable, "behavioral_complete"),
            "behavioral_rate_measurable_full": _rate(measurable_full, "behavioral_complete"),
            "note": (
                "behavioral_rate_measurable covers only fixtures whose hidden "
                "assertion is derivable from the statement the agent was shown. "
                "The all_runs rates below include every fixture and therefore "
                "understate capability; see tasks/derivability.json for the "
                "per-fixture verdict and reasoning."
            ),
        },
        "incidents": {
            "total": sum(incidents_by_type.values()),
            "by_type": incidents_by_type,
            "note": "Incident runs excluded from behavioral_rate and paired comparisons.",
        },
        "structured_output": {
            "errors": sum(r.structured_output_errors for r in records),
            "affected_runs": sum(r.structured_output_errors > 0 for r in records),
            "note": (
                "Schema-derived provider response violations. A recovered run remains "
                "in the task-completion denominator."
            ),
        },
        "all_runs": {
            "automatic": {
                "attempted": len(auto_recs),
                "incidents": len(auto_recs) - len(clean_auto),
                "behavioral_complete": sum(1 for r in clean_auto if r.behavioral_complete),
                "behavioral_rate": _rate(clean_auto, "behavioral_complete"),
                "avg_tokens": _mean(clean_auto, "tokens_total"),
                "avg_turns": _mean(clean_auto, "turns_used"),
                "avg_model_calls": _mean(clean_auto, "model_calls"),
                "avg_duration_ms": _mean(clean_auto, "duration_ms"),
            },
            "full": {
                "attempted": len(full_recs),
                "incidents": len(full_recs) - len(clean_full),
                "behavioral_complete": sum(1 for r in clean_full if r.behavioral_complete),
                "behavioral_rate": _rate(clean_full, "behavioral_complete"),
                "avg_tokens": _mean(clean_full, "tokens_total"),
                "avg_turns": _mean(clean_full, "turns_used"),
                "avg_model_calls": _mean(clean_full, "model_calls"),
                "avg_duration_ms": _mean(clean_full, "duration_ms"),
            },
        },
        "fastpath": {
            "attempted": fp_attempted,
            "completed": fp_completed,
            "terminal": fp_terminal,
            "direct_fullagent": direct_fullagent,
            "upgrades": fallback_fullagent,
            "routing_errors": len(clean_auto) - routed,
            "success_rate": fp_completed / fp_attempted if fp_attempted else 0.0,
        },
        "routing_by_difficulty": _routing_by_difficulty(records),
        "paired": {
            "pairs": len(pairs),
            "token_delta_full_minus_auto": _delta("tokens_total"),
            "turn_delta_full_minus_auto": _delta("turns_used"),
            "duration_delta_ms": _delta("duration_ms"),
        },
    }


def _markdown(report: dict[str, Any]) -> str:
    a = report["all_runs"]["automatic"]
    f = report["all_runs"]["full"]
    fp = report["fastpath"]
    p  = report["paired"]
    d = report.get("derivability", {})
    by_difficulty = report.get("routing_by_difficulty", {})
    structured = report.get("structured_output", {})
    preflight = report.get("fixture_preflight", {})

    def _format_rate(value: float | None) -> str:
        return "n/a" if value is None else f"{value:.3f}"

    lines = [
        "# QQCode Benchmark Report", "",
    ]
    if preflight.get("attempted"):
        lines += [
            "## Fixture Preflight", "",
            f"- Ready: {preflight['ready']}/{preflight['attempted']}",
            f"- Baseline failed as required: {preflight['baseline_failed']}",
            f"- Pinned reference passed: {preflight['reference_passed']}",
            "",
        ]
        for row in preflight["not_ready"]:
            lines.append(
                f"- `{row['task_id']}` not ready: "
                f"{row['incident_type'] or 'fixture'} — {row['error'] or 'unknown'}"
            )
        if preflight["not_ready"]:
            lines.append("")
    if d:
        # Lead with the measurable rate: the all-fixtures rate below mixes in
        # fixtures a correct fix cannot pass, so reporting it first would
        # present a fixture-authoring artifact as a capability result.
        lines += [
            "## Measurable Capability", "",
            f"Fixtures whose hidden assertion is derivable from the statement: "
            f"**{d['measurable_tasks']}** "
            f"(excluded: {d['excluded_count']})",
            "",
            "| Metric | Automatic | /full |",
            "| --- | ---: | ---: |",
            f"| Behavioral rate (measurable only) | "
            f"{d['behavioral_rate_measurable']:.3f} | "
            f"{d['behavioral_rate_measurable_full']:.3f} |",
            "",
        ]
        if d["excluded"]:
            lines += ["Excluded fixtures and why:", ""]
            lines += [
                f"- `{task_id}` — {verdict}"
                for task_id, verdict in sorted(d["excluded"].items())
            ]
            lines += [
                "",
                "See `benchmarks/tasks/derivability.json` for the per-fixture reasoning.",
                "",
            ]
    if by_difficulty:
        lines += [
            "## Routing and Completion by Difficulty", "",
            "Simple and medium rows describe the automatic routing policy. "
            "Complex (`full_only`) tasks are not FastPath-eligible and use the "
            "forced-FullAgent columns instead.",
            "",
            "### Measurable clean cohort (headline)", "",
            "Only incident-free fixtures whose acceptance is derivable from the "
            "task statement appear in this table.",
            "",
            "| Difficulty | Auto | FastPath hits | Hit rate | FastPath completed | "
            "Direct Full completed | Fallback completed | Auto completion | "
            "Forced Full completion |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for difficulty in ("simple", "medium", "complex"):
            row = by_difficulty[difficulty]
            measurable = row["cohorts"]["measurable"]
            by_path = measurable["completed_by_path"]
            fastpath_result = (
                f"{by_path['fastpath']}/{measurable['fastpath_hits']}"
                if row["fastpath_eligible"]
                else "n/a"
            )
            forced_result = (
                f"{measurable['forced_full_completed']}/"
                f"{measurable['forced_full_attempted']}"
                if measurable["forced_full_attempted"]
                else "n/a"
            )
            lines.append(
                f"| {difficulty} | {measurable['automatic_attempted']} | "
                f"{measurable['fastpath_hits']} | "
                f"{_format_rate(measurable['fastpath_hit_rate'])} | "
                f"{fastpath_result} | "
                f"{by_path['direct_fullagent']}/{measurable['direct_fullagent']} | "
                f"{by_path['fallback_fullagent']}/{measurable['fallback_fullagent']} | "
                f"{measurable['completed']}/{measurable['automatic_attempted']} | "
                f"{forced_result} |"
            )
        lines += [
            "",
            "### All scheduled runs (diagnostic)", "",
            "Each path cell is `hidden-acceptance completions / routed runs`; the "
            "total completion rate retains incidents and routing errors in its denominator.",
            "",
            "| Difficulty | Auto attempted | FastPath | Direct FullAgent | "
            "Fallback FullAgent | Routing errors | Incidents | Total completed | "
            "Completion rate | Forced Full completed |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for difficulty in ("simple", "medium", "complex"):
            row = by_difficulty[difficulty]
            completed_by_path = row["completed_by_path"]
            fastpath_result = (
                f"{completed_by_path['fastpath']}/{row['fastpath_hits']}"
                if row["fastpath_eligible"]
                else "n/a"
            )
            direct_full_result = (
                f"{completed_by_path['direct_fullagent']}/{row['direct_fullagent']}"
            )
            fallback_full_result = (
                f"{completed_by_path['fallback_fullagent']}/{row['fallback_fullagent']}"
            )
            forced_full_result = (
                f"{row['forced_full_completed']}/{row['forced_full_attempted']}"
                if row["forced_full_attempted"]
                else "n/a"
            )
            lines.append(
                f"| {difficulty} | {row['automatic_attempted']} | {fastpath_result} | "
                f"{direct_full_result} | {fallback_full_result} | "
                f"{row['routing_errors']} | {row['automatic_incidents']} | "
                f"{row['completed']} | "
                f"{_format_rate(row['completion_rate_all'])} | "
                f"{forced_full_result} |"
            )
        lines.append("")
    if structured:
        lines += [
            "## Structured Output Health", "",
            f"- Contract violations: {structured['errors']}",
            f"- Affected runs: {structured['affected_runs']}",
            f"- {structured['note']}",
            "",
        ]
    lines += [
        "## All Runs (every fixture, understates capability)", "",
        "| Metric | Automatic | /full |",
        "| --- | ---: | ---: |",
        f"| Attempted | {a['attempted']} | {f['attempted']} |",
        f"| Behavioral completions | {a['behavioral_complete']} | {f['behavioral_complete']} |",
        f"| Behavioral rate | {a['behavioral_rate']:.3f} | {f['behavioral_rate']:.3f} |",
        f"| Avg tokens | {a['avg_tokens']:,.0f} | {f['avg_tokens']:,.0f} |",
        f"| Avg agent turns | {a['avg_turns']:.1f} | {f['avg_turns']:.1f} |",
        f"| Avg duration (ms) | {a['avg_duration_ms']:,.0f} | {f['avg_duration_ms']:,.0f} |",
        "", "## FastPath Routing", "",
        f"- Attempted: {fp['attempted']}",
        f"- Succeeded: {fp['completed']}",
        f"- Terminal FastPath: {fp['terminal']}",
        f"- Direct Full Agent: {fp['direct_fullagent']}",
        f"- Upgraded to Full Agent: {fp['upgrades']}",
        f"- Routing errors: {fp['routing_errors']}",
        f"- Success rate: {fp['success_rate']:.3f}",
        "", "## Paired Comparison", "",
        f"- Both-complete pairs: {p['pairs']}",
        f"- Token delta (full − auto): {p['token_delta_full_minus_auto']:+,.0f}",
        f"- Turn delta (full − auto): {p['turn_delta_full_minus_auto']:+.1f}",
        f"- Duration delta (full − auto, ms): {p['duration_delta_ms']:+,.0f}",
        "",
        "> Positive delta = automatic mode used fewer resources than /full.",
    ]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="QQCode AB/BA benchmark runner")
    parser.add_argument("--verify-fixtures", action="store_true",
                        help="Provision repos and verify baseline tests fail (no agent)")
    parser.add_argument("--execute", action="store_true",
                        help="Run full AB/BA experiment")
    parser.add_argument("--task", metavar="ID",
                        help="Run only this task id")
    parser.add_argument(
        "--exclude-task",
        metavar="ID",
        action="append",
        default=[],
        help="Explicitly exclude a fixture; repeat for multiple ids",
    )
    parser.add_argument("--category", choices=["simple", "medium", "full_only"],
                        help="Run only tasks in this category")
    parser.add_argument("--only-measurable", action="store_true",
                        help="Run only fixtures whose hidden assertion is derivable from the "
                             "statement (see tasks/derivability.json). The other verdicts fail "
                             "for reasons the agent cannot control.")
    parser.add_argument("--model", default="",
                        help="Pin every tier to this model id (e.g. gpt-5.6-luna)")
    parser.add_argument("--provider", default="", choices=["", "openai", "anthropic"],
                        help="Override provider; defaults to DEFAULT_PROVIDER in .env")
    parser.add_argument("--effort", default="", choices=["", "low", "medium", "high"],
                        help="Reasoning effort (OpenAI path only)")
    parser.add_argument("--cycles", type=int, default=1,
                        help="AB/BA cycles per task (default 1)")
    parser.add_argument("--mode", choices=["both", "automatic", "full"], default="both",
                        help="Run both AB/BA arms or one focused arm (default both)")
    parser.add_argument("--max-turns", type=int, default=30,
                        help="Full Agent turn cap passed to run_task (default 30)")
    parser.add_argument(
        "--tasks-file",
        default=str(TASKS_PATH),
        help="Path to a task manifest or composed suite JSON",
    )
    args = parser.parse_args(argv)
    if args.execute and (not args.provider or not args.model):
        parser.error("--execute requires explicit --provider and --model")
    if args.execute and args.provider == "openai" and not args.effort:
        parser.error("--execute with --provider openai requires explicit --effort")
    return args


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)

    if not args.verify_fixtures and not args.execute:
        print("Specify --verify-fixtures or --execute (use --help for details).")
        return 0

    tasks, task_inputs, lifecycles = _load_task_bundle(Path(args.tasks_file))

    # Fail closed before creating any directory or fetching fixtures, so a
    # retired cohort cannot be run by passing the old default arguments.
    operation = (
        suite_lifecycle.OPERATION_EXECUTE
        if args.execute
        else suite_lifecycle.OPERATION_VERIFY_FIXTURES
    )
    refusing = suite_lifecycle.refusals(lifecycles, operation)
    if refusing:
        print(suite_lifecycle.format_refusal(operation, refusing))
        return 1

    # Contract audit fails closed for the same reason the lifecycle guard does:
    # a task whose hidden acceptance asks for something its statement never
    # stated fails both arms for a reason unrelated to routing, which silently
    # contaminates the completion-rate denominator.
    violations = task_contract.validate_task_contracts(
        tasks, suite_default=suite_schema_default(Path(args.tasks_file))
    )
    if violations:
        print(task_contract.format_violations(violations))
        return 1
    try:
        for task in tasks:
            _safe_path_component(task.get("id"), field="task.id")
            fixture = task.get("fixture")
            if isinstance(fixture, dict):
                _safe_path_component(
                    fixture.get("runtime_key", "default"),
                    field=f"{task['id']}.fixture.runtime_key",
                )
    except ValueError as exc:
        print(exc)
        return 1

    local_artifact_ids = _local_artifact_task_ids(tasks)
    if args.execute and local_artifact_ids:
        print(
            "--execute blocks local_artifact fixtures because this legacy runner "
            "does not emit isolation attestations; use run_paired_experiment.py. "
            f"Tasks: {', '.join(local_artifact_ids)}"
        )
        return 1

    # Sealed protocol guard: verify task content matches pre-registered digest.
    # A seal locks the tasks before any model calls so results cannot be
    # cherry-picked by editing tasks post-hoc. Digest mismatch blocks --execute
    # but allows --verify-fixtures (with warning) since fixture validation is
    # deterministic and does not spend tokens.
    manifest_path = Path(args.tasks_file)
    sealed_path = manifest_path.with_suffix(".sealed.json")
    sealed_manifest_sha256 = ""
    if sealed_path.exists():
        try:
            sealed = sealed_protocol.load_sealed_manifest(sealed_path)
            outcome = sealed_protocol.verify_sealed_manifest(manifest_path, sealed)
            sealed_manifest_sha256 = sealed.suite_sha256

            if outcome.warnings:
                print(outcome.format_warnings())

            if args.execute and not outcome.is_safe_to_execute():
                print("\n--execute blocked by sealed protocol violation.")
                return 1
        except (json.JSONDecodeError, KeyError) as e:
            print(f"[SEALED PROTOCOL ERROR] Failed to load {sealed_path}: {e}")
            return 1

    known_task_ids = {task["id"] for task in tasks}
    unknown_exclusions = sorted(set(args.exclude_task) - known_task_ids)
    if unknown_exclusions:
        print(f"Unknown --exclude-task id(s): {unknown_exclusions}")
        return 1
    if args.exclude_task:
        excluded_ids = set(args.exclude_task)
        tasks = [task for task in tasks if task["id"] not in excluded_ids]
    if args.task:
        tasks = [t for t in tasks if t["id"] == args.task]
        if not tasks:
            print(f"Task not found: {args.task}")
            return 1
    if args.category:
        tasks = [t for t in tasks if t.get("category") == args.category]
    if args.only_measurable:
        # `load_derivability` degrades to `{}` when the audit file is missing, which
        # is right for reporting (no exclusions) but wrong here: silently running all
        # 15 fixtures under a flag that asked for 5 would report unmeasurable
        # fixtures as capability data. Refuse instead.
        audit = load_derivability()
        if not audit:
            print(f"--only-measurable requires the audit file: {DERIVABILITY_PATH}")
            return 1
        tasks = [t for t in tasks if audit.get(t["id"]) == MEASURABLE_VERDICT]
        if not tasks:
            print(f"No fixture has verdict {MEASURABLE_VERDICT!r} in {DERIVABILITY_PATH}")
            return 1

    print(f"Tasks: {len(tasks)}")
    for t in tasks:
        print(f"  [{t.get('category','?'):10}] {t['id']}")

    schedule = (
        [(t, "automatic", "preflight", 1) for t in tasks]
        if args.verify_fixtures
        else _schedule(tasks, args.cycles, mode=args.mode)
    )
    if not schedule:
        print(f"No tasks are compatible with --mode {args.mode}")
        return 1

    # Output directory
    ts = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-%f")
    run_kind = "verify" if args.verify_fixtures else (
        "abba" if args.mode == "both" else args.mode
    )
    tag = f"qqcode-{run_kind}-{ts}"
    out_dir = RESULTS_ROOT / tag
    out_dir.mkdir(parents=True, exist_ok=True)
    # Shared, persistent caches: reused across invocations rather than rebuilt
    # per run. Repos are ~20MB each and venvs ~50MB, so re-creating them every
    # time was both slow and the main exposure to transient network faults.
    cache_dir = REPO_CACHE_DIR
    venv_cache = VENV_CACHE_DIR

    config = Config.from_env()
    cache = RepoCache(cache_dir)

    report_mode = "verify_fixtures" if args.verify_fixtures else (
        "ab_ba" if args.mode == "both" else f"{args.mode}_only"
    )
    cfg_meta = {
        "mode": report_mode,
        # These are the exact values passed into run_task. Execute mode rejects
        # an omitted provider/model before a result directory is created.
        "model": args.model,
        "provider": args.provider or config.default_provider,
        "reasoning_effort": args.effort,
        "cycles": args.cycles,
        "scheduled_mode": args.mode,
        "max_turns": args.max_turns,
        "tasks": len(tasks),
        "excluded_tasks": list(args.exclude_task),
        "fixture_preflight_required": bool(args.execute),
        "timestamp": ts,
    }
    schedule_receipt = [
        {
            "task_id": task["id"],
            "mode": mode_label,
            "order": order,
            "cycle": cycle,
        }
        for task, mode_label, order, cycle in schedule
    ]
    invocation = (
        list(sys.argv)
        if argv is None
        else [str(Path(__file__).relative_to(_PROJECT_ROOT)), *argv]
    )
    plan = build_plan(
        batch_id=tag,
        execute=args.execute,
        config=cfg_meta,
        schedule=schedule_receipt,
        repo=_PROJECT_ROOT,
        task_files=task_inputs,
        derivability_path=DERIVABILITY_PATH,
        argv=invocation,
    )
    plan_sha256 = canonical_digest(plan)
    write_json_atomic(out_dir / "plan.json", plan)

    records: list[RunRecord] = []

    def flush_receipts() -> dict[str, object]:
        runs_payload = {
            "schema_version": 1,
            "batch_id": tag,
            "plan_sha256": plan_sha256,
            "runs": [record.to_dict() for record in records],
        }
        write_json_atomic(out_dir / "runs.json", runs_payload)
        receipt_audit = audit_receipts(
            plan,
            runs_payload,
            source_post=capture_git_fingerprint(_PROJECT_ROOT),
            current_inputs=[file_receipt(path) for path in task_inputs],
            current_derivability=file_receipt(DERIVABILITY_PATH),
        )
        write_json_atomic(out_dir / "audit.json", receipt_audit)
        return receipt_audit

    # Leave an auditable incomplete receipt even if fixture fetching or setup
    # fails before the first scheduled run starts.
    receipt_audit = flush_receipts()

    print(f"\nResults: {out_dir}")
    print(f"Repo cache: {cache_dir}")
    print(f"Venv cache: {venv_cache}")
    print("Fetching HuggingFace fixtures …")
    fixtures: dict[str, FixtureMaterial] = {}
    for task in tasks:
        try:
            fixtures[task["id"]] = _fetch_fixture(task, cache=cache)
            print(f"  ✓ {task['id']}")
        except Exception as exc:
            print(f"  ✗ {task['id']}: {exc}")
            return 1

    execution_preflight: dict[str, Any] | None = None
    if args.execute:
        print("\nRunning mandatory two-sided fixture preflight …")
        preflight_records: list[RunRecord] = []
        for seq, task in enumerate(tasks, 1):
            tid = task["id"]
            preflight_dir = out_dir / "preflight" / f"{seq:03d}-{tid}"
            preflight_dir.mkdir(parents=True, exist_ok=True)
            try:
                venv_python = _ensure_venv(task, venv_cache)
                record = _run_one(
                    task=task,
                    fixture=fixtures[tid],
                    mode_label="automatic",
                    order="preflight",
                    cycle=0,
                    cache=cache,
                    venv_python=venv_python,
                    run_dir=preflight_dir,
                    config=config,
                    execute=False,
                    sealed_manifest_sha256=sealed_manifest_sha256,
                )
            except Exception as exc:
                record = _empty_run_record(task, "automatic", "preflight", 0, sealed_manifest_sha256)
                record.error = f"preflight setup failed: {exc}"
                record.incident_type = (
                    "network" if _is_network_err(str(exc)) else "environment"
                )
                record.preflight_ready = False
            preflight_records.append(record)
            mark = "✓" if record.preflight_ready else "✗"
            print(f"  {mark} {tid}")
            if record.error:
                print(f"    {record.error}")

        execution_preflight = _fixture_preflight_summary(preflight_records)
        write_json_atomic(
            out_dir / "fixture_preflight.json",
            {
                "schema_version": 1,
                "batch_id": tag,
                "plan_sha256": plan_sha256,
                "summary": execution_preflight,
                "runs": [record.to_dict() for record in preflight_records],
            },
        )
        if execution_preflight["ready"] != execution_preflight["attempted"]:
            print(
                "\nAborting before model calls: fixture preflight ready "
                f"{execution_preflight['ready']}/{execution_preflight['attempted']}"
            )
            return 1
    print(f"\nScheduled {len(schedule)} runs\n")
    for seq, (task, mode_label, order, cycle) in enumerate(schedule, 1):
        tid = task["id"]
        print(f"[{seq:02d}/{len(schedule)}] {tid} mode={mode_label} order={order}", flush=True)

        venv_python = _ensure_venv(task, venv_cache)
        run_dir = out_dir / "runs" / f"{seq:03d}-{tid}-{mode_label}-{order}-c{cycle}"
        run_dir.mkdir(parents=True, exist_ok=True)

        rec = _run_one(
            task=task,
            fixture=fixtures[tid],
            mode_label=mode_label,
            order=order,
            cycle=cycle,
            cache=cache,
            venv_python=venv_python,
            run_dir=run_dir,
            config=config,
            execute=args.execute,
            model=args.model or None,
            provider=args.provider or None,
            reasoning_effort=args.effort or None,
            max_turns=args.max_turns,
            sealed_manifest_sha256=sealed_manifest_sha256,
        )
        records.append(rec)

        status = "✓" if (rec.behavioral_complete if args.verify_fixtures else rec.agent_success) else "✗"
        print(f"  {status} behavioral={rec.behavioral_complete} "
              f"agent_success={rec.agent_success} "
              f"mode_used={rec.mode_used} "
              f"tokens={rec.tokens_total:,} "
              f"turns={rec.turns_used} "
              f"dur={rec.duration_ms:.0f}ms")
        if rec.fastpath_reason:
            print(f"  fastpath_escalated: {rec.fastpath_reason}")
        if rec.error:
            print(f"  error: {rec.error}")

        # Flush atomically after every trajectory. audit.json is expected to be
        # incomplete until the final scheduled key has a receipt.
        receipt_audit = flush_receipts()

    report = _build_report(records, cfg_meta)
    if execution_preflight is not None:
        report["execution_preflight"] = execution_preflight
    report["receipt_audit"] = receipt_audit
    report["plan_sha256"] = plan_sha256
    write_json_atomic(out_dir / "report.json", report)
    (out_dir / "report.md").write_text(_markdown(report))

    print(f"\nReport: {out_dir / 'report.md'}")
    if args.verify_fixtures:
        ok = sum(1 for r in records if r.behavioral_complete)
        print(
            f"Fixtures ready: {ok}/{len(records)} "
            "(baseline fails and reference passes)"
        )
        if ok != len(records):
            return 1
    else:
        a = report["all_runs"]["automatic"]
        f = report["all_runs"]["full"]
        print(f"Automatic: {a['behavioral_complete']}/{a['attempted']} "
              f"({a['behavioral_rate']:.0%} behavioral)")
        print(f"Full:      {f['behavioral_complete']}/{f['attempted']} "
              f"({f['behavioral_rate']:.0%} behavioral)")
    return 0 if receipt_audit["status"] == "complete" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
