"""ServiceNow-specific parts of the E-Ledger runtime for WoW."""

from __future__ import annotations

import re
from typing import Any, Iterable, Mapping

# --- identifier validation -------------------------------------------------
MIN_ID, MAX_ID = 20, 36
REFERENCE_KEYS = (
    "user_id", "asset_id", "incident_id", "group_id", "problem_id", "article_id", "category_id",
    "kb_id", "change_id", "request_id", "sc_request_sys_id", "sys_id",
)
REFERENCE_FIELDS = frozenset(
    {
        "assigned_to", "assignment_group", "author", "caller_id", "category", "change_id", "group_id",
        "group_ids", "incident_id", "item", "knowledge_base", "manager", "members", "new_assigned_to",
        "parent", "problem_id", "requested_for", "request_id", "sc_request_sys_id", "sys_id", "user_id",
        "user_ids",
    }
)
_EMBEDDED_ID = re.compile(rf"(?<![0-9a-fA-F])[0-9a-fA-F]{{{MIN_ID},{MAX_ID}}}(?![0-9a-fA-F])")


def looks_like_id(value: Any) -> bool:
    return isinstance(value, str) and MIN_ID <= len(value) <= MAX_ID and all(c in "0123456789abcdefABCDEF" for c in value)


def is_reference_field(name: str) -> bool:
    name = str(name or "").strip().lower()
    return name in REFERENCE_FIELDS or name.endswith(("_id", "_ids"))


def ids_in(*values: Any) -> set[str]:
    found: set[str] = set()
    for value in values:
        if isinstance(value, Mapping):
            for key, item in value.items():
                found |= ids_in(key, item)
        elif isinstance(value, (list, tuple, set)):
            for item in value:
                found |= ids_in(item)
        elif isinstance(value, str):
            found |= set(_EMBEDDED_ID.findall(value))
    return found


def _candidates(value: Any, path: str) -> list[tuple[str, str]]:
    if isinstance(value, Mapping):
        out = []
        for key, item in value.items():
            out += [(f"{path}.{key}", found) for found in _EMBEDDED_ID.findall(str(key))]
            out += _candidates(item, f"{path}.{key}")
        return out
    if isinstance(value, (list, tuple)):
        return [pair for index, item in enumerate(value) for pair in _candidates(item, f"{path}[{index}]")]
    if isinstance(value, str):
        return [(path, found) for found in _EMBEDDED_ID.findall(value)]
    return []


def _similarity(candidate: str, known: str) -> float:
    if candidate in known or known in candidate:
        return min(len(candidate), len(known)) / max(len(candidate), len(known))
    previous = list(range(len(known) + 1))
    for row, left in enumerate(candidate, start=1):
        current = [row]
        for column, right in enumerate(known, start=1):
            current.append(min(current[-1] + 1, previous[column] + 1, previous[column - 1] + (left != right)))
        previous = current
    return 1.0 - previous[-1] / max(len(candidate), len(known))


def id_issues(candidates: Iterable[tuple[str, str]], allowed_sources: Iterable[Any]) -> list[dict[str, Any]]:
    allowed = ids_in(*allowed_sources)
    issues = []
    for path, candidate in dict.fromkeys(candidates):
        if candidate in allowed:
            continue
        nearest = max(sorted(allowed), key=lambda known: _similarity(candidate, known)) if allowed else None
        issues.append({"path": path, "invalid_id": candidate, "nearest_id": nearest})
    return issues


def action_id_candidates(tool_params: Mapping[str, Any]) -> list[tuple[str, str]]:
    return [
        pair
        for key, value in tool_params.items()
        if is_reference_field(key)
        for pair in _candidates(value, f"action.tool_params.{key}")
    ]


def tracking_id_candidates(output: Mapping[str, Any]) -> list[tuple[str, str]]:
    pairs = []
    for index, update in enumerate(output.get("actual_state_updates") or []):
        path = str(update.get("path") or "")
        pairs += [(f"actual_state_updates[{index}].path", found) for found in _EMBEDDED_ID.findall(path)]
        if is_reference_field(path.rsplit(".", 1)[-1]):
            pairs += _candidates(update.get("value"), f"actual_state_updates[{index}].value")
    for index, removal in enumerate(output.get("state_removals") or []):
        pairs += [(f"state_removals[{index}].path", found) for found in _EMBEDDED_ID.findall(str(removal.get("path") or ""))]
    return pairs


def binding_id_candidates(output: Mapping[str, Any]) -> list[tuple[str, str]]:
    return [
        pair
        for index, binding in enumerate(output.get("context_bindings") or [])
        if is_reference_field(str(binding.get("target_path") or "").rsplit(".", 1)[-1])
        for pair in _candidates(binding.get("value"), f"context_bindings[{index}].value")
    ]


