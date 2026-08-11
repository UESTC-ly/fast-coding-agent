# Design: unified Agent interaction layer

Status: implemented. This document began as the pre-implementation design record;
historical measurements and rejected alternatives remain below, while this section
states the current product contract.

`qqcodecli` now opens one Agent REPL. There is no product-level split between a
chat mode and a task mode: each input reaches the same routing and orchestration
pipeline. The LLM chooses whether the request needs a direct answer or repository
tools. `--task` remains a scriptable one-shot transport, and the hidden `--chat`
option is only a compatibility alias.

| Model output | Agent result |
|---|---|
| One or more tool calls | Execute them, return observations, and continue the ReAct loop. |
| No tool call, non-empty text | End successfully as `direct_response`. |
| No tool call, no non-empty text | Count one empty response; two consecutive empty responses become `stuck`. |

A direct answer with no file changes bypasses review and finalize because there
is nothing to apply. If earlier tool calls changed files and the model then ends
with text, the candidate still goes through the same acceptance, confirmation,
and finalize gates as an explicit `finish` result. FastPath remains an optional
patch optimization; it is not the conversational capability boundary.

## Current REPL command contract

The startup dashboard is display-only and never reads stdin. It shows the active
provider/model/effort, routing mode, repository, configured adapters, and one
collapsed configuration-origin row. The first prompt after the orange-cat mark
belongs to the Agent, so a natural-language request cannot be consumed as a
menu answer. Local controls are reserved under `/`; bare words remain model input.

| Command | Behavior |
|---|---|
| `/login` | Selects an OpenAI-compatible or Anthropic-compatible adapter with the arrow keys, accepts a base URL and visible paste-friendly API key, then atomically saves the user-level configuration with mode `0600`. It activates the credential in the current session but does not make a billed connection probe. |
| `/model [model]` | Arrow-key picker when no argument is supplied. Up/down changes model; left/right changes reasoning effort for either provider. Enter persists the default, `s` changes only this session, Esc cancels. |
| `/effort <level>` | Changes the active provider's effort without changing the model. OpenAI receives `reasoning_effort`; Anthropic receives `output_config.effort` and uses adaptive thinking for ordinary turns. |
| `/sessions` / `/resume [id]` | Lists sessions or switches to a stored conversation. No id resumes the most recent other session for the repository. |
| `/fork` | Copies the current turn history into a new session id. It does not clone the repository working tree. |
| `/status` / `/undo` / `/help` / `/quit` | Inspect state, reverse the latest in-process applied turn, show help, or exit. |

Model selection is fail-closed. Model and effort pins are scoped to their provider,
so a higher-precedence Anthropic provider setting cannot inherit a lower-precedence
OpenAI model. If no model is explicitly selected, both the REPL and `run_task`
stop before client construction and direct the user to `/model` or `--model`.
Adapter tier maps are not an automatic product fallback.

Undo snapshots are process-local. Both `/resume` and `/fork` clear the undo stack
when the active conversation changes, preventing a snapshot from one branch from
being applied while another branch is active.

## 0. Corrections to the handoff's premises

Three claims in the handoff brief do not match the code. They matter because two
of them change the design.

### 0.1 The baseline is not clean

The handoff states "424 tests 全绿, ruff / mypy 零告警". Measured on `clean-main`
at `bd93aec`:

| Check | Handoff claim | Actual |
|---|---|---|
| pytest | 424 green | **424 green** ✅ |
| ruff | 0 warnings | **13 errors** (9 auto-fixable) |
| mypy | 0 warnings | **8 errors** in 4 files |

So the "keep it green" constraint is only true of pytest. I will hold pytest at
424+ green and *not* increase ruff/mypy error counts, but I am not silently
adopting a false baseline. One mypy error is a real defect (§0.2).

### 0.2 `full_agent.py` defines its dataclasses twice

`FullAgentInput` and `FullAgentResult` are each declared twice — lines 33–57 and
again at 161–186 (`mypy: Name "FullAgentInput" already defined`). The second pair
silently wins at import time. They are currently identical, so there is no
behavioral bug *today*; it is a live trap, because editing the first copy (the one
a reader finds first, directly above `execute_full_agent`) changes nothing. Any
incremental-turn work adds fields here, so this gets fixed first.

### 0.3 `WorktreeWorkspace` silently discards uncommitted work — this is the key finding

