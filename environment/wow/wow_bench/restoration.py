"""Strict per-case E0 task restoration and verification."""

from __future__ import annotations

import time
from typing import Any, Mapping

from .task_cleanup import TaskCleanup
from .instance import SNowInstance


def restore_e0_task_case(
    *,
    task_num: int,
    permutation_values: Mapping[str, Any],
    attempts: int = 20,
) -> dict[str, Any]:
    """Run idempotent task cleanup until a verification pass changes nothing.

    E0 cleanup talks to the same live ServiceNow instance as task execution.
    A temporary ServiceNow/network failure is therefore retried up to
    ``attempts`` times before a case is allowed to fail closed.
    """

    history: list[dict[str, Any]] = []
    for attempt in range(1, attempts + 1):
        try:
            cleanup = TaskCleanup(SNowInstance())
            method = getattr(cleanup, f"cleanup_task{task_num}")
            success, changed = method(dict(permutation_values))
            verify_success, verify_changed = method(dict(permutation_values))
            item = {
                "attempt": attempt,
                "success": bool(success),
                "changed_records": changed,
                "verification_success": bool(verify_success),
                "verification_changed_records": verify_changed,
            }
            history.append(item)
            if success and verify_success and not verify_changed:
                return {
                    "success": True,
                    "restoration_verified": True,
                    "attempts": history,
                }
        except Exception as exc:
            history.append(
                {
                    "attempt": attempt,
                    "success": False,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
            if attempt < attempts:
                delay = min(30.0, float(2 ** (attempt - 1)))
                print(
                    "E0 restoration transient failure "
                    f"task={task_num} attempt={attempt}/{attempts}; "
                    f"retrying in {delay:.1f}s: {type(exc).__name__}"
                )
                time.sleep(delay)
    return {
        "success": False,
        "restoration_verified": False,
        "attempts": history,
    }
