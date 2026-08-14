"""Task families for the contract suite.

Each family module exports a tuple of ContractTask instances that share a
behavioral theme. The top-level tasks_simple and tasks_medium aggregators
collect the families into difficulty strata.
"""

from __future__ import annotations

# Individual family imports are done explicitly in tasks_simple.py and
# tasks_medium.py to avoid circular imports and to allow incremental task
# authoring without breaking the entire suite.