The handoff says the shadow workspace starts "from clean baseline". It is stronger
and worse than that: `_try_git_worktree` runs `git worktree add --detach <root> HEAD`
(worktree.py:116-130), so the shadow is seeded from **the last commit**, not the
working tree. Verified directly:

```
real repo f.txt   -> DIRTY-UNCOMMITTED
worktree shadow   -> committed
```

There is no dirty-repo guard anywhere in `qqcode/` or `tests/` (grepped for
`is_dirty`, `status --porcelain`, `diff --quiet`). Consequences:

- **Today, single-shot:** run against a dirty repo and `finalize()` copies the
  shadow over the target, **destroying uncommitted changes**. `finalize` preserves
  `.git` but nothing else. This is a pre-existing data-loss bug, not one I am
  introducing.
- **For conversation, it is fatal.** Turn 2's shadow is seeded from `HEAD`. If
  turn 1 finalized without committing, turn 2 starts from a tree that *does not
  contain turn 1's work* and then finalizes over it — silently reverting the
  previous turn. Multi-turn cannot be built on `HEAD`-seeded worktrees.

This single fact drives §2.

## 1. Session state and storage

Session records live in a **separate SQLite file**, `.qqcode/sessions.db`, not in
`trace.db`. Rationale: `trace.db`'s schema is deliberately one flat wide row per
run for ad-hoc calibration queries (trace.py:23-53), and `ReplayEngine` scans
`traces` wholesale. Session rows have different lifetime and cardinality (one row
per session, many turns per row). Both are covered by the existing `.qqcode/`
gitignore rule.

Implemented schema (one row per session):

| Field | Type | Note |
|---|---|---|
| `session_id` | TEXT PK | uuid4 |
| `repo` | TEXT | resolved absolute path |
| `created_at` / `updated_at` | TEXT | ISO-8601 UTC, matching `trace.py` |
| `base_commit` | TEXT | 40-char sha captured at session start |
| `turns_json` | TEXT | ordered array of turn records |

Each turn record: `{task, mode, finish_reason, changed_files[], accepted, tokens}`.

`--resume <id>` loads by id; `--continue` loads the most recent session for the
resolved repo.

### 1.1 LangGraph checkpointer: explicitly out of scope for conversation state

The handoff suggests "把 checkpointer 真正接上". I am deliberately *not* using
LangGraph's checkpointer as the conversation store, for three reasons:

1. `langgraph.checkpoint.sqlite` **is not installed** (verified: `ModuleNotFoundError`;
   only `.memory` and `.base` resolve). Using it means a new dependency.
2. `MemorySaver` is instantiated *per compiled graph* inside `_compile_graph`
   (graph.py:221) with a fresh `uuid4` thread id per run (full_agent.py:91). It is
   process-local and dies with the process. It was never a persistence layer.
3. Its checkpoints hold the **ReAct message list** — the intra-task tool loop.
   That is the wrong granularity. Conversation state is "what did the user ask
   across turns, and what was accepted", which survives independently of whether
   any individual ReAct loop is replayable.

Reusing it would couple session durability to LangGraph's internal state format
for no gain. Sessions get their own store; the checkpointer keeps doing its
current job of in-run state.

## 2. Incremental task semantics (the hard decision)

Options considered:

- **(A) Keep one long-lived workspace across turns.** Rejected: a workspace that
  survives N turns accumulates unreviewed drift, and its `finalize` writes
  everything at once. Also holds a git worktree registration open indefinitely.
- **(B) Rebuild per turn from `HEAD`, replay accepted patches.** Rejected: replay
  is a diff-reapplication engine with conflict semantics — large, and it
  reintroduces the §0.3 bug for any work not yet committed.
- **(C) Rebuild per turn, seeded from the real working tree. ← chosen**

**Decision: each turn gets a fresh shadow, seeded from the repo's current working
tree state, not `HEAD`.** Turn N automatically builds on turn N−1 because turn
N−1's accepted output is *in the working tree*. No replay engine, no long-lived
workspace, and it fixes §0.3 for the single-shot path at the same time.

Implementation: add `seed: Literal["head", "worktree"] = "head"` to
`WorktreeWorkspace`. Default `"head"` preserves every existing test's behavior.
`"worktree"` overlays tracked-but-modified and untracked files onto the shadow
after `git worktree add` (or just uses the existing `copytree` fallback, which
*already* copies the live tree — the non-git path was always correct here). The
conversational layer passes `seed="worktree"`.