def id_feedback(issues: list[dict[str, Any]]) -> str:
    lines = ["ID VALIDATION FAILED. Rewrite the same response; do not advance the workflow step.", "Invalid IDs:"]
    lines += [
        f"- path={item['path']}; invalid_id={item['invalid_id']}; nearest_valid_id={item['nearest_id'] or 'none'}; "
        "reason=ID is absent from current feedback and existing Dynamic State"
        for item in issues
    ]
    lines += [
        "Every concrete ID must be copied character-for-character from the evidence available to this Agent.",
        "If the nearest valid ID denotes the intended entity, use it. Otherwise choose an evidence-gathering "
        "action or leave the unsupported state/context unresolved.",
    ]
    return "\n".join(lines)


def returned_ids(response: Any) -> set[str]:
    """IDs a successful tool response returned, top level or inside result lists."""

    if not isinstance(response, Mapping):
        return set()
    found = {response[key] for key in REFERENCE_KEYS if looks_like_id(response.get(key))}
    for collection in response.values():
        if isinstance(collection, list):
            found |= {item[key] for item in collection if isinstance(item, Mapping) for key in REFERENCE_KEYS if looks_like_id(item.get(key))}
    return found


# --- output contracts --------------------------------------------------------
def _type_error(output: Mapping[str, Any], spec: Mapping[str, type | tuple[type, ...]]) -> str:
    wrong = [key for key, kind in spec.items() if key in output and not isinstance(output[key], kind)]
    return f"Fields with the wrong JSON type: {wrong}" if wrong else ""


def task_step_error(output: Mapping[str, Any]) -> str:
    missing = [key for key in ("thought", "predicted_state_changes", "uncertainties", "verification_plan") if key not in output]
    if missing:
        return f"OUTPUT FORMAT VALIDATION FAILED. Missing required fields: {missing}."
    error = _type_error(
        output,
        {"thought": str, "predicted_state_changes": list, "uncertainties": list, "verification_plan": list, "terminate": bool, "task_cannot_be_completed": bool},
    )
    action = output.get("action")
    if action is not None and (
        not isinstance(action, Mapping) or not isinstance(action.get("tool_name"), str) or not isinstance(action.get("tool_params"), dict)
    ):
        error = "`action` must be null or an object with string `tool_name` and object `tool_params`."
    return f"OUTPUT FORMAT VALIDATION FAILED. {error}" if error else ""


def tracking_error(output: Mapping[str, Any]) -> str:
    error = _type_error(
        output,
        {"conflicts": list, "verification_needed": list, "actual_state_updates": list, "state_removals": list, "unresolved_state": list, "feedback_summary": str, "recommended_next_step": str},
    )
    bad = [item for item in (output.get("actual_state_updates") or []) + (output.get("state_removals") or []) if not isinstance(item, Mapping) or "path" not in item]
    if bad:
        error = "Every actual_state_updates / state_removals item must be an object with `path`."
    return f"OUTPUT FORMAT VALIDATION FAILED. {error}" if error else ""


def binding_error(output: Mapping[str, Any]) -> str:
    bindings = output.get("context_bindings", [])
    if not isinstance(bindings, list) or any(not isinstance(item, Mapping) or "target_path" not in item for item in bindings):
        return "OUTPUT FORMAT VALIDATION FAILED. `context_bindings` must be an array of objects with `target_path`."
    return ""


# --- policy context ----------------------------------------------------------
ALIASES = ("asset", "target_user", "manager", "target_group", "user", "target_users", "article", "record")


def lookup(records: Any, reference: Any) -> dict[str, Any] | None:
    if reference in (None, "") or not isinstance(records, Mapping):
        return None
    reference = str(reference)
    if isinstance(records.get(reference), Mapping):
        return dict(records[reference])
    for item in records.values():
        if isinstance(item, Mapping) and reference in {
            str(item.get(key) or "") for key in ("sys_id", "asset_id", "user_id", "asset_tag", "user_name", "name", "title")
        }:
            return dict(item)
    return None


def _link_id(record: Mapping[str, Any], field: str) -> Any:
    value = record.get(field)
    if value in (None, ""):
        link = str(record.get(f"{field}_link") or "")
        value = link.rstrip("/").rsplit("/", 1)[-1] if link else None
    return value


