# FastPath 18-Task Paired Experiment Report

Report date: 2026-08-14

## Executive Conclusion

On the official 18-task contract set, Automatic routing completed every task and
reduced model calls and tokens substantially relative to Forced Full. FastPath was
not merely selected: it terminated successfully on 14 tasks, while four invalid
patch operations failed closed and were completed by Full Agent fallback.

The experiment supports two product claims:

1. Automatic preserved observed completion in this sample.
2. Automatic produced statistically positive model-call savings in this sample.

It does not establish the requested 5% upper bound for terminal FastPath false
positives. The observed value was zero failures in 14 terminal outcomes, but the
one-sided 95% upper confidence bound is 19.26%.

## Test Purpose

This experiment evaluates Automatic routing as one complete product feature. It is
not a test of whether FastPath can solve every task and it does not optimize hit
rate. An Automatic task counts as complete when hidden acceptance passes after any
of these paths:

- Terminal FastPath.
- Direct Full Agent routing.
- FastPath fail-closed escalation followed by Full Agent completion.

The three pre-specified product thresholds are:

| Threshold | Requirement |
|---|---|
| Completion non-inferiority | Automatic risk difference lower bound at least `-5pp` versus Forced Full. |
| Cost saving | Paired bootstrap 95% lower bound for model-call saving greater than zero. |
| Terminal false-positive control | One-sided 95% upper bound at most 5%. |

## Experiment Identity

| Field | Value |
|---|---|
| Experiment ID | `terra-contract18-runtime-calibrated-20260814-v1` |
| Model | `openai / gpt-5.6-terra / medium` |
| Design | Paired Automatic vs Forced Full with config-driven AB/BA order |
| Tasks | 18 total: 10 simple, 8 medium |
| Config hash | `36fe3fdccdb14129` |
| Plan SHA-256 | `a5e2b0313c36ec7b5399d911b9e80234030623e92079e63b62c91631513922e9` |
| Source HEAD during run | `a1965e8` |
| Source branch during run | `feature/cli-enhancement` |
| Paired records | 18 |
| Complete arms | 36 |
| Provider/environment incidents | 0 |

Each pair used the same task baseline, statement, allowed path, hidden acceptance,
and provisioned runtime. Order was balanced by the config hash/seed rather than by
observed outcomes. Hidden evaluator artifacts were protected by the verified macOS
Seatbelt backend; candidate generation closed before acceptance evaluation.

## Aggregate Results

| Measure | Automatic | Forced Full | Automatic difference |
|---|---:|---:|---:|
| Behavioral completion | 18/18 (100%) | 18/18 (100%) | 0.0pp |
| Model calls | 59 | 99 | 40 fewer (40.4%) |
| Total tokens | 73,046 | 174,952 | 101,906 fewer (58.2%) |
| Agent duration | 584.0 s | 614.2 s | 30.2 s lower (4.9%) |
| Retries | 0 | 0 | 0 |
| Structured-output errors | 0 | 0 | 0 |

Automatic path distribution:

| Path | Attempted | Acceptance complete |
|---|---:|---:|
| Terminal FastPath | 14 | 14 |
| Direct Full Agent | 0 | 0 |
| FastPath fallback to Full Agent | 4 | 4 |
| Routing errors | 0 | 0 |

All 18 final Automatic candidates changed exactly the one task-declared allowed
file. L1 confidence ranged from 0.94 to 0.99 with mean 0.979.

## Results by Difficulty

| Difficulty | Pairs | Terminal / fallback | Auto calls | Full calls | Call saving | Auto tokens | Full tokens | Token saving |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Simple | 10 | 7 / 3 | 38 | 53 | 28.3% | 44,198 | 83,217 | 46.9% |
| Medium | 8 | 7 / 1 | 21 | 46 | 54.3% | 28,848 | 91,735 | 68.6% |
| Combined | 18 | 14 / 4 | 59 | 99 | 40.4% | 73,046 | 174,952 | 58.2% |

Simple-task duration was 299.6 seconds for Automatic versus 260.9 seconds for
Forced Full. Three fallbacks made that stratum 14.8% slower despite lower calls and
tokens. Medium-task duration was 284.5 versus 353.2 seconds, making Automatic 19.5%
faster. Aggregate duration was 4.9% lower for Automatic, but duration was not a
pre-specified decision gate and should be treated as descriptive.

## Three-Threshold Analysis

| Threshold | Observed evidence | Result |
|---|---|---|
| Completion non-inferiority | RD `0.0pp`; paired 95% CI lower `-2.78pp`; margin `-5pp` | Pass by requested manual reading |
| Cost saving | 40.4% fewer calls; paired bootstrap 95% CI lower `21.65%` | Pass by requested manual reading |
| Terminal false-positive control | `0/14`; one-sided 95% upper bound `19.26%` | Not established |

The zero observed terminal failures are encouraging but not enough to prove a 5%
upper bound. With zero failures, approximately 59 independent terminal observations
are required for the same one-sided 95% upper bound to reach 5%. Repeating the same
tasks does not create fully independent task evidence.

## Per-Task Record

Positive call delta means Automatic used fewer model calls.

