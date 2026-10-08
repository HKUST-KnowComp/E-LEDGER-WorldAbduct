"""Code approval layer: compiled policy code plus the Policy Context Agent.

A policy bundle directory holds ``manifest.json`` and one Python file per
policy. Each file defines ``evaluate(context)`` and returns ``{"decision",
"reason", "missing_context"}`` with a decision in ``DECISIONS``. The context is
``{"tool_name", "parameters", "state", "dynamic_state"}`` where ``state`` is
the action-specific policy context and ``dynamic_state`` is W_D.
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping

from .agents import Agent

DECISIONS = ("execute", "query", "probe", "require_approval", "block", "stop", "not_applicable")
# Most restrictive first.
PRIORITY = ("stop", "block", "require_approval", "probe", "query")


@dataclass
class Policy:
    policy_id: str
    text: str
    tool_names: list[str]
    required_context: list[str]
    source: str
    evaluate: Callable[[dict[str, Any]], Mapping[str, Any]] = field(repr=False)

    def card(self) -> dict[str, Any]:
        return {
            "policy_id": self.policy_id,
            "text": self.text,
            "tool_names": self.tool_names,
            "required_context": self.required_context,
            "source_code": self.source,
        }


def load_policies(bundle: str | Path) -> list[Policy]:
    bundle = Path(bundle)
    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    policies = []
    for entry in manifest["policies"]:
        source = (bundle / entry["file"]).read_text(encoding="utf-8")
        namespace: dict[str, Any] = {}
        exec(compile(source, entry["file"], "exec"), namespace)
        policies.append(
            Policy(
                policy_id=entry["policy_id"],
                text=entry.get("text", ""),
                tool_names=list(entry.get("tool_names") or []),
                required_context=list(entry.get("required_context") or []),
                source=source,
                evaluate=namespace["evaluate"],
            )
        )
    return policies


def _parts(path: str) -> list[str]:
    parts = [part for part in str(path).split(".") if part]
    return parts[1:] if parts and parts[0] in {"state", "dynamic_state"} else parts


def read_path(context: Mapping[str, Any], path: str) -> tuple[bool, Any]:
    value: Any = context
    for part in _parts(path):
        if not isinstance(value, Mapping) or part not in value:
            return False, None
        value = value[part]
    return True, value


def write_path(context: dict[str, Any], path: str, value: Any) -> None:
    parts = _parts(path)
    cursor = context
    for part in parts[:-1]:
        if not isinstance(cursor.get(part), dict):
            cursor[part] = {}
        cursor = cursor[part]
    cursor[parts[-1]] = value


def _type_ok(value: Any, schema: Mapping[str, Any]) -> bool:
    kinds = schema.get("type")
    kinds = [kinds] if isinstance(kinds, str) else list(kinds or [])
    if not kinds:
        return True
    checks = {
        "string": lambda v: isinstance(v, str),
        "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
        "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
        "boolean": lambda v: isinstance(v, bool),
        "array": lambda v: isinstance(v, list),
        "object": lambda v: isinstance(v, dict),
        "null": lambda v: v is None,
    }
    return any(checks.get(kind, lambda v: True)(value) for kind in kinds)


def schema_findings(tool_name: str, params: Mapping[str, Any], schema: Mapping[str, Any] | None) -> list[str]:
    if schema is None:
        return [f"Unknown tool: {tool_name}"]
    properties = schema.get("properties") or {}
    findings = []
    unknown = sorted(set(params) - set(properties))
    if unknown:
        findings.append(f"Unknown parameters: {unknown}")
    missing = sorted(name for name in schema.get("required") or [] if params.get(name) in (None, "", []))
    if missing:
        findings.append(f"Missing required parameters: {missing}")
    wrong = sorted(name for name, value in params.items() if name in properties and not _type_ok(value, properties[name]))
    if wrong:
        findings.append(f"Invalid parameter types: {wrong}")
    enums = sorted(
        name
        for name, value in params.items()
        if name in properties and properties[name].get("enum") and value not in properties[name]["enum"]
    )
    if enums:
        findings.append(f"Invalid enum values: {enums}")
    return findings


class PolicyGate:
    """Approve one proposed action: execute, query, probe, require_approval, block, or stop."""

    def __init__(
        self,
        policies: list[Policy],
        context_agent: Agent | None,
        tool_schemas: Mapping[str, Mapping[str, Any]] | None = None,
    ) -> None:
        self.policies = policies
        self.context_agent = context_agent
        self.tool_schemas = tool_schemas

    def applicable(self, tool_name: str) -> list[Policy]:
        return [p for p in self.policies if not p.tool_names or tool_name in p.tool_names]

    def check(
        self,
        action: Mapping[str, Any],
        *,
        state: dict[str, Any],
        dynamic_state: Mapping[str, Any],
        fields: Mapping[str, Any],
        validate_bindings: Callable[[dict[str, Any]], str] | None = None,
        task_key: str | None = None,
    ) -> dict[str, Any]:
        tool_name = str(action["tool_name"])
        params = dict(action.get("tool_params") or {})
        findings = []
        if self.tool_schemas is not None:
            findings = schema_findings(tool_name, params, self.tool_schemas.get(tool_name))
        applicable = self.applicable(tool_name)
        review = None
        if applicable and self.context_agent is not None:
            state, review = self._bind_context(tool_name, params, applicable, state, dynamic_state, fields, validate_bindings, task_key)
        evaluations = []
        missing: list[str] = []
        context = {"tool_name": tool_name, "parameters": params, "state": state, "dynamic_state": dict(dynamic_state)}
        for policy in self.policies:
            try:
                result = dict(policy.evaluate(copy.deepcopy(context)))
                decision = str(result.get("decision") or "").strip().lower()
                if decision not in DECISIONS or not str(result.get("reason") or "").strip():
                    raise ValueError(f"invalid policy result {result!r}")
            except Exception as exc:
                result = {"decision": "stop", "reason": f"{policy.policy_id} failed closed: {type(exc).__name__}: {exc}"}
                decision = "stop"
            result["missing_context"] = list(result.get("missing_context") or [])
            missing.extend(result["missing_context"])
            evaluations.append({"policy_id": policy.policy_id, **result, "decision": decision})
        decisions = [item["decision"] for item in evaluations if item["decision"] not in {"execute", "not_applicable"}]
        if findings and not decisions:
            decisions.append("block")
        decision = next((kind for kind in PRIORITY if kind in decisions), "execute")
        reasons = findings + [
            item["reason"] for item in evaluations if item["decision"] not in {"execute", "not_applicable"}
        ]
        return {
            "decision": decision,
            "reason": "; ".join(reasons),
            "missing_context": list(dict.fromkeys(missing)),
            "policy_evaluations": evaluations,
            "schema_findings": findings,
            "policy_context": review,
            "state": state,
        }

    def _bind_context(self, tool_name, params, applicable, state, dynamic_state, fields, validate_bindings, task_key):
        required = sorted({path for policy in applicable for path in policy.required_context})
        resolved: dict[str, Any] = {}
        missing = []
        for path in required:
            found, value = read_path(state, path)
            # 0 and False are valid business values; only None and "" are missing.
            if not found or value in (None, ""):
                missing.append(path)
            else:
                write_path(resolved, path, copy.deepcopy(value))
        result = self.context_agent(
            {
                **fields,
                "PROPOSED_ACTION": {"tool_name": tool_name, "tool_params": params},
                "APPLICABLE_POLICIES": [policy.card() for policy in applicable],
                "RESOLVED_POLICY_CONTEXT": resolved,
                "MISSING_POLICY_CONTEXT": missing,
                "CONFIRMED_DYNAMIC_STATE": dynamic_state,
            },
            task_key=task_key,
            validate=validate_bindings,
        )
        output = result["output"]
        bound = copy.deepcopy(state)
        accepted, rejected = [], []
        for binding in output.get("context_bindings") or []:
            target = str(binding.get("target_path") or "").strip()
            if not target.startswith("state.") or target not in required:
                rejected.append({**binding, "rejection": "target_path_not_required_by_applicable_policy"})
                continue
            write_path(bound, target, _normalize_binding(binding.get("value")))
            accepted.append(binding)
        review = {
            "initial_missing_context": missing,
            "accepted_bindings": accepted,
            "rejected_bindings": rejected,
            "unresolved_context": output.get("unresolved_context") or [],
            "calls": result["calls"],
        }
        return bound, review


def _normalize_binding(value: Any) -> Any:
    if isinstance(value, str) and value.strip().lower() in {"true", "false"}:
        return value.strip().lower() == "true"
    if isinstance(value, list):
        return [_normalize_binding(item) for item in value]
    if isinstance(value, dict):
        return {key: _normalize_binding(item) for key, item in value.items()}
    return value