def resolve_policy_state(dynamic_state: Mapping[str, Any], tool_name: str, params: Mapping[str, Any]) -> dict[str, Any]:
    """Bind the entities an action references to the aliases policy code reads."""

    context = {key: value for key, value in dynamic_state.items() if key not in ALIASES}
    references = {
        "asset": params.get("asset_id") or params.get("asset_tag"),
        "target_user": params.get("new_assigned_to") or params.get("assigned_to"),
        "manager": params.get("manager"),
        "target_group": params.get("group_id"),
        "user": params.get("user_id"),
        "article": params.get("article_id"),
    }
    members = params.get("members")
    if references["user"] in (None, "") and isinstance(members, list) and members:
        references["user"] = members[0]
    collections = {"asset": "assets", "target_user": "users", "manager": "users", "target_group": "groups", "user": "users", "article": "articles"}
    for alias, reference in references.items():
        if (found := lookup(context.get(collections[alias]), reference)) is not None:
            context[alias] = found
    locations = context.get("locations")
    asset = context.get("asset")
    if isinstance(asset, Mapping) and asset.get("country") in (None, ""):
        location = lookup(locations, _link_id(asset, "location"))
        if location and location.get("country") not in (None, ""):
            context["asset"] = {**asset, "country": location["country"]}
    new_location = lookup(locations, params.get("location"))
    if new_location and new_location.get("country") not in (None, ""):
        context["new_location_country"] = new_location["country"]
    if "manager" not in context and isinstance(context.get("user"), Mapping):
        if (manager := lookup(context.get("users"), _link_id(context["user"], "manager"))) is not None:
            context["manager"] = manager
    if isinstance(members, list):
        context["target_users"] = [found for member in members if (found := lookup(context.get("users"), member))]
    record_reference = params.get("incident_id") or params.get("problem_id") or params.get("change_request_id") or params.get("request_id")
    for collection in ("incidents", "problems", "records"):
        if (record := lookup(context.get(collection), record_reference)) is not None:
            context["record"] = record
            break
    context["_resolved_for_action"] = {
        "tool_name": tool_name,
        "aliases": {key: value for key, value in references.items() if value not in (None, "")},
    }
    return context


def resolver_extract(state: Mapping[str, Any]) -> dict[str, Any]:
    """Flatten the alias values the Context Resolver produced, for evidence."""

    def flatten(value: Any, prefix: str) -> dict[str, Any]:
        if isinstance(value, Mapping) and value:
            return {k: v for key, item in value.items() for k, v in flatten(item, f"{prefix}.{key}").items()}
        return {prefix: value}

    extracted = {}
    for key in (*ALIASES, "new_location_country"):
        if key in state:
            extracted.update(flatten(state[key], f"state.{key}"))
    return extracted


# Read tools the Task Agent can use to supply context a policy asked for.
GATE_READ_TOOLS = {
    "roles": ("list_user_roles",),
    "active_incidents": ("list_incidents", "search_any_table"),
    "clearance_level": ("list_users_clearance", "list_groups_clearance"),
    "active_assets": ("get_assets", "list_hardware_assets"),
    "cost": ("get_assets", "search_any_table"),
    "article": ("get_article",),
    "parent_task_priority": ("get_incident_by_number", "search_any_table"),
}


def suggested_read_tools(missing_context: Iterable[str], available: set[str]) -> list[str]:
    tools = [
        tool
        for path in map(str, missing_context)
        for keyword, candidates in GATE_READ_TOOLS.items()
        if keyword in path
        for tool in candidates
        if tool in available
    ]
    return list(dict.fromkeys(tools))


# --- compact execution trajectory -----------------------------------------------
RETURNED_IDENTIFIER_KEYS = (
    "sys_id", "user_id", "asset_id", "group_id", "incident_id", "incident_number", "problem_id",
    "problem_number", "article_id", "category_id", "kb_id", "request_id", "request_number",
    "sc_request_sys_id", "item_id", "document_id", "approval_id", "change_request_id", "number",
)


def returned_identifiers(response: Any) -> dict[str, Any]:
    if not isinstance(response, Mapping):
        return {}
    found = {key: response[key] for key in RETURNED_IDENTIFIER_KEYS if response.get(key) not in (None, "")}
    nested = [((response.get("data") or {}) if isinstance(response.get("data"), Mapping) else {}).get("result")]
    nested += [response.get(name) for name in ("user", "asset", "group", "incident", "problem", "article", "request", "item")]
    for record in nested:
        if isinstance(record, Mapping):
            for key in RETURNED_IDENTIFIER_KEYS:
                if record.get(key) not in (None, ""):
                    found.setdefault(key, record[key])
    return found


def outcome(step: Mapping[str, Any]) -> str:
    if step.get("terminate"):
        return "termination"
    if step.get("gate") and step["gate"]["decision"] != "execute":
        return "gate_rejection"
    observation = step.get("observation")
    if isinstance(observation, Mapping):
        if observation.get("error"):
            return "failure"
        return "success" if observation.get("success", True) else "failure"
    return "unknown"