Additionally: a **dirty-repo guard** on the single-shot path. Before a
non-`dry_run` finalize seeded from `HEAD`, if the target has uncommitted changes,
refuse and tell the user to commit or stash. That closes the data-loss bug without
changing the default seeding semantics that 424 tests encode.

## 3. Acceptance becomes optional — two verdict sources

The design conflict is real and the handoff frames it correctly. Resolution: the
gate's *third* condition changes from "acceptance passed" to "**a verdict was
obtained**", with two possible sources:

| Situation | Verdict source | Behavior |
|---|---|---|
| Harness supplied, non-empty | `objective` | Unchanged from today: tests decide, auto-finalize. |
| No harness (interactive) | `user` | Present diff + summary, finalize only on explicit approval. |
| No harness, non-interactive | `none` | Current behavior: conditions 1–2 only. Unchanged. |

Critically, conditions 1 (valid finish state) and 2 (diff ⊆ expected files) are
**untouched in all three cases**. Only the third condition gains a human variant.
`all_passed([])` already returns `True` for the empty-harness case
(harness.py:237-243), so the objective path needs no change at all.

Mechanically this is a new optional `confirm: ConfirmCallback | None` parameter on
`run_task`. `None` (every existing caller, all 424 tests at that design snapshot)
= the previous one-shot behavior exactly. The REPL passes a callback that renders
the diff and prompts. Interactive and one-shot entry points therefore stay on one
code path rather than forking `orchestrator.py`.

## 4. Interruption and rollback

- **Ctrl-C mid-turn:** raises into `run_task`; the `with WorktreeWorkspace(...)`
  context manager (orchestrator.py:178, 244) already guarantees `cleanup()`. The
  shadow is discarded, the real repo is untouched, the REPL survives and the turn
  is logged as `interrupted`. Because finalize is the *only* path to the real repo
  and it runs last, interruption is inherently safe — nothing partial escapes.
- **User rejects a turn's result:** if not yet finalized, discard the shadow —
  free.

### 4.1 Undo — resolved, and not the way this section originally proposed

**Superseded.** This section originally planned to anchor undo on the session's
`base_commit` and therefore to *require a clean working tree at session start*.
That was abandoned during implementation, because git cannot do the job in the
case that matters most: `finalize` writes the working tree without committing, so
for an applied-but-uncommitted turn there is no commit to return to, and checking
out `base_commit` would additionally discard whatever the user had done by hand
before the session began.

`/undo` is instead **snapshot-based** (`qqcode/undo.py`). Accepting a turn keeps
what `build_review` already read to produce the diff — each changed file's
content on both sides. Undo replays that, so it is exact, scoped to one turn, and
independent of version control.

Consequences, all better than the original plan:

- **No clean-tree requirement.** A session can start in a dirty repository.
- **Per-turn, not per-session.** `/undo` reverses the last applied turn, which is
  what people mean by "undo", rather than resetting the whole conversation.
- **Refuses instead of merging.** If a file changed after the turn was applied,
  restoring it would silently discard that later edit, so the REPL reports the
  conflict and asks before proceeding.

Remaining limits, stated plainly:

- Binary files are reported unrestorable and left in place; their prior bytes
  were never captured.
- Undo history is per-process and deliberately not persisted — snapshots hold
  full file contents, so writing them to `sessions.db` would grow it with the
  size of the repository. A resumed session has nothing to undo and says so.

## 5. Implemented build order

1. Fix §0.2 duplicate dataclasses; fix the 8 mypy / 13 ruff errors. Baseline honest.
2. `seed=` on `WorktreeWorkspace` + dirty-repo guard (§0.3, §2). Tests for both.
3. Session store `.qqcode/sessions.db` (§1). Tests.
4. `confirm=` on `run_task` (§3). Tests for all three verdict sources.
5. `qqcode/repl.py` + `--resume` / `--continue` wiring (§1). Tests.

Each step keeps pytest green and does not raise ruff/mypy counts.

## 6. Resolved defect: L0 FastPath candidates without file hints

Found while auditing routing behaviour after the conversational layer landed.
**This predates the conversational work** and affects batch mode identically —
conversation only made it frequent enough to notice.

**Symptom.** Every FastPath attempt in live conversation traces declined and
escalated. Across four repositories: 5 `declined`, 8 `model_error` (the latter
were a dead Anthropic key, not a routing problem).

