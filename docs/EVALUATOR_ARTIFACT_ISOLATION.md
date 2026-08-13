# Evaluator artifact OS isolation

`benchmarks/run_paired_experiment.py` can execute any real-provider task only
after establishing the `evaluator-artifact-os-v1` boundary. This includes
`local_artifact`, `upstream_commit`, and SWE-bench fixtures: a reference commit
in a shared Git object store is evaluator material too. Unsupported hosts or
failed capability probes stop before repository provisioning, provider
initialization, or any model call. The runner first claims the fresh output
directory atomically; a failed probe intentionally leaves that lock receipt so
the failed experiment cannot later be overwritten.

## Security contract

The model API remains in the trusted controller. Every command reachable from
the model, task preparation, or a public project check runs under a macOS
Seatbelt profile with these properties:

- deny by default;
- no network;
- no process fork, background daemon, external process inspection, Mach lookup,
  Mach registration, or POSIX shared memory;
- read/write access only to the current disposable workspace and per-command
  scratch directory;
- Git metadata inside an agent workspace is read-only; host-side evidence
  capture rejects executable Git filters/diff drivers/includes and uses an
  isolated index, object store, environment, and disabled hooks;
- read-only access to the pinned runtime environment and system executables;
- no access to the suite, evaluator patches, repository cache, experiment
  output, previous-arm receipts, home directory, provider credentials, or host
  environment beyond a small allowlist.

Each agent shadow gets a new standalone Git object database with exactly one
public baseline commit. It has no remote, alternates, linked common directory,
hooks, reflogs, extra objects, or reference-fix history.

Hidden evaluation is a second phase. The terminal public candidate is copied
and hashed without loading hidden material. Only after generation returns and
all command processes are gone does the evaluator copy that frozen candidate,
apply the hidden patch, and run acceptance. The candidate hash is checked again
after evaluation.

## Receipts and formal validity

The immutable plan records the protocol, backend, policy digest, Seatbelt
binary digest, OS version, and successful capability probe. Each arm records a
matching attestation bound to the plan, arm identity, and candidate/evaluated
candidate digest. Missing or mismatched isolation evidence invalidates the
relevant formal gates during analyze-only replay.

Fake-provider runs remain permanently ineligible for formal conclusions. Runs
that skip preflight are also ineligible. The legacy `qqcode_benchmark.py`
runner continues to reject `local_artifact` execution because it does not emit
the paired isolation contract. Historical real-provider plan receipts without
fixture provenance remain analyzable but are descriptive-only.

Formal replay also requires one durable ready preflight receipt per frozen task:
baseline failure, reference success, matching seal digest, and no incident.
Each receipt is bound to the immutable plan digest and, for real-provider runs,
the exact isolation protocol/backend/policy/binary/OS evidence. Missing,
historical-unbound, or malformed preflight receipts invalidate all three gates. A batch
with no clean paired observation cannot yield Gates 1/2, and a batch with no
clean terminal FastPath observation cannot yield Gate 3. Gates 1/2 additionally
require at least 90% paired-clean coverage independently in every planned
simple/medium stratum; typed incidents cannot silently shrink the denominator.

## Platform and task limits

The current backend is `macos-seatbelt-v1`. It is intentionally forkless:
tests or build steps that require subprocesses fail closed instead of weakening
the boundary. Runtime environments must therefore be pre-provisioned and match
their sealed package stamp; the formal runner will not execute package
installers after evaluator artifacts exist. Linux, Windows, runtime bootstrap,
and subprocess-heavy tasks require a future OCI/VM backend with PID namespace
or cgroup teardown and must not fall back to unisolated execution.
