# QQCode v1.5.0 Handoff

Updated: 2026-08-14

This is the only current handoff document. Older root-level handoff prompts and
stage/progress snapshots were removed because they described superseded task
counts, Git revisions, experiment rules, and runtime behavior.

## Project Positioning

QQCode is a general-purpose, repository-aware CLI coding agent. A user enters one
request through the interactive REPL or `--task`; the product decides whether to
answer directly, use tools, attempt FastPath, or use Full Agent.

The product objective is task completion, not FastPath hit rate. Automatic routing
is successful when hidden acceptance passes through any of these paths:

1. Terminal FastPath completion.
2. Direct Full Agent completion.
3. FastPath fail-closed escalation followed by Full Agent completion.

FastPath remains a single-call opportunity path. It does not become a second
iterative agent. Uncertainty, invalid patches, failed project checks, or unsafe
conditions must escalate to Full Agent from a clean shadow baseline.

## Stable Release

- Version: `1.5.0`
- Stable branch: `main`
- Stable tag: `v1.5.0`
- Development branch: `feature/cli-enhancement`
- Previous stable tag: `v1.4.0` at `6cdab67`

Use Git to resolve the exact release commit rather than copying a self-referential
commit hash into this file:

```bash
git rev-parse main
git rev-parse 'v1.5.0^{}'
```

Both commands must resolve to the same commit in the released checkout.

## Product State

### Automatic and FastPath

- L0/L1/L2 routing is reachable for the official contract tasks.
- FastPath candidates are applied only in disposable shadow workspaces.
- Project checks run with the task-provisioned runtime environment rather than
  inheriting the controller repository `.venv`.
- Project-check failure, patch-operation failure, or uncertainty escalates without
  mutating the real repository.
- Successful FastPath termination still requires deterministic verification and
  any configured acceptance harness.

### Full Agent

- A repository-changing task cannot be reported complete when no repository change
  was produced.
- A truncated model response terminates explicitly instead of being mistaken for
  success.
- Repeated identical tool failures receive one strategy-change recovery prompt;
  a continued repetition becomes `stuck`.
- Acceptance failure can trigger bounded validation-repair attempts in the same
  disposable workspace.
- Long tool histories are bounded before subsequent model calls.

### Command Permissions

Two command-access modes are available:

| Mode | Behavior |
|---|---|
| `confirm` | Allowlisted commands run directly; valid commands outside the allowlist require user confirmation. |
| `full` | Most valid commands run without confirmation inside the disposable workspace. |

Both modes preserve hard blocks for network/remote execution, shell interpreters,
destructive command forms, and remote/history-changing Git commands. Path guards,
write quotas, sanitized environments, shadow workspaces, and configured OS
isolation remain active. See [Command access](COMMAND_ACCESS.md).

### Evaluator Isolation

The paired runner can protect hidden evaluator artifacts with a verified macOS
Seatbelt boundary. Model-triggered commands cannot read evaluator material, use the
network, or fork child processes when that backend is active. Candidate generation
is closed before hidden acceptance runs against a standalone candidate repository.

## Official Test Set

The project now treats the current 18 contract tasks as its official FastPath
product test set. There is no 60+60 suite.

| Difficulty | Tasks |
|---|---:|
| Simple | 10 |
| Medium | 8 |
| Total | 18 |

Canonical task definitions live under `benchmarks/contract_suite/`. Generated
suites contain absolute paths and an embedded baseline Git repository, so they are
machine-local artifacts and must be built under `benchmarks/.cache/` or another
ignored directory. Do not commit or hand-edit a generated suite.

```bash
PATH="$PWD/.venv/bin:$PATH" python -m benchmarks.contract_suite.build --audit-only
PATH="$PWD/.venv/bin:$PATH" python -m benchmarks.contract_suite.build \
  --output-dir benchmarks/.cache/contract_v1
```

## Completed 18-Task Experiment

