"""Simple task collection."""

from __future__ import annotations

from benchmarks.contract_suite.spec import ContractTask
from benchmarks.contract_suite.tasks.api import API_TASKS
from benchmarks.contract_suite.tasks.cli import CLI_TASKS
from benchmarks.contract_suite.tasks.concurrency import CONCURRENCY_TASKS
from benchmarks.contract_suite.tasks.errors import ERROR_TASKS
from benchmarks.contract_suite.tasks.filesystem import FILESYSTEM_TASKS
from benchmarks.contract_suite.tasks.invariants import INVARIANT_TASKS
from benchmarks.contract_suite.tasks.parsing import PARSING_TASKS
from benchmarks.contract_suite.tasks.sequences import SEQUENCE_TASKS
from benchmarks.contract_suite.tasks.serialization import SERIALIZATION_TASKS
from benchmarks.contract_suite.tasks.validation import VALIDATION_TASKS

_ALL = (
    PARSING_TASKS
    + SEQUENCE_TASKS
    + API_TASKS
    + ERROR_TASKS
    + SERIALIZATION_TASKS
    + INVARIANT_TASKS
    + CLI_TASKS
    + VALIDATION_TASKS
    + FILESYSTEM_TASKS
    + CONCURRENCY_TASKS
)
SIMPLE_TASKS: tuple[ContractTask, ...] = tuple(t for t in _ALL if t.difficulty == "simple")
