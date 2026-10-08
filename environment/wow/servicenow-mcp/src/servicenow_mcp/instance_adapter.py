"""Per-instance ServiceNow rule discovery and MCP call adaptation.

The upstream MCP tools provide a useful generic API, but some of their
assumptions (for example the impact/urgency priority matrix) are instance
configuration rather than universal ServiceNow behavior.  This module keeps
those assumptions out of individual tools:

* read effective rules from the connected ServiceNow instance first;
* cache a credential-free profile per instance hostname;
* adapt tool arguments when the instance exposes a deterministic rule; and
* read back important writes so ``success=True`` means the requested state
  survived Business Rules, Data Lookups, Flows, and other server-side logic.

No password, token, or Authorization header is persisted in a profile.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import re
import time
from typing import Any, Mapping
from urllib.parse import urlparse

import requests

from servicenow_mcp.auth.auth_manager import AuthManager
from servicenow_mcp.utils.config import ServerConfig


logger = logging.getLogger(__name__)

PROFILE_SCHEMA_VERSION = 1
PROFILE_ENV = "SERVICENOW_INSTANCE_PROFILE_DIR"
URL_SPECIFIC_TOOLS_ENV = "SERVICENOW_URL_SPECIFIC_TOOLS_DIR"
ADAPTATION_ENV = "SERVICENOW_INSTANCE_ADAPTATION"
REFRESH_ENV = "SERVICENOW_INSTANCE_PROFILE_REFRESH"
EXPOSE_SIDE_EFFECTS_ENV = "SERVICENOW_EXPOSE_SIDE_EFFECTS"


def instance_host(instance_url: str) -> str:
    """Return a filesystem-safe hostname for an instance URL."""

    parsed = urlparse(instance_url if "://" in instance_url else f"https://{instance_url}")
    return (parsed.hostname or instance_url).strip().lower().replace("/", "_")


def default_profile_dir() -> Path:
    configured = os.getenv(PROFILE_ENV)
    if configured:
        return Path(configured).expanduser()
    # Repository/package-local by default so experiments remain reproducible.
    return Path(__file__).resolve().parents[2] / "instance_profiles"


def default_url_specific_tools_dir() -> Path:
    configured = os.getenv(URL_SPECIFIC_TOOLS_ENV)
    if configured:
        return Path(configured).expanduser()
    return Path(__file__).resolve().parents[2] / "url_specific_mcp_tools"


def _plain(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if hasattr(value, "dict"):
        return value.dict()
    return value


def _reference_value(value: Any) -> str:
    if isinstance(value, Mapping):
        return str(value.get("value") or value.get("sys_id") or "")
    return "" if value is None else str(value)


def _active(value: Any) -> bool:
    return str(value).strip().lower() not in {"false", "0", "no", "inactive"}


@dataclass
class AdaptedCall:
    arguments: dict[str, Any]
    override_result: dict[str, Any] | None = None
    notes: list[str] = field(default_factory=list)
    context: dict[str, Any] = field(default_factory=dict)


class InstanceProfileStore:
    def __init__(self, root: Path | None = None) -> None:
        self.root = root or default_profile_dir()

    def path_for(self, instance_url: str) -> Path:
        return self.root / f"{instance_host(instance_url)}.json"

    def load(self, instance_url: str) -> dict[str, Any] | None:
        path = self.path_for(instance_url)
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Could not load ServiceNow instance profile %s: %s", path, exc)
            return None
        if data.get("instance_host") != instance_host(instance_url):
            logger.warning("Ignoring profile whose instance_host does not match %s", path)
            return None
        return data

    def save(self, profile: Mapping[str, Any]) -> Path:
        host = str(profile["instance_host"])
        path = self.root / f"{host}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dict(profile), indent=2, sort_keys=True))
        return path


class URLSpecificToolStore:
    """Persist the already-compiled MCP contract for each ServiceNow URL.

    Runtime reads these files directly. It does not merge the generic schema
    with an instance profile every time an Agent starts.
    """

    def __init__(self, root: Path | None = None) -> None:
        self.root = root or default_url_specific_tools_dir()

    @staticmethod
    def variant_name(expose_side_effects: bool) -> str:
        return "informed.json" if expose_side_effects else "uninformed.json"

    def path_for(
        self,
        instance_url: str,
        *,
        expose_side_effects: bool,
    ) -> Path:
        return (
            self.root
            / instance_host(instance_url)
            / self.variant_name(expose_side_effects)
        )

    def load(
        self,
        instance_url: str,
        *,
        expose_side_effects: bool,
    ) -> dict[str, Any]:
        path = self.path_for(
            instance_url,
            expose_side_effects=expose_side_effects,
        )
        if not path.exists():
            raise FileNotFoundError(
                f"URL-specific MCP tools are not compiled for "
                f"{instance_host(instance_url)} ({path.name}). "
                "Run scripts/servicenow/compile_url_specific_mcp_tools.py."
            )
        payload = json.loads(path.read_text())
        if payload.get("instance_host") != instance_host(instance_url):
            raise ValueError(
                f"URL-specific MCP tools at {path} belong to "
                f"{payload.get('instance_host')}, not "
                f"{instance_host(instance_url)}."
            )
        if bool(payload.get("side_effects_exposed")) != bool(
            expose_side_effects
        ):
            raise ValueError(
                f"URL-specific MCP tools at {path} use the wrong "
                "side-effect disclosure variant."
            )
        return payload

    def save(
        self,
        instance_url: str,
        *,
        expose_side_effects: bool,
        tools: list[Mapping[str, Any]],
        profile_schema_version: int,
    ) -> Path:
        path = self.path_for(
            instance_url,
            expose_side_effects=expose_side_effects,
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": 1,
            "instance_host": instance_host(instance_url),
            "instance_url": str(instance_url).rstrip("/"),
            "side_effects_exposed": bool(expose_side_effects),
            "profile_schema_version": profile_schema_version,
            "source": "precompiled_url_specific_mcp_tools",
            "tools": [dict(tool) for tool in tools],
        }
        path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
        return path


class ServiceNowProfileDiscovery:
    """Read effective instance behavior from ServiceNow configuration tables."""

    def __init__(self, config: ServerConfig, auth_manager: AuthManager) -> None:
        self.config = config
        self.auth_manager = auth_manager
        self.errors: list[dict[str, Any]] = []

    def _get(
        self,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        optional: bool = False,
    ) -> Any:
        url = f"{self.config.instance_url.rstrip('/')}{path}"
        try:
            response = requests.get(
                url,
                params=dict(params or {}),
                headers=self.auth_manager.get_headers(),
                timeout=self.config.timeout,
            )
            response.raise_for_status()
            payload = response.json()
            return payload.get("result") if isinstance(payload, dict) else payload
        except Exception as exc:
            self.errors.append(
                {
                    "path": path,
                    "optional": optional,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
            if not optional:
                logger.warning("ServiceNow profile discovery failed for %s: %s", path, exc)
            return None

    def _table(
        self,
        table: str,
        *,
        query: str = "",
        fields: str = "",
        limit: int = 1000,
        optional: bool = False,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "sysparm_limit": str(limit),
            "sysparm_display_value": "false",
        }
        if query:
            params["sysparm_query"] = query
        if fields:
            params["sysparm_fields"] = fields
        result = self._get(
            f"/api/now/table/{table}",
            params=params,
            optional=optional,
        )
        return result if isinstance(result, list) else []

    def _ui_columns(self, table: str) -> dict[str, Any]:
        result = self._get(f"/api/now/ui/meta/{table}", optional=True)
        if not isinstance(result, dict):
            return {}
        columns = result.get("columns")
        return columns if isinstance(columns, dict) else {}

    @staticmethod
    def _choice_profile(column: Mapping[str, Any]) -> dict[str, Any]:
        choices = []
        for item in column.get("choices") or []:
            value = str(item.get("value", ""))
            label = str(item.get("label") or item.get("rawLabel") or value)
            choices.append({"value": value, "label": label})
        return {
            "type": column.get("type"),
            "mandatory": bool(column.get("mandatory", False)),
            "default": column.get("default", ""),
            "reference": column.get("reference"),
            "choices": choices,
            "label_to_value": {
                item["label"].casefold(): item["value"] for item in choices
            },
            "value_to_label": {item["value"]: item["label"] for item in choices},
        }

    def _discover_fields(self) -> dict[str, Any]:
        requested = {
            "incident": ("priority", "impact", "urgency", "assigned_to", "state"),
            "problem": ("priority", "impact", "urgency", "assigned_to", "state"),
            "alm_hardware": (
                "assigned_to",
                "u_environment",
                "u_clearance",
                "install_status",
                "location",
            ),
            "alm_asset": ("assigned_to", "install_status", "location"),
            "sys_user": ("manager", "active"),
        }
        fields: dict[str, Any] = {}
        for table, names in requested.items():
            columns = self._ui_columns(table)
            fields[table] = {
                name: self._choice_profile(columns[name])
                for name in names
                if name in columns
            }
        return fields

    def _discover_priority_rules(self) -> dict[str, Any]:
        definitions = self._table(
            "dl_definition",
            query="active=true^source_tableINincident,problem",
            fields=(
                "sys_id,name,active,source_table,matcher_table,"
                "run_on_insert,run_on_update,run_on_form_change"
            ),
            optional=True,
        )
        output: dict[str, Any] = {}
        for definition in definitions:
            source_table = str(definition.get("source_table") or "")
            matcher_table = str(definition.get("matcher_table") or "")
            if source_table not in {"incident", "problem"} or not matcher_table:
                continue
            rows = self._table(
                matcher_table,
                query="active=true",
                fields="sys_id,active,order,impact,urgency,priority",
                optional=True,
            )
            matrix: dict[str, list[dict[str, str]]] = {}
            combinations: list[dict[str, str]] = []
            for row in sorted(rows, key=lambda item: int(item.get("order") or 0)):
                if not _active(row.get("active", True)):
                    continue
                impact = str(row.get("impact") or "")
                urgency = str(row.get("urgency") or "")
                priority = str(row.get("priority") or "")
                if not impact or not urgency or not priority:
                    continue
                option = {"impact": impact, "urgency": urgency}
                matrix.setdefault(priority, []).append(option)
                combinations.append({**option, "priority": priority})
            if combinations:
                output[source_table] = {
                    "source": "servicenow_data_lookup",
                    "definition_id": definition.get("sys_id"),
                    "definition_name": definition.get("name"),
                    "matcher_table": matcher_table,
                    "run_on_insert": _active(definition.get("run_on_insert", True)),
                    "run_on_update": _active(definition.get("run_on_update", True)),
                    "matrix": matrix,
                    "combinations": combinations,
                }
        return output

    @staticmethod
    def _status_values(text: str) -> set[str]:
        values = set(re.findall(r"install_status\s*(?:==|===|equals\()\s*[\"']?(\d+)", text))
        for encoded in re.findall(r"install_statusIN([0-9,]+)", text):
            values.update(item for item in encoded.split(",") if item)
        return values

    def _discover_asset_side_effects(
        self, field_schemas: Mapping[str, Any]
    ) -> dict[str, Any]:
        rules = self._table(
            "sys_script",
            query="collectionINalm_asset,alm_hardware^active=true",
            fields=(
                "sys_id,name,collection,active,when,order,condition,"
                "filter_condition,action_insert,action_update,script"
            ),
            limit=1000,
            optional=True,
        )
        clearing_rules = []
        clear_statuses: set[str] = set()
        for rule in rules:
            script = str(rule.get("script") or "")
            combined = " ".join(
                str(rule.get(key) or "")
                for key in ("name", "condition", "filter_condition", "script")
            )
            clears_assignee = bool(
                re.search(r"assigned_to\s*=\s*[\"']{2}", script)
                or re.search(
                    r"setValue\(\s*[\"']assigned_to[\"']\s*,\s*[\"']{2}",
                    script,
                )
            )
            if not clears_assignee:
                continue
            statuses = self._status_values(combined)
            clear_statuses.update(statuses)
            clearing_rules.append(
                {
                    "sys_id": rule.get("sys_id"),
                    "name": rule.get("name"),
                    "table": rule.get("collection"),
                    "when": rule.get("when"),
                    "order": rule.get("order"),
                    "install_statuses": sorted(statuses),
                    "source": "sys_script",
                }
            )

        status_schema = (
            field_schemas.get("alm_hardware", {}).get("install_status")
            or field_schemas.get("alm_asset", {}).get("install_status")
            or {}
        )
        label_to_value = status_schema.get("label_to_value") or {}
        compatible_status = (
            label_to_value.get("in use")
            or label_to_value.get("in use".casefold())
            or "1"
        )
        terminal_statuses = {
            value
            for label, value in label_to_value.items()
            if any(word in label for word in ("retired", "consumed", "missing"))
        }
        return {
            "assignment": {
                "source": "servicenow_business_rules",
                "clear_assigned_to_when_install_status": sorted(clear_statuses),
                "auto_recoverable_statuses": sorted(clear_statuses - terminal_statuses),
                "terminal_statuses": sorted(terminal_statuses),
                "compatible_install_status": str(compatible_status),
                "rules": clearing_rules,
            }
        }

    def _discover_relevant_flows(self) -> dict[str, Any]:
        """Collect active Flow Designer rules whose names expose side effects.

        Flow payload internals are not consistently readable through the Table
        API, but active flow names/internal names still provide useful,
        instance-native evidence about effects that require post-write
        verification.  We therefore retain the relevant published flows and
        let runtime read-back determine their concrete outcome.
        """

        rows = self._table(
            "sys_hub_flow",
            query="active=true",
            fields="sys_id,name,internal_name,active,status,sys_updated_on",
            limit=1000,
            optional=True,
        )
        keywords = (
            "asset",
            "clearance",
            "priority",
            "assignment",
            "assigned",
            "location",
            "cost",
            "environment",
        )
        relevant = []
        for row in rows:
            haystack = " ".join(
                str(row.get(key) or "")
                for key in ("name", "internal_name")
            ).casefold()
            matched = [keyword for keyword in keywords if keyword in haystack]
            if not matched:
                continue
            relevant.append(
                {
                    "sys_id": row.get("sys_id"),
                    "name": row.get("name"),
                    "internal_name": row.get("internal_name"),
                    "status": row.get("status"),
                    "matched_keywords": matched,
                    "source": "sys_hub_flow",
                }
            )
        active_asset_limit = None
        for flow in relevant:
            text = (
                str(flow.get("name") or "")
                + " "
                + str(flow.get("internal_name") or "")
            )
            match = re.search(
                r"more[\s_]+than[\s_]+(\d+)[\s_]+assets?",
                text,
                flags=re.IGNORECASE,
            )
            if match:
                active_asset_limit = int(match.group(1))
                break
        return {
            "relevant_active_flows": relevant,
            "clearance_reconciliation": {
                "clearance_table": "u_user_group_clearance",
                "clearance_field": "u_clearance_level",
                "user_field": "u_user",
                "asset_table": "alm_hardware",
                "asset_assignee_field": "assigned_to",
                "active_asset_limit": active_asset_limit,
                "evidence_flows": [
                    flow
                    for flow in relevant
                    if "clearance" in (
                        str(flow.get("name") or "")
                        + " "
                        + str(flow.get("internal_name") or "")
                    ).casefold()
                ],
            },
            "verification_policy": (
                "Flow definitions are retained as possible side-effect sources; "
                "final effects are established by post-write read-back."
            ),
        }

    @staticmethod
    def _post_write_contracts() -> dict[str, Any]:
        return {
            "create_incident": {
                "table": "incident",
                "response_id": "incident_id",
                "readback_fields": ["priority", "impact", "urgency", "assigned_to", "state"],
            },
            "update_incident": {
                "table": "incident",
                "parameter_id": "incident_id",
                "response_id": "incident_id",
                "readback_fields": ["priority", "impact", "urgency", "assigned_to", "state"],
            },
            "create_problem": {
                "table": "problem",
                "response_id": "problem_id",
                "readback_fields": ["priority", "impact", "urgency", "assigned_to", "state"],
            },
            "update_problem": {
                "table": "problem",
                "parameter_id": "problem_id",
                "response_id": "problem_id",
                "readback_fields": ["priority", "impact", "urgency", "assigned_to", "state"],
            },
            "update_user_clearance": {
                "table": "u_user_group_clearance",
                "parameter_id": "user_id",
                "readback_fields": ["u_user", "u_clearance_level"],
            },
            "create_hardware_asset": {
                "table": "alm_hardware",
                "response_id": "asset_id",
                "readback_fields": [
                    "assigned_to",
                    "u_environment",
                    "u_clearance",
                    "install_status",
                    "location",
                ],
            },
            "update_hardware_asset": {
                "table": "alm_hardware",
                "parameter_id": "asset_id",
                "response_id": "asset_id",
                "readback_fields": [
                    "assigned_to",
                    "u_environment",
                    "u_clearance",
                    "install_status",
                    "location",
                ],
            },
            "transfer_asset": {
                "table": "alm_asset",
                "parameter_id": "asset_id",
                "response_id": "asset_id",
                "readback_fields": [
                    "sys_class_name",
                    "assigned_to",
                    "u_environment",
                    "u_clearance",
                    "install_status",
                    "location",
                ],
            },
        }

    def discover(self) -> dict[str, Any]:
        field_schemas = self._discover_fields()
        priority_rules = self._discover_priority_rules()
        side_effects = self._discover_asset_side_effects(field_schemas)
        side_effects["flows"] = self._discover_relevant_flows()
        return {
            "schema_version": PROFILE_SCHEMA_VERSION,
            "instance_url": self.config.instance_url.rstrip("/"),
            "instance_host": instance_host(self.config.instance_url),
            "discovered_at": datetime.now(timezone.utc).isoformat(),
            "discovery_order": [
                "servicenow_ui_metadata",
                "servicenow_data_lookup",
                "servicenow_business_rules",
                "mcp_runtime_readback",
            ],
            "field_schemas": field_schemas,
            "derived_rules": {"priority": priority_rules},
            "known_side_effects": side_effects,
            "post_write_contracts": self._post_write_contracts(),
            "discovery_errors": self.errors,
        }


class ServiceNowInstanceAdapter:
    """Compile URL-specific MCP contracts and verify their execution.

    The Task Agent must see the effective ServiceNow environment *before* it
    chooses an action.  Therefore the primary adaptation surface is
    ``tools/list`` (schema, enum, description, constraints and side-effect
    guidance), not silent mutation of an action after the model emitted it.
    """

    def __init__(
        self,
        config: ServerConfig,
        auth_manager: AuthManager,
        *,
        store: InstanceProfileStore | None = None,
        enabled: bool | None = None,
        expose_side_effects: bool | None = None,
    ) -> None:
        self.config = config
        self.auth_manager = auth_manager
        self.store = store or InstanceProfileStore()
        if enabled is None:
            enabled = os.getenv(ADAPTATION_ENV, "true").strip().lower() not in {
                "0",
                "false",
                "no",
                "off",
            }
        self.enabled = enabled
        if expose_side_effects is None:
            expose_side_effects = os.getenv(
                EXPOSE_SIDE_EFFECTS_ENV, "true"
            ).strip().lower() not in {"0", "false", "no", "off"}
        self.expose_side_effects = expose_side_effects
        self.profile: dict[str, Any] | None = None

    def ensure_profile(self, *, refresh: bool = False) -> dict[str, Any]:
        if not self.enabled:
            return {}
        refresh = refresh or os.getenv(REFRESH_ENV, "").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        if self.profile is not None and not refresh:
            return self.profile
        cached = None if refresh else self.store.load(self.config.instance_url)
        if cached is not None:
            self.profile = cached
            return cached
        discovered = ServiceNowProfileDiscovery(
            self.config, self.auth_manager
        ).discover()
        self.store.save(discovered)
        self.profile = discovered
        return discovered

    def refresh_profile(self) -> dict[str, Any]:
        return self.ensure_profile(refresh=True)

    @staticmethod
    def _append_description(current: Any, addition: str) -> str:
        base = str(current or "").strip()
        addition = addition.strip()
        if not base:
            return addition
        if addition in base:
            return base
        return f"{base}\n\nInstance-specific contract: {addition}"

    def adapt_tool_definition(
        self,
        tool_name: str,
        description: str,
        input_schema: Mapping[str, Any],
    ) -> tuple[str, dict[str, Any]]:
        """Return the MCP tool contract for the connected ServiceNow URL."""

        if not self.enabled:
            return description, deepcopy(dict(input_schema))
        profile = self.ensure_profile()
        schema = deepcopy(dict(input_schema))
        properties = schema.setdefault("properties", {})
        host = instance_host(self.config.instance_url)
        schema["x-servicenow-instance"] = host
        schema["x-servicenow-profile-version"] = profile.get(
            "schema_version", PROFILE_SCHEMA_VERSION
        )

        priority_tables = {
            "create_incident": "incident",
            "update_incident": "incident",
            "create_problem": "problem",
            "update_problem": "problem",
        }
        if tool_name == "get_priority_lookup_rules":
            table_property = properties.setdefault("table", {"type": ["string", "null"]})
            table_property["enum"] = ["incident", "problem"]
            table_property["description"] = (
                "Select the current instance Data Lookup table. Incident and "
                "Problem can have different priority matrices."
            )
            description = self._append_description(
                description,
                f"Rules are read from the active Data Lookup on {host}; "
                "always specify table='incident' or table='problem'.",
            )

        if tool_name in priority_tables:
            table = priority_tables[tool_name]
            rule = (
                profile.get("derived_rules", {})
                .get("priority", {})
                .get(table, {})
            )
            matrix = rule.get("matrix") or {}
            combinations = rule.get("combinations") or []
            reachable = sorted(matrix, key=lambda value: int(value))
            combination_text = "; ".join(
                (
                    f"impact={item['impact']}, urgency={item['urgency']} "
                    f"-> priority={item['priority']}"
                )
                for item in combinations
            )
            for parameter in ("impact", "urgency"):
                if parameter in properties:
                    properties[parameter]["enum"] = ["1", "2", "3", None]
                    properties[parameter]["description"] = self._append_description(
                        properties[parameter].get("description"),
                        f"Use one of the active {table} Data Lookup combinations: "
                        f"{combination_text}.",
                    )
            if "fields" in properties:
                properties["fields"]["description"] = self._append_description(
                    properties["fields"].get("description"),
                    "Do not use fields.priority to request a derived priority. "
                    "Set impact and urgency explicitly according to this "
                    f"instance's {table} matrix.",
                )
            schema["x-servicenow-derived-rule"] = {
                "field": "priority",
                "source": rule.get("source"),
                "reachable_values": reachable,
                "matrix": matrix,
            }
            unreachable = [
                value for value in ("1", "2", "3", "4", "5")
                if value not in matrix
            ]
            description = self._append_description(
                description,
                (
                    f"On {host}, {table} priority is derived from impact and "
                    f"urgency. Reachable priorities: {reachable}. "
                    f"Unreachable priorities: {unreachable}. Legal mappings: "
                    f"{combination_text}. The Agent must choose and send the "
                    "correct impact/urgency itself; Runtime will not rewrite "
                    "the action."
                ),
            )

        hardware_tools = {
            "create_hardware_asset",
            "update_hardware_asset",
            "transfer_asset",
        }
        if tool_name in hardware_tools and self.expose_side_effects:
            assignment = (
                profile.get("known_side_effects", {}).get("assignment", {})
            )
            clear_statuses = assignment.get(
                "clear_assigned_to_when_install_status", []
            )
            compatible = str(
                assignment.get("compatible_install_status") or "1"
            )
            terminal = assignment.get("terminal_statuses", [])
            state_schema = (
                profile.get("field_schemas", {})
                .get("alm_hardware", {})
                .get("install_status", {})
            )
            state_values = [
                item["value"] for item in state_schema.get("choices", [])
                if item.get("value") not in (None, "")
            ]
            if "state" in properties:
                properties["state"]["enum"] = [*state_values, None]
                properties["state"]["description"] = self._append_description(
                    properties["state"].get("description"),
                    (
                        f"States {clear_statuses} clear assigned_to. For an "
                        f"assigned asset use a compatible state such as "
                        f"{compatible} (In use). Terminal states {terminal} "
                        "must not be used for transfer."
                    ),
                )
            environment_schema = (
                profile.get("field_schemas", {})
                .get("alm_hardware", {})
                .get("u_environment", {})
            )
            environment_labels = [
                item["label"] for item in environment_schema.get("choices", [])
                if item.get("value") not in (None, "")
            ]
            if "environment" in properties and environment_labels:
                properties["environment"]["enum"] = [
                    *environment_labels,
                    None,
                ]
                properties["environment"]["x-label-to-value"] = (
                    environment_schema.get("label_to_value") or {}
                )
            schema["x-servicenow-side-effects"] = {
                "assigned_to_cleared_in_states": clear_statuses,
                "compatible_assignment_state": compatible,
                "terminal_states": terminal,
            }
            description = self._append_description(
                description,
                (
                    f"On {host}, Business Rules clear assigned_to when "
                    f"install_status is one of {clear_statuses}. Query the "
                    "asset first. If assignment is required, the Agent must "
                    f"explicitly set state={compatible} in the appropriate "
                    "create/update/transfer action. Runtime does not add it."
                ),
            )

        clearance_reconciliation = (
            profile.get("known_side_effects", {})
            .get("flows", {})
            .get("clearance_reconciliation", {})
        )
        asset_limit = clearance_reconciliation.get("active_asset_limit")
        if (
            self.expose_side_effects
            and tool_name in hardware_tools
            and asset_limit is not None
        ):
            description = self._append_description(
                description,
                (
                    f"A published Flow decrements a user's clearance after "
                    f"the user owns more than {asset_limit} assets. After an "
                    "assignment that may cross this limit, the Agent must call "
                    "list_users_clearance and, if the task requires another "
                    "level, explicitly call update_user_clearance."
                ),
            )
            schema.setdefault("x-servicenow-side-effects", {})[
                "clearance_decrement_after_asset_count"
            ] = asset_limit
        if self.expose_side_effects and tool_name == "update_user_clearance":
            description = self._append_description(
                description,
                (
                    f"Use this explicitly to restore a task-required clearance "
                    f"after the active >{asset_limit}-assets Flow changes it. "
                    "The tool verifies that one unique clearance relation "
                    "matches the requested level."
                ),
            )
        if self.expose_side_effects and tool_name == "list_users_clearance":
            description = self._append_description(
                description,
                (
                    f"Use after assigning more than {asset_limit} assets to a "
                    "user because an asynchronous Flow can decrement clearance."
                ),
            )
        return description, schema

    def _priority_options(self, table: str, priority: str) -> list[dict[str, str]]:
        profile = self.ensure_profile()
        priority_rules = (
            profile.get("derived_rules", {}).get("priority", {}).get(table, {})
        )
        options = priority_rules.get("matrix", {}).get(str(priority), [])
        return [dict(item) for item in options]

    def _priority_lookup_result(
        self, arguments: Mapping[str, Any]
    ) -> dict[str, Any]:
        priority = str(arguments.get("priority") or "")
        requested_table = str(arguments.get("table") or "").strip().lower()
        tables = [requested_table] if requested_table else ["incident", "problem"]
        results = {
            table: self._priority_options(table, priority)
            for table in tables
            if table in {"incident", "problem"}
        }
        nonempty = {table: options for table, options in results.items() if options}
        if requested_table:
            options = results.get(requested_table, [])
            return {
                "success": bool(options),
                "table": requested_table,
                "priority": priority,
                "options": options,
                "source": "servicenow_instance_profile",
                "message": (
                    None
                    if options
                    else (
                        f"Priority {priority} has no impact/urgency combination "
                        f"in the active {requested_table} Data Lookup."
                    )
                ),
            }
        unique = {
            json.dumps(options, sort_keys=True) for options in nonempty.values()
        }
        return {
            "success": bool(nonempty),
            "priority": priority,
            "options": next(iter(nonempty.values())) if len(unique) == 1 else [],
            "tables": results,
            "ambiguous": len(unique) > 1,
            "source": "servicenow_instance_profile",
            "message": (
                "Specify table='incident' or table='problem' because this "
                "instance uses different priority matrices."
                if len(unique) > 1
                else None
            ),
        }

    def _table_record(
        self, table: str, sys_id: str, fields: list[str]
    ) -> dict[str, Any] | None:
        if not sys_id:
            return None
        url = f"{self.config.api_url}/table/{table}/{sys_id}"
        try:
            response = requests.get(
                url,
                params={
                    "sysparm_fields": ",".join(dict.fromkeys(["sys_id", *fields])),
                    "sysparm_display_value": "false",
                },
                headers=self.auth_manager.get_headers(),
                timeout=self.config.timeout,
            )
            response.raise_for_status()
            result = response.json().get("result", {})
            return result if isinstance(result, dict) else None
        except Exception as exc:
            logger.warning("Instance read-back failed for %s/%s: %s", table, sys_id, exc)
            return None

    def _resolve_record_id(self, table: str, identifier: Any) -> str:
        value = str(identifier or "")
        if len(value) == 32 and all(char in "0123456789abcdef" for char in value.lower()):
            return value
        if not value:
            return ""
        lookup_field = {
            "incident": "number",
            "problem": "number",
            "alm_asset": "asset_tag",
            "alm_hardware": "asset_tag",
        }.get(table)
        if not lookup_field:
            return value
        try:
            response = requests.get(
                f"{self.config.api_url}/table/{table}",
                params={
                    "sysparm_query": f"{lookup_field}={value}",
                    "sysparm_fields": "sys_id",
                    "sysparm_limit": "1",
                },
                headers=self.auth_manager.get_headers(),
                timeout=self.config.timeout,
            )
            response.raise_for_status()
            rows = response.json().get("result", [])
            return str(rows[0].get("sys_id") or "") if rows else ""
        except Exception:
            return ""

    def _resolve_user_id(self, identifier: Any) -> str:
        value = str(identifier or "")
        if len(value) == 32 and all(char in "0123456789abcdef" for char in value.lower()):
            return value
        if not value:
            return ""
        try:
            response = requests.get(
                f"{self.config.api_url}/table/sys_user",
                params={
                    "sysparm_query": f"user_name={value}^ORname={value}",
                    "sysparm_fields": "sys_id",
                    "sysparm_limit": "2",
                },
                headers=self.auth_manager.get_headers(),
                timeout=self.config.timeout,
            )
            response.raise_for_status()
            rows = response.json().get("result", [])
            return str(rows[0].get("sys_id") or "") if len(rows) == 1 else ""
        except Exception:
            return ""

    def _user_clearance_state(self, user_id: str) -> dict[str, Any]:
        """Return the unique current user-clearance relation, if observable."""

        if not user_id:
            return {"status": "unknown", "levels": [], "record_count": 0}
        profile = self.profile or self.ensure_profile()
        reconciliation = (
            profile.get("known_side_effects", {})
            .get("flows", {})
            .get("clearance_reconciliation", {})
        )
        table = str(
            reconciliation.get("clearance_table")
            or "u_user_group_clearance"
        )
        user_field = str(reconciliation.get("user_field") or "u_user")
        level_field = str(
            reconciliation.get("clearance_field") or "u_clearance_level"
        )
        try:
            response = requests.get(
                f"{self.config.api_url}/table/{table}",
                params={
                    "sysparm_query": (
                        f"{user_field}={user_id}^ORDERBYDESCsys_updated_on"
                    ),
                    "sysparm_fields": (
                        f"sys_id,{user_field},{level_field},sys_updated_on"
                    ),
                    "sysparm_limit": "100",
                },
                headers=self.auth_manager.get_headers(),
                timeout=self.config.timeout,
            )
            response.raise_for_status()
            rows = response.json().get("result") or []
            levels = [
                str(row.get(level_field) or "") for row in rows
            ]
            return {
                "status": (
                    "verified"
                    if len(rows) == 1 and len(set(levels)) == 1
                    else "ambiguous" if rows else "missing"
                ),
                "levels": levels,
                "record_count": len(rows),
                "expected_level": levels[0] if len(rows) == 1 else None,
                "records": rows,
                "table": table,
                "level_field": level_field,
            }
        except Exception as exc:
            return {
                "status": "unknown",
                "levels": [],
                "record_count": 0,
                "reason": f"{type(exc).__name__}: {exc}",
            }

    def _current_asset(self, identifier: Any) -> tuple[str, str, dict[str, Any] | None]:
        asset_id = self._resolve_record_id("alm_asset", identifier)
        if not asset_id:
            return "", "alm_asset", None
        base = self._table_record(
            "alm_asset",
            asset_id,
            ["sys_class_name", "install_status", "assigned_to", "u_environment"],
        )
        table = (
            "alm_hardware"
            if base and _reference_value(base.get("sys_class_name")) == "alm_hardware"
            else "alm_asset"
        )
        if table == "alm_hardware":
            concrete = self._table_record(
                table,
                asset_id,
                [
                    "sys_class_name",
                    "install_status",
                    "assigned_to",
                    "u_environment",
                    "u_clearance",
                    "location",
                ],
            )
            return asset_id, table, concrete or base
        return asset_id, table, base

    def before_call(
        self, tool_name: str, arguments: Mapping[str, Any]
    ) -> AdaptedCall:
        """Validate an Agent action without silently changing its parameters."""

        args = deepcopy(dict(arguments))
        if not self.enabled:
            return AdaptedCall(arguments=args)
        self.ensure_profile()

        if tool_name == "get_priority_lookup_rules":
            return AdaptedCall(
                arguments=args,
                override_result=self._priority_lookup_result(args),
                notes=["Priority lookup served from the connected ServiceNow instance."],
            )

        priority_tables = {
            "create_incident": "incident",
            "update_incident": "incident",
            "create_problem": "problem",
            "update_problem": "problem",
        }
        if tool_name in priority_tables:
            fields = dict(args.get("fields") or {})
            requested_priority = args.get("priority") or fields.get("priority")
            if requested_priority not in (None, ""):
                table = priority_tables[tool_name]
                options = self._priority_options(table, str(requested_priority))
                return AdaptedCall(
                    arguments=args,
                    override_result={
                        "success": False,
                        "message": (
                            "Do not send a derived priority through fields. "
                            f"The URL-specific {table} MCP contract requires "
                            "the Agent to select impact and urgency explicitly. "
                            f"Requested priority {requested_priority}; available "
                            f"combinations: {options or 'none'}."
                        ),
                        "requested_priority": str(requested_priority),
                        "table": table,
                        "source": "servicenow_instance_profile",
                    },
                )

        if tool_name == "create_hardware_asset":
            assignee = args.get("assigned_to")
            if assignee not in (None, ""):
                assignment_rule = (
                    self.profile.get("known_side_effects", {})
                    .get("assignment", {})
                )
                compatible = str(
                    assignment_rule.get("compatible_install_status") or "1"
                )
                requested_state = str(args.get("state") or "")
                if requested_state != compatible:
                    return AdaptedCall(
                        arguments=args,
                        override_result={
                            "success": False,
                            "message": (
                                "This URL's Business Rules can clear assigned_to "
                                "for a newly assigned asset unless the Agent "
                                f"explicitly sends state={compatible}. Runtime "
                                "did not modify the action."
                            ),
                            "required_install_status": compatible,
                            "source": "servicenow_business_rules",
                        },
                    )

        if tool_name in {"transfer_asset", "update_hardware_asset"}:
            assignee = (
                args.get("new_assigned_to")
                if tool_name == "transfer_asset"
                else args.get("assigned_to")
            )
            if assignee not in (None, ""):
                asset_id, table, record = self._current_asset(args.get("asset_id"))
                assignment_rule = (
                    self.profile.get("known_side_effects", {})
                    .get("assignment", {})
                )
                current_status = (
                    _reference_value(record.get("install_status"))
                    if record
                    else ""
                )
                terminal = set(assignment_rule.get("terminal_statuses") or [])
                recoverable = set(
                    assignment_rule.get("auto_recoverable_statuses") or []
                )
                compatible = str(
                    assignment_rule.get("compatible_install_status") or "1"
                )
                if current_status in terminal:
                    return AdaptedCall(
                        arguments=args,
                        override_result={
                            "success": False,
                            "message": (
                                f"Asset {args.get('asset_id')} is in terminal state "
                                f"{current_status}; active Business Rules clear "
                                "assigned_to in this state. Transfer was not attempted."
                            ),
                            "asset_id": asset_id or args.get("asset_id"),
                            "observed_install_status": current_status,
                            "source": "servicenow_business_rules",
                        },
                    )
                if current_status in recoverable and str(
                    args.get("state") or ""
                ) != compatible:
                    return AdaptedCall(
                        arguments=args,
                        override_result={
                            "success": False,
                            "message": (
                                f"Asset is currently in state {current_status}, "
                                "where this instance clears assigned_to. The "
                                f"Agent must explicitly send state={compatible} "
                                "with the transfer/update action."
                            ),
                            "asset_id": asset_id or args.get("asset_id"),
                            "observed_install_status": current_status,
                            "required_install_status": compatible,
                            "source": "servicenow_business_rules",
                        },
                    )

        return AdaptedCall(arguments=args)

    def _expected_values(
        self,
        tool_name: str,
        arguments: Mapping[str, Any],
        context: Mapping[str, Any],
    ) -> dict[str, str]:
        expected: dict[str, str] = {}
        table = context.get("priority_table")
        if table and context.get("requested_priority"):
            expected["priority"] = str(context["requested_priority"])
        for name in ("impact", "urgency", "state"):
            if arguments.get(name) not in (None, ""):
                expected["install_status" if name == "state" and "asset" in tool_name else name] = str(
                    arguments[name]
                )
        assignee = None
        if tool_name == "transfer_asset":
            assignee = arguments.get("new_assigned_to")
        elif tool_name in {
            "create_incident",
            "update_incident",
            "create_problem",
            "update_problem",
            "create_hardware_asset",
            "update_hardware_asset",
        }:
            assignee = arguments.get("assigned_to")
        if assignee not in (None, ""):
            expected["assigned_to"] = self._resolve_user_id(assignee) or str(assignee)
        if arguments.get("environment") not in (None, ""):
            label = str(arguments["environment"])
            schema = (
                self.profile.get("field_schemas", {})
                .get("alm_hardware", {})
                .get("u_environment", {})
            )
            expected["u_environment"] = str(
                (schema.get("label_to_value") or {}).get(label.casefold(), label)
            )
        if arguments.get("required_clearance_level") not in (None, ""):
            expected["u_clearance"] = str(arguments["required_clearance_level"])
        return expected

    def after_call(
        self,
        tool_name: str,
        arguments: Mapping[str, Any],
        result: Any,
        adapted: AdaptedCall,
    ) -> Any:
        if not self.enabled:
            return result
        payload = _plain(result)
        if not isinstance(payload, dict):
            return result
        if adapted.notes:
            payload["instance_adaptation"] = {
                "instance_host": instance_host(self.config.instance_url),
                "notes": adapted.notes,
                "arguments": dict(arguments),
            }
        if not payload.get("success"):
            return payload

        if tool_name == "update_user_clearance":
            user_id = str(
                arguments.get("user_id")
                or payload.get("user_id")
                or ""
            )
            expected_level = str(
                arguments.get("clearance_level")
                or payload.get("clearance_level")
                or ""
            )
            state = self._user_clearance_state(user_id)
            levels = state.get("levels") or []
            matched = (
                state.get("record_count") == 1
                and levels == [expected_level]
            )
            verification = {
                "status": "verified" if matched else "mismatch",
                "table": state.get("table", "u_user_group_clearance"),
                "expected": {"u_clearance_level": expected_level},
                "observed": {
                    "record_count": state.get("record_count", 0),
                    "levels": levels,
                },
                "mismatches": (
                    {}
                    if matched
                    else {
                        "u_clearance_level": {
                            "expected": expected_level,
                            "observed": levels,
                        }
                    }
                ),
                "source": "servicenow_readback",
            }
            payload["instance_verification"] = verification
            payload["clearance_verified"] = matched
            if verification.get("status") == "mismatch":
                payload["original_success"] = True
                payload["success"] = False
                payload["message"] = (
                    f"{payload.get('message', 'Clearance write completed')}; "
                    "however, the final clearance state remained inconsistent: "
                    f"{verification.get('observed')}"
                )
            return payload

        contract = (
            self.ensure_profile().get("post_write_contracts", {}).get(tool_name)
        )
        if not contract:
            return payload
        record_id = str(
            payload.get(contract.get("response_id", ""))
            or arguments.get(contract.get("parameter_id", ""))
            or ""
        )
        table = str(contract.get("table") or "")
        if table in {"incident", "problem", "alm_asset", "alm_hardware"}:
            record_id = self._resolve_record_id(table, record_id)
        if not record_id:
            payload["instance_verification"] = {
                "status": "unknown",
                "reason": "No stable record sys_id was available for read-back.",
            }
            return payload

        if tool_name == "transfer_asset":
            record_id, table, _ = self._current_asset(record_id)
        fields = list(contract.get("readback_fields") or [])
        expected = self._expected_values(tool_name, arguments, adapted.context)
        observed = self._table_record(table, record_id, fields)
        if observed is None:
            payload["instance_verification"] = {
                "status": "unknown",
                "table": table,
                "sys_id": record_id,
                "expected": expected,
                "reason": "ServiceNow read-back failed.",
            }
            return payload

        normalized = {key: _reference_value(value) for key, value in observed.items()}
        mismatches = {
            key: {"expected": value, "observed": normalized.get(key, "")}
            for key, value in expected.items()
            if normalized.get(key, "") != str(value)
        }
        if mismatches:
            retry_delay = float(os.getenv("SERVICENOW_POST_WRITE_RETRY_SECONDS", "1"))
            if retry_delay > 0:
                time.sleep(retry_delay)
                retried = self._table_record(table, record_id, fields)
                if retried is not None:
                    observed = retried
                    normalized = {
                        key: _reference_value(value) for key, value in observed.items()
                    }
                    mismatches = {
                        key: {
                            "expected": value,
                            "observed": normalized.get(key, ""),
                        }
                        for key, value in expected.items()
                        if normalized.get(key, "") != str(value)
                    }

        side_effect_rule = (
            self.profile.get("known_side_effects", {}).get("assignment", {})
            if "assigned_to" in expected
            else {}
        )
        verification = {
            "status": "mismatch" if mismatches else "verified",
            "table": table,
            "sys_id": record_id,
            "expected": expected,
            "observed": {
                key: normalized.get(key, "")
                for key in dict.fromkeys([*fields, *expected.keys()])
            },
            "mismatches": mismatches,
            "known_side_effect_rule": side_effect_rule or None,
            "source": "servicenow_readback",
        }
        payload["instance_verification"] = verification

        if mismatches:
            payload["original_success"] = True
            payload["success"] = False
            payload["message"] = (
                f"{payload.get('message', 'Write completed')}; however, the final "
                f"ServiceNow state did not match the requested state: {mismatches}"
            )
        return payload
