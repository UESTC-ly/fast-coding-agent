# Contract Task Suite

A sealed, pre-registered task suite for validating FastPath routing effectiveness with admission-audited fixtures.

## Purpose

This suite exists to validate the **Automatic routing mechanism as a complete product feature** — not FastPath accuracy in isolation. The three-gate validation tests whether:

1. **Non-inferiority**: Automatic mode (FastPath + upgrade fallback) completes tasks at a rate not worse than Forced Full
2. **Cost savings**: Automatic mode reduces model calls compared to Forced Full
3. **Safety**: Terminal FastPath false-positive rate stays below threshold

## Task Admission Contract

Every task in the registry must satisfy these clauses before being written to the manifest:

1. **Baseline fails acceptance**: The unmodified baseline must fail the hidden acceptance suite (clause 3)
2. **Baseline provides reproducer**: The baseline must fail its own agent-visible public check, giving FastPath a signal to self-verify (clause 6)
3. **Reference passes both suites**: The author's fix and every alternate solution must pass both public and hidden tests (clause 4)
4. **Mutants fail acceptance**: Every near-miss mutant (off-by-one, wrong constant, etc.) must fail the hidden suite, proving acceptance catches plausible errors (clause 5)

Tasks are audited by **execution** — every baseline, reference, alternate, and mutant is run against both suites. A task admitted on unverified evidence would invalidate the entire experiment.

## Structure

```
benchmarks/contract_suite/
├── spec.py              ContractTask dataclass
├── tasks_simple.py      10 tasks: bounded local behavior changes
├── tasks_medium.py      8 tasks: multi-branch or subsystem semantic changes
└── build.py             Audit runner and suite builder

tests/
└── test_contract_suite.py   34 tests locking admission rules and registry shape
```

## Current Registry

**Simple tier (10 tasks):**
- `cfg-flag-truthy-parse`: Parse boolean config flags with Python truthiness
- `duration-suffix-to-seconds`: Parse duration suffixes into seconds
- `range-clamp-bounds`: Clamp numeric values to a valid range
- `seq-dedupe-preserve-order`: Deduplicate list while preserving first occurrence order
- `list-partition-predicate`: Partition a sequence by a predicate
- `text-truncate-ellipsis-width`: Truncate text with ellipsis respecting width limit
- `bytes-human-readable-unit`: Format byte counts using readable units
- `fault-retryable-classification`: Classify retryable failures
- `csv-field-quote-escape`: Quote and escape CSV fields
- `slug-collapse-and-trim`: Normalize and trim slugs

**Medium tier (8 tasks):**
- `config-deep-merge-override`: Deep-merge nested config dicts with override semantics
- `retry-backoff-schedule`: Implement exponential backoff with jitter for retries
- `querystring-repeat-and-empty`: Handle repeated and empty query string parameters
- `pool-state-lifecycle`: Enforce pool state transitions
- `diagnostic-redact-credentials`: Redact credentials from diagnostics
- `codec-roundtrip-type-fidelity`: Preserve types through codec round trips
- `cli-flag-terminator-and-values`: Parse CLI terminators and values
- `registry-duplicate-and-legacy-alias`: Reject duplicate registry entries and support legacy aliases

All tasks are stdlib-only (no external dependencies) to eliminate venv/package variability.

## Building the Suite

```bash
# Audit all tasks without writing output
python -m benchmarks.contract_suite.build --audit-only

# Build the full suite into a directory
python -m benchmarks.contract_suite.build --output-dir benchmarks/.cache/contract_v1
```

The built suite includes:
- `baseline/` — git repo with every task's broken baseline module
- `artifacts/*.reference.patch` — author's fix for each task
- `artifacts/*.hidden.patch` — hidden acceptance suite
- `contract_tasks.json` — manifest consumable by `run_paired_experiment.py`
- `fixture_audit.json` — per-task admission evidence

**Important:** The built suite is a machine-local artifact (absolute paths, nested git repo). It must be built into `benchmarks/.cache/` (already gitignored) or another throwaway location, never committed to the repository.

## Usage with Paired Experiment

```bash
# Build the suite
python -m benchmarks.contract_suite.build --output-dir benchmarks/.cache/contract_v1

# Run the paired experiment (requires explicit authorization — model calls cost money)
python -m benchmarks.run_paired_experiment \
    --suite-path benchmarks/.cache/contract_v1/contract_tasks.json \
    --output-dir benchmarks/results/contract-run-001 \
    --provider anthropic \
    --model claude-opus-4 \
    --reasoning-effort medium

# Analyze results
python -m benchmarks.fastpath_report \
    benchmarks/results/contract-run-001/paired_runs.jsonl
```

## Testing

```bash
# Run contract suite tests (includes 18 admission audits by execution)
pytest tests/test_contract_suite.py -v

# Quick registry audit
python -m benchmarks.contract_suite.build --audit-only
```

The test suite verifies:
- Registry shape: unique IDs, unique modules, disjoint strata
- Spec validation: rejects malformed ContractTask definitions
- Audit rules: baseline/reference/alternates/mutants admission clauses
- **Admission by execution**: every registered task's variants are run against both suites
- Build outputs: manifest structure, patch digests, seal protocol compatibility

## Design Rationale

### Why stdlib-only tasks?

External dependencies introduce venv build failures, version conflicts, and package availability variability that contaminate the routing signal. A task that fails because `pip install` timed out says nothing about FastPath effectiveness.

### Why execution-based admission?

A task whose mutants pass acceptance, or whose alternates fail it, would score implementation details rather than behavior. The only way to prove the fixture is sound is to **run every variant**.

### Why 18 instead of 60+60?

The official product test set is the current 18-task registry: 10 simple and 8 medium tasks. It is deliberately not a 60+60 suite. The admission contract and audit infrastructure are reusable, while each task remains independently executable and reviewable.

### Why separate simple/medium registries?

Paired statistics are computed within difficulty strata to control for task complexity. Separate modules make the boundary explicit and prevent accidental cross-contamination.

## Expanding the Registry

1. Add a new `ContractTask` to `tasks_simple.py` or `tasks_medium.py`
2. Run `pytest tests/test_contract_suite.py::test_task_satisfies_admission_contract` — it will parametrize over the new task
3. If the audit fails, the test output shows which clause was violated
4. Fix the task (tighten acceptance, add mutants, etc.) until the audit passes
5. Rebuild the suite

The admission contract is locked by the test suite; a task that passes the parametrized test is guaranteed to be sound.
