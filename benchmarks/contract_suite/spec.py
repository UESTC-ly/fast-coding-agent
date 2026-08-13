"""Task specification model for the sealed contract suite.

A contract task is a self-contained hermetic fixture: one module with a stated
behavioural gap, a hidden acceptance suite that only checks behaviour the
statement implies, and enough independent implementations to prove the
acceptance suite does not score implementation shape.

Every field here exists to satisfy one clause of the admission contract in
docs/FASTPATH_EFFECTIVENESS_TEST_PLAN.md section 5:

    statement           clause 1 (public behaviour, inputs, outputs, errors)
    hidden_test         clause 2 (only statement-derivable assertions)
    baseline            clause 3 (unmodified baseline fails acceptance)
    alternates          clause 4 (>=2 independent legitimate patches pass)
    mutants             clause 5 (no-op and >=3 near-miss mutants fail)
    public_test         clause 6 (target contract only; agent-visible check)
    runtime fields      clause 7 (offline, pinned, reproducible)

`baseline_behavior`, `target_behavior` and `success_criteria` are the schema v2
contract fields validated by benchmarks/task_contract.py at load time.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ContractTask:
    """One hermetic behavioural task with a machine-checkable contract."""

    task_id: str
    difficulty: str  # "simple" | "medium"
    behaviour_family: str
    module_path: str
    public_test_path: str
    hidden_test_path: str

    # Source variants. `baseline` is what the agent starts from; `reference` is
    # the author's fix. `alternates` are independent legitimate solutions that
    # must also pass, proving acceptance does not encode one implementation.
    baseline: str
    reference: str
    alternates: tuple[str, ...]

    # Near-miss implementations that must FAIL the hidden suite. The no-op case
    # (baseline unchanged) is checked separately and need not be repeated here.
    mutants: tuple[str, ...]

    public_test: str
    hidden_test: str

    statement: str
    baseline_behavior: str
    target_behavior: str
    success_criteria: tuple[str, ...]

    # Populated only when a task needs a non-default interpreter or packages.
    runtime_packages: tuple[str, ...] = field(default=())

    def __post_init__(self) -> None:
        if self.difficulty not in {"simple", "medium"}:
            raise ValueError(
                f"{self.task_id}: difficulty must be simple or medium, "
                f"got {self.difficulty!r}"
            )
        if len(self.alternates) < 2:
            raise ValueError(
                f"{self.task_id}: admission clause 4 needs >=2 alternate "
                f"implementations, got {len(self.alternates)}"
            )
        if len(self.mutants) < 3:
            raise ValueError(
                f"{self.task_id}: admission clause 5 needs >=3 mutants, "
                f"got {len(self.mutants)}"
            )
        if len(self.success_criteria) < 2:
            raise ValueError(
                f"{self.task_id}: contract needs >=2 success criteria, "
                f"got {len(self.success_criteria)}"
            )
        if self.baseline == self.reference:
            raise ValueError(f"{self.task_id}: reference does not change baseline")