The completed paired run used `openai / gpt-5.6-terra / medium` with config-driven
AB/BA ordering. Automatic and Forced Full both completed all 18 tasks.

| Metric | Automatic | Forced Full |
|---|---:|---:|
| Completion | 18/18 | 18/18 |
| Model calls | 59 | 99 |
| Total tokens | 73,046 | 174,952 |
| Provider/environment incidents | 0 | 0 |

Automatic produced 14 terminal FastPath completions and four fail-closed
`patch_operation_error` escalations; all four fallbacks completed through Full
Agent. No task routed directly to Full Agent in this sample.

Product reading:

- Completion non-inferiority passed: risk difference `0.0pp`, paired 95% CI lower
  bound `-2.78pp`, margin `-5pp`.
- Model-call savings passed: `40.4%`, paired bootstrap 95% CI lower bound `21.65%`.
- Observed terminal false positives were `0/14`, but the one-sided 95% upper bound
  is `19.26%`; the requested 5% safety bound is not statistically established.

The run's formal runner verdict is `invalid`, not because either product arm failed,
but because that historical run used an unsealed machine-local manifest and its
preflight identities do not satisfy the current formal audit. The 18 tasks are the
official set going forward; historical receipts cannot be retroactively sealed.

Full details and the published machine-readable summary are in
[the experiment report](FASTPATH_18_TASK_EXPERIMENT_REPORT.md) and
[`docs/experiments/terra-contract18-runtime-calibrated-20260814-v1.json`](experiments/terra-contract18-runtime-calibrated-20260814-v1.json).

## Receipt Boundary

The immutable raw run remains local at:

```text
benchmarks/results/terra-contract18-runtime-calibrated-20260814-v1/
```

This directory is intentionally ignored because it contains approximately 38 MB of
runtime environments, repository clones, event streams, and candidate patches. Do
not rewrite it. The tracked experiment summary records SHA-256 hashes for the
relevant raw receipts so local evidence can be checked without publishing runtime
clones or model traces.

## Known Limitations

1. The false-positive safety gate remains statistically open. With zero observed
   failures, at least 59 independent terminal observations are required for the same
   one-sided 95% upper bound to reach 5%.
2. Four of 18 FastPath attempts produced `patch_operation_error`. Fallback made them
   product successes, but eliminating avoidable patch-shape failures can improve
   savings without weakening fail-closed behavior.
3. The completed run cannot be used as a formally sealed verdict. A future run must
   seal and approve its exact generated manifest before model output exists.
4. Generated contract-suite directories with embedded Git repositories are local
   artifacts. Source definitions and executable admission tests are the portable
   release surface.

## Verification Commands

Use the project virtual environment for all repository and Git-hook checks:

```bash
PATH="$PWD/.venv/bin:$PATH" python -m pytest tests -q
PATH="$PWD/.venv/bin:$PATH" ruff check .
PATH="$PWD/.venv/bin:$PATH" mypy qqcode benchmarks
PATH="$PWD/.venv/bin:$PATH" python -m compileall -q qqcode benchmarks
git diff --check
```

No command in this section makes Provider/API calls.

Fresh v1.5.0 release verification:

- Full test suite: `1229 passed, 2 xfailed`.
- Post-fix affected regression: `174 passed`.
- Ruff: passed.
- Mypy: no issues in 70 source files.
- Source compilation: passed with ignored experiment/runtime directories excluded.
- Contract admission audit: all 18 tasks passed, with 10 simple and 8 medium.
- `uv lock --check`, `git diff --check`, and experiment JSON validation: passed.

## Next Product Work

The next useful work is not to maximize FastPath routing. It is to preserve 18/18
completion while reducing the four patch-operation escalations and collecting more
independent terminal evidence under a sealed protocol. Any calibration change must
retain shadow isolation, deterministic project checks, explicit fallback, and the
same hidden acceptance boundary.
