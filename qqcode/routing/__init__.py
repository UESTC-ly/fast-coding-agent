"""Routing package: task classification and FastPath execution."""

from qqcode.routing.fastpath import (
    FastPathInput,
    FastPathResult,
    PatchOperationError,
    apply_patch_operations,
    execute_fastpath,
)
from qqcode.routing.router import RoutingDecision, RoutingResult, route_task

__all__ = [
    "FastPathInput",
    "FastPathResult",
    "PatchOperationError",
    "RoutingDecision",
    "RoutingResult",
    "execute_fastpath",
    "apply_patch_operations",
    "route_task",
]