**Root cause.** All five declines had `files_hint_count = 0`. Every L0 branch in
`router.py` returns `files_hint=()` — L0 is a static rule, it decides *that* a
task is simple without identifying *which* files it touches. FastPath prefetches
file contents by `files_hint`, so it prefetched nothing, while its system prompt
told the model "Current file contents are provided below the task description"
and required whole-file replacement content. The model could not see the function
it was asked to change, so it took the prompt's documented exit and returned an
empty patch.

**Measured, same task and model, only the hint differing:**

| `files_hint` | outcome | tokens |
|---|---|---|
| `()` | declined → escalates to Full Agent | 745 wasted, then ~6,900 |
| `("calc.py",)` | success | 786 |

41 extra tokens for the hint avoids roughly 6,900. The waste lands precisely on
the simple, single-file tasks FastPath exists to win.

### 6.1 Fixed: resolution happens in FastPath, not in the router

The fix does not live in `router.py`, and none of the three options above were
adopted as written. Two facts decided it.

**`files_hint` has two roles, and only one of them wanted fixing.** For prefetch
it is advisory — a wrong guess costs tokens. For condition 3 it is a contract:
`unexpected = changed - set(files_hint)`. Populating it from guessed filenames
would trade `DECLINED` for a *worse* failure: a task naming `calc.py` whose
correct patch also touches `utils.py` becomes `UNEXPECTED_MODIFICATIONS`, and a
good patch is thrown away. A mutant implementing exactly that naive fix is
covered by `test_resolution_does_not_become_an_enforcement_contract`; it fails
with `expected: calc.py, unexpected: utils.py`.

So resolution feeds **prefetch only**. `files_hint` is untouched, and the trace's
`files_hint_count` stays 0 on the L0 route — which is the honest record, because
L0 still does not know the expected file set.

**A filename must be validated against the real tree, and the router has no
workspace.** `route_task` takes a task string and a `SkillIndex`; the workspace
is created later, inside `_try_fastpath`. Resolving in the router would mean
trusting unvalidated text. `resolve_prefetch_paths` therefore lives in
`fastpath.py`, which covers all three hint-less entry points at once: the L0 FAST
skill hint, the `fallback` route, and `mode="fast"` (orchestrator.py:131, which
passes `()` literally).

Resolution keeps only names that map to exactly one real file. Ambiguity is
declined rather than guessed — inlining an arbitrary `config.py` spends tokens on
misleading context, which is worse than sending none. Containment goes through
`workspace.read_file`, so the workspace's own `PathGuard` decides reachability:
note that `Path(root) / "/abs/path"` *discards* the root, so a naive `is_file()`
would happily confirm a file outside the workspace.

**A/B, real API (OpenAI, gpt-5.6-terra), 3 tasks, arm A monkeypatched back to
pre-fix behaviour:**

| arm | settled in FastPath | mean tokens | total |
|---|---|---|---|
| pre-fix | 0/3 (all `declined` → Full Agent) | 6,297 | 18,892 |
| fixed | 3/3 (`fastpath_ok`) | 868 | 2,604 |

**−16,288 tokens, −86.2%.** Traces confirm the mechanism rather than a
coincidence: both arms routed `l0` with `files_hint_count = 0` and the same
`L0: Skill routing hint suggests FastPath` reason; only `fastpath_reason`
differs (`declined` vs `ok`).

**Why `trace replay` could not validate this.** The handoff required replay, and
it does not apply here — stated plainly rather than worked around. `route_offline`
maps `(l0_triggered, l1_confidence, files_hint_count, task_length)` to a
*decision*; this fix changes what FastPath is shown *after* the decision, and
leaves every replay input identical. Replay is structurally blind to it. The
repository's trace store was also empty (0 rows), so the traces behind §6's
evidence no longer existed. Validation is instead: 24 tests, each verified by
mutation (13 mutants, all killed, including the naive-fix trap and a
computed-but-not-wired mutant that fails 4 tests), plus the real-API A/B above.

**Cost.** Resolution must not walk the repo: `list_files()` is O(repo). The
search is a bounded, depth-capped glob with vendored directories pruned. In the
production config (`use_git=True`, a git worktree of tracked files) resolution
costs ~0.001s. An earlier measurement of 3.3s was an artifact of probing with
`use_git=False`, whose `copytree` fallback pulls in this repo's untracked 1.5G
`benchmarks/` cache; the bound is kept because that fallback is a real code path.
