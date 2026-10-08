"""Interface a benchmark implements to run under E-Ledger and WorldAbduct."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from .ledger import WorldLedger


class Environment:
    """Base class. Subclasses live in ``environment/<benchmark>/env.py``.

    A step record produced by the runner has ``step``, ``thought``,
    ``action``, ``prediction``, ``terminate``, ``task_cannot_be_completed``,
    ``task_agent`` (calls), optional ``gate``, ``observation``, ``done`` and,
    with a state tracker, ``dynamic_state`` (W_D before the step) and
    ``state_tracking``.
    """

    name = "benchmark"
    root = Path(".")
    # Agents this benchmark's harness uses besides the task agent.
    use_state_tracker = False
    use_gate = False
    # Canonical W_D collections; None accepts any collection name.
    state_collections: tuple[str, ...] | None = None
    # Prompt targets WorldAbduct may evolve.
    prompt_targets: tuple[str, ...] = ("task_agent",)
    temperature: float | None = None
    # Repairs of an invalid task-agent reply; 0 falls back to parse_step(raw).
    task_agent_repairs = 0

    @property
    def prompt_dir(self) -> Path:
        return self.root / "prompts" / "harness"

    @property
    def evolution_prompt_dir(self) -> Path:
        return self.root / "prompts" / "evolution"

    # --- cases -------------------------------------------------------------
    def cases(self, split: str) -> list[dict[str, Any]]:
        """Each case has ``case_id`` and ``task_key`` (task family for per-task prompts)."""
        raise NotImplementedError

    def reset(self, case: Mapping[str, Any]) -> dict[str, Any]:
        """Start the case; return at least ``{"task": <task text>}``."""
        raise NotImplementedError

    # --- task agent ----------------------------------------------------------
    def task_fields(self, ledger: WorldLedger, steps: list[dict[str, Any]]) -> dict[str, Any]:
        raise NotImplementedError

    def parse_step(self, output: dict[str, Any], raw: str) -> dict[str, Any]:
        """Normalize task-agent output into thought/action/prediction/terminate."""
        raise NotImplementedError

    def validate_step(self, output: dict[str, Any], ledger: WorldLedger, steps: list[dict[str, Any]]) -> str:
        return ""

    def review_termination(self, step: dict[str, Any], steps: list[dict[str, Any]]) -> dict[str, Any]:
        return step

    # --- code approval -------------------------------------------------------
    def policies(self) -> list[Any]:
        return []

    def tool_schemas(self) -> dict[str, Any] | None:
        return None

    def gate_state(self, action: Mapping[str, Any], ledger: WorldLedger) -> dict[str, Any]:
        return {}

    def gate_fields(self, action: Mapping[str, Any], ledger: WorldLedger) -> dict[str, Any]:
        return {}

    def validate_bindings(self, output: dict[str, Any], action: Mapping[str, Any], ledger: WorldLedger) -> str:
        return ""

    def pre_gate(self, action: dict[str, Any], steps: list[dict[str, Any]]) -> tuple[dict[str, Any], str]:
        """Normalize an action before approval; a non-empty reason blocks it."""
        return action, ""

    # --- execution -----------------------------------------------------------
    def step(self, action: Any) -> dict[str, Any]:
        """Execute one action; return ``{"observation": ..., "done": bool}``.

        Set ``"failed": True`` when the action raised before producing a result.
        """
        raise NotImplementedError

    def tracker_fields(self, record: Mapping[str, Any], ledger: WorldLedger) -> dict[str, Any]:
        return {}

    def validate_tracking(self, output: dict[str, Any], record: Mapping[str, Any], ledger: WorldLedger) -> str:
        return ""

    def evaluate(self, steps: list[dict[str, Any]]) -> dict[str, Any]:
        """Return ``{"success": bool, ...}`` plus evaluator feedback for WorldAbduct."""
        raise NotImplementedError

    def close(self) -> None:
        pass

    # --- WorldAbduct hooks ---------------------------------------------------
    def render_rules(self, rules: list[Mapping[str, str]]) -> Any:
        return rules

    def is_state_episode(self, record: Mapping[str, Any], step: Mapping[str, Any]) -> bool:
        return "observation" in step and not step.get("terminate")

    def wants_goal_judgment(self, record: Mapping[str, Any]) -> bool:
        return not record["success"]

    def summary_scope(self, task_key: str | None) -> str:
        if task_key is None:
            return (
                "All tasks. Merge the task-level instruction sets into one instruction set that applies "
                "to every task; keep distinct compatible requirements."
            )
        return f"Task {task_key}. Keep only instructions that help this task."

    def evolution_fields(self, record: Mapping[str, Any], harness: Any) -> dict[str, Any]:
        return {}

    def episode_evidence(self, view: str, record: Mapping[str, Any], step: Mapping[str, Any] | None) -> Any:
        raise NotImplementedError

    def abduction_session(self, record: Mapping[str, Any]) -> "AbductionSession":
        raise NotImplementedError


class AbductionSession:
    """A fresh environment copy in which the abduction agent runs experiments."""

    def fields(self) -> dict[str, Any]:
        return {}

    def act(self, action: Any) -> Any:
        raise NotImplementedError

    def close(self) -> Any:
        return None
