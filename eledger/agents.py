"""LLM roles of the E-Ledger harness."""

from __future__ import annotations

from typing import Any, Callable, Mapping

from .harness import Harness, to_text
from .ledger import WorldLedger
from .llm import LLM, LLMError

NO_FEEDBACK = "No validation feedback."


class AgentError(RuntimeError):
    """An agent could not satisfy its output contract within the repair budget."""

    def __init__(self, agent: str, calls: list[dict[str, Any]]) -> None:
        self.agent = agent
        self.calls = calls
        super().__init__(f"{agent} output stayed invalid after {len(calls)} attempts: {calls[-1].get('issues')}")


class Agent:
    """Render ``<name>_system.md`` / ``<name>.md``, call the model, repair on feedback.

    ``validate(output)`` returns an empty string when the output is accepted, or
    feedback text that is shown to the same agent through ``{{FEEDBACK}}``.
    """

    def __init__(
        self,
        llm: LLM,
        harness: Harness,
        name: str,
        *,
        max_repairs: int = 5,
        strict: bool = True,
        keep_prompts: bool = False,
    ) -> None:
        self.llm = llm
        self.harness = harness
        self.name = name
        self.max_repairs = max_repairs
        self.strict = strict
        self.keep_prompts = keep_prompts

    def __call__(
        self,
        fields: Mapping[str, Any],
        *,
        task_key: str | None = None,
        validate: Callable[[dict[str, Any]], str] | None = None,
    ) -> dict[str, Any]:
        system_name = f"{self.name}_system"
        system = (
            self.harness.render(system_name, fields, agent=self.name, task_key=task_key)
            if self.harness.has(system_name)
            else None
        )
        feedback = ""
        calls: list[dict[str, Any]] = []
        for _ in range(self.max_repairs + 1):
            user = self.harness.render(
                self.name, {**fields, "FEEDBACK": feedback or NO_FEEDBACK}, agent=self.name, task_key=task_key
            )
            try:
                call = self.llm.json(system, user)
            except LLMError as exc:
                raise AgentError(self.name, calls + [{"issues": str(exc)}]) from exc
            output = call["output"]
            if output is None:
                issues = (
                    "OUTPUT FORMAT VALIDATION FAILED. Return exactly one complete JSON object "
                    "with no Markdown or prose."
                )
            else:
                issues = validate(output) if validate else ""
            if not self.keep_prompts:
                call.pop("system")
                call.pop("user")
            call["issues"] = issues
            calls.append(call)
            if not issues:
                return {"output": output, "raw": call["raw"], "calls": calls}
            feedback = f"Your previous output was:\n{to_text(output) if output else call['raw']}\n\n{issues}"
        if self.strict:
            raise AgentError(self.name, calls)
        return {"output": output or {}, "raw": calls[-1]["raw"], "calls": calls}


class StateTracker:
    """R_theta: extract task-relevant updates from tool feedback into W_D."""

    def __init__(self, agent: Agent) -> None:
        self.agent = agent

    def update(
        self,
        ledger: WorldLedger,
        fields: Mapping[str, Any],
        validate_ids: Callable[[dict[str, Any]], str] | None = None,
        *,
        task_key: str | None = None,
    ) -> dict[str, Any]:
        def validate(output: dict[str, Any]) -> str:
            errors = ledger.state.change_errors(
                output.get("actual_state_updates") or [], output.get("state_removals") or []
            )
            if errors:
                return (
                    "DYNAMIC STATE PATH VALIDATION FAILED. Rewrite the same reconciliation.\n"
                    f"Contract errors:\n{to_text(errors)}\n"
                    "Use only canonical Dynamic State collections and return one complete JSON object."
                )
            return validate_ids(output) if validate_ids else ""

        result = self.agent(fields, task_key=task_key, validate=validate)
        output = result["output"]
        delta = ledger.state.apply(output.get("actual_state_updates") or [], output.get("state_removals") or [])
        return {**output, "applied_state_delta": delta, "calls": result["calls"]}