| Task | Difficulty | Order | Automatic path | Auto calls | Full calls | Call delta |
|---|---|---|---|---:|---:|---:|
| `cfg-flag-truthy-parse` | simple | AB | fallback: patch operation error | 8 | 5 | -3 |
| `duration-suffix-to-seconds` | simple | BA | terminal | 2 | 6 | +4 |
| `seq-dedupe-preserve-order` | simple | AB | fallback: patch operation error | 8 | 5 | -3 |
| `range-clamp-bounds` | simple | AB | terminal | 2 | 5 | +3 |
| `list-partition-predicate` | simple | BA | fallback: patch operation error | 8 | 5 | -3 |
| `text-truncate-ellipsis-width` | simple | BA | terminal | 2 | 6 | +4 |
| `bytes-human-readable-unit` | simple | BA | terminal | 2 | 5 | +3 |
| `fault-retryable-classification` | simple | BA | terminal | 2 | 6 | +4 |
| `csv-field-quote-escape` | simple | AB | terminal | 2 | 5 | +3 |
| `slug-collapse-and-trim` | simple | AB | terminal | 2 | 5 | +3 |
| `config-deep-merge-override` | medium | BA | terminal | 2 | 5 | +3 |
| `retry-backoff-schedule` | medium | BA | terminal | 2 | 8 | +6 |
| `querystring-repeat-and-empty` | medium | BA | terminal | 2 | 6 | +4 |
| `pool-state-lifecycle` | medium | BA | fallback: patch operation error | 7 | 7 | 0 |
| `diagnostic-redact-credentials` | medium | AB | terminal | 2 | 5 | +3 |
| `codec-roundtrip-type-fidelity` | medium | AB | terminal | 2 | 5 | +3 |
| `cli-flag-terminator-and-values` | medium | AB | terminal | 2 | 5 | +3 |
| `registry-duplicate-and-legacy-alias` | medium | AB | terminal | 2 | 5 | +3 |

## Fallback Analysis

The four fallback tasks were:

| Task | Automatic calls | Forced Full calls | Final result |
|---|---:|---:|---|
| `cfg-flag-truthy-parse` | 8 | 5 | Acceptance complete through Full Agent |
| `seq-dedupe-preserve-order` | 8 | 5 | Acceptance complete through Full Agent |
| `list-partition-predicate` | 8 | 5 | Acceptance complete through Full Agent |
| `pool-state-lifecycle` | 7 | 7 | Acceptance complete through Full Agent |

Every fallback was caused by `patch_operation_error`, not routing failure, provider
failure, environment failure, retry exhaustion, or hidden acceptance failure. This
is the intended safety behavior: FastPath did not terminate on an unapplied patch,
and Full Agent retained the opportunity to finish. The three simple fallbacks cost
three extra calls each relative to Forced Full and explain why simple-task duration
was worse even though aggregate cost remained lower.

## Calibration Lineage

Before runtime calibration, a three-task canary routed into FastPath but project
verification inherited the controller repository `.venv` from `PATH`. macOS
Seatbelt correctly denied reads of that unrelated `.venv/pyvenv.cfg`, causing valid
candidate patches to be classified as verification failures and escalated.

The repair bound model-triggered project checks to each task's pre-provisioned
runtime and forwarded the same command environment into FastPath verification. It
did not weaken network denial, process-fork denial, evaluator artifact protection,
shadow-workspace isolation, single-call design, or fail-closed fallback.

Three earlier FastPath patches were then replayed on clean baselines against hidden
acceptance and passed 3/3. A new three-task canary produced 3/3 terminal FastPath
completions. The complete run then produced 14 terminal completions and four safe
fallbacks.

## Formal Validity Boundary

The analysis file records `gated_verdict_valid=false` and
`formal_eligible=false`. Its invalid reason is:

```text
exploratory or unapproved suite is not eligible for formal gates; preflight
receipts do not prove fixture readiness
```

This does not mean the product failed. All 36 arms completed acceptance and the
batch/arm audits are complete. It means the historical run used an unsealed
machine-local manifest and all 18 preflight records fail the current identity
contract. Sealing or editing the suite after observing results would invalidate the
protocol, so the historical receipt is reported without retroactive relabeling.

As of v1.5.0, these 18 source-defined contract tasks are the project's official
test set. A future formal experiment must build, seal, and approve the exact
machine-local manifest before any model output is generated.

## Receipt Integrity

Raw evidence remains in the ignored local directory
`benchmarks/results/terra-contract18-runtime-calibrated-20260814-v1/`. The tracked
machine-readable summary contains the following receipt hashes:

| Receipt | SHA-256 |
|---|---|
| `plan.json` | `b82f87b89ae0c8c7688272be1ea1e8f0a4975b49cb244c9221485bb95f835766` |
| `config.json` | `3a2f7e17afb7f22113e5cdaecab6134d56df2bee759e14e51bf85ddc3826d137` |
| `preflight_receipts.jsonl` | `b8e0dcb27bde9095101edd47a9939eb2790b80df414732c367aacbb5e808cacc` |
| `paired_runs.jsonl` | `7d14a0e72abbfec84e862b435527dfa924b5ab4715c7c6dfbb41046801054745` |
| `analysis.json` | `4c0ade24d9d0246276f80ef13eacb100a1158387e0f2c6082a9bf7df8bad0fa1` |

The raw directory is not published because it contains runtime environments,
repository clones, event streams, and candidate patches. Publishing the compact
summary plus hashes preserves auditability without committing machine-local runtime
state or model traces.

## Final Product Reading

Automatic routing was effective on this experiment: it preserved 18/18 completion,
made FastPath genuinely terminal on 14 tasks, and saved 40.4% of model calls and
58.2% of tokens. Full Agent also completed 18/18, including every fallback, which is
strong evidence that the earlier low completion was a runtime-contract failure
rather than an inherent inability to solve these tasks.

The remaining safety claim must be stated precisely: zero terminal false positives
were observed, but the experiment is underpowered for the requested 5% confidence
bound. The next calibration target is the four patch-operation fallbacks, while the
next evidence target is more independent terminal observations under a pre-sealed
protocol.