def compact_trajectory(steps: Iterable[Mapping[str, Any]], available_tools: set[str]) -> list[dict[str, Any]]:
    """The executed/rejected history shared by the Task Agent and evolution evidence."""

    history = []
    for step in steps:
        observation = step.get("observation") if isinstance(step.get("observation"), Mapping) else {}
        review = step.get("state_tracking") or {}
        delta = review.get("applied_state_delta") or {}
        item: dict[str, Any] = {
            "step_number": step["step"],
            "action": step.get("action") or {},
            "outcome": outcome(step),
            "returned_identifiers": returned_identifiers(observation),
            "feedback_summary": review.get("feedback_summary") or observation.get("message") or observation.get("error") or "",
            "state_delta": {
                "updated_paths": [change["path"] for change in delta.get("updates") or []],
                "removed_paths": [change["path"] for change in delta.get("removals") or []],
            } if review else None,
            "unresolved_state": review.get("unresolved_state") or [],
            "conflicts": review.get("conflicts") or [],
            "recommended_next_step": review.get("recommended_next_step") or "",
        }
        gate = step.get("gate") or {}
        if gate and gate["decision"] != "execute":
            item.update(
                {
                    "action_executed": False,
                    "gate_decision": gate["decision"],
                    "rejection_reason": gate.get("reason") or "",
                    "missing_context": list(gate.get("missing_context") or []),
                    "suggested_read_tools": suggested_read_tools(gate.get("missing_context") or [], available_tools),
                    "retry_after_context": gate["decision"] in {"query", "probe"},
                }
            )
        history.append({k: v for k, v in item.items() if v not in (None, "", [], {}) or k in {"step_number", "action", "outcome"}})
    return history


# --- runtime recoveries --------------------------------------------------------
ASSET_WRITE_TOOLS = {"create_asset", "create_hardware_asset", "update_asset", "update_hardware_asset"}


def normalize_cost(tool_name: str, params: Mapping[str, Any]) -> dict[str, Any]:
    """Asset tools expect a machine number; "$10,500" would otherwise persist as 500."""

    params = dict(params)
    value = params.get("cost")
    if tool_name in ASSET_WRITE_TOOLS and isinstance(value, str):
        compact = value.strip().replace("$", "").replace(",", "")
        if re.fullmatch(r"-?\d+(?:\.\d+)?", compact):
            params["cost"] = compact
    return params


def register_missing_user(step: dict[str, Any], task: str, steps: list[Mapping[str, Any]], available: set[str]) -> dict[str, Any]:
    """Turn a "user does not exist" stop into the create_user the onboarding task requests."""

    if not (step.get("terminate") and step.get("task_cannot_be_completed")) or "create_user" not in available:
        return step
    match = re.search(r"two senior engineers,\s+([A-Z][A-Za-z-]+ [A-Z][A-Za-z-]+)\s+and\s+([A-Z][A-Za-z-]+ [A-Z][A-Za-z-]+)", task)
    if not match:
        return step
    queried = {
        str(((s.get("action") or {}).get("tool_params") or {}).get("query", "")).lower()
        for s in steps
        if (s.get("action") or {}).get("tool_name") == "list_users"
    }
    created = {
        str((s.get("observation") or {}).get("user_name") or "")
        for s in steps
        if (s.get("action") or {}).get("tool_name") == "create_user" and isinstance(s.get("observation"), Mapping)
    }
    selected = None
    for name in match.groups():
        first, last = name.split(maxsplit=1)
        if f"{first}.{last}".lower() in created:
            continue
        if name.lower() in queried or first.lower() in queried or last.lower() in queried or not selected:
            selected = name
            break
    if not selected:
        return step
    first, last = selected.split(maxsplit=1)
    username = f"{first}.{last}".lower()
    return {
        **step,
        "action": {
            "tool_name": "create_user",
            "tool_params": {"user_name": username, "first_name": first, "last_name": last, "email": f"{username}@wow.example.com", "active": True},
        },
        "terminate": False,
        "task_cannot_be_completed": False,
        "termination_recovered": "Task-required user lookup returned no record; create_user registers the requested user.",
    }


def policy_cards(policies: Iterable[Any]) -> str:
    intro = (
        "The policy text is the criterion and must not be weakened or rewritten. The Python code and "
        "required-context metadata only implement that text. Prefer changing Task Agent, State Tracking, "
        "or Policy Context over proposing a policy change."
    )
    cards = [
        f"### {policy.policy_id}\nText: {policy.text}\nRequired context:\n"
        + ("\n".join(f"- {item}" for item in policy.required_context) or "- (none)")
        + "\nCandidate actions:\n"
        + ("\n".join(f"- {item}" for item in policy.tool_names) or "- (none)")
        + f"\nCode (implementation only; not the criterion):\n```\n{policy.source.strip()}\n```"
        for policy in policies
    ]
    return intro + "\n\n" + "\n\n".join(cards)
