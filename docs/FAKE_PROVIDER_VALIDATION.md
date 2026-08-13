# Fake Provider Validation

## Purpose

Validate the paired experiment without credentials, network access, sealed tasks,
or model cost. Two layers are intentionally separate:

1. Synthetic receipt checks validate serialization and statistics quickly.
2. Offline calibration executes the real product path through fixture preflight,
   Automatic and Forced Full runs, candidate evidence, hidden acceptance, JSONL,
   and analyze-only reporting.

Neither layer estimates real model quality. Three calibration pairs are far too
small to pass or fail the pre-registered statistical gates.

## Full offline calibration

Use a new or empty output directory:

```bash
PATH="$PWD/.venv/bin:$PATH" python -m benchmarks.fake_calibration \
  --output-dir /tmp/qqcode-fake-calibration
```

The command creates a disposable, unsealed local Git fixture with three
behaviorally independent source files, public checks, hidden tests, and
reference patches. It exercises these Automatic outcomes:

- FastPath completes directly.
- The router selects FullAgent directly.
- A FastPath candidate fails its applicable public project check, records
  `verification_failed`, and FullAgent completes from a clean baseline.

It also executes the Forced Full arm for every task. No provider SDK is created:
`provider=fake` uses `qqcode.models.fake_adapter.FakeAdapter`, which only accepts
an explicit `QQCODE_FAKE_TASK=` JSON directive and has no network implementation.

Expected receipts include:

```text
fake_suite.json
fixture_audit.json
config.json
plan.json
preflight_receipts.jsonl
paired_runs.jsonl
analysis.json
runs/*/events.jsonl
runs/*/candidates/index.json
```

The command refuses a non-empty output directory so existing receipts cannot be
overwritten.

## Analyze-only replay

```bash
PATH="$PWD/.venv/bin:$PATH" python -m benchmarks.run_paired_experiment \
  --suite /tmp/qqcode-fake-calibration/fake_suite.json \
  --output-dir /tmp/qqcode-fake-calibration \
  --provider fake \
  --model fake-model \
  --reasoning-effort none \
  --order-seed 42 \
  --allow-unsealed \
  --analyze-only
```

This must print all three gates, including Gate 3 when the terminal FastPath
receipt is present. `--allow-unsealed` is mandatory because this disposable
calibration is deliberately ineligible for formal gates.

## Safety boundary

`local_artifact` keeps reference and hidden patches out of the baseline Git
object database, and the fake adapter never issues shell commands. It is not an
OS sandbox: a real model with shell access could read same-user files elsewhere
on the host. Both paired and legacy live runners therefore fail closed when a
non-fake provider is combined with `local_artifact`. Do not use this calibration
suite with OpenAI or Anthropic until evaluator artifacts have OS-level
isolation.

Project checks run in a complete disposable mirror of the candidate. Normal
runner caches are allowed and discarded. Any other path, type, content, or mode
mutation is a `verification_error`, checked after every command, and all side
effects are destroyed with the mirror rather than finalized as part of a
terminal FastPath result.

## Fast synthetic checks

The older synthetic check remains useful, but it does not run an agent or a
fixture:

```bash
PATH="$PWD/.venv/bin:$PATH" python benchmarks/test_fake_experiment.py
```

It covers configuration hashing, AB/BA assignment, JSONL round trips, batch
completeness, and statistics against constructed `RunRecord` objects.

## Automated verification

```bash
PATH="$PWD/.venv/bin:$PATH" python -m pytest \
  tests/test_fake_provider.py \
  tests/test_fake_calibration.py \
  tests/test_fake_experiment.py \
  tests/test_paired_experiment.py \
  tests/test_paired_statistics.py -q
```

## Interpretation boundary

A successful fake calibration proves that execution and measurement plumbing are
wired correctly. It does not prove completion-rate non-inferiority, cost savings,
or a ≤5% terminal FastPath false-positive upper bound. Those claims require the
pre-registered sealed suite and explicitly authorized real-model runs.

The recorded 2026-08-13 v4 calibration is summarized in
`docs/FAKE_CALIBRATION_20260813_V4.md`.
