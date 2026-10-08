"""World ledger: static hidden rules W_S and the task's dynamic world state W_D."""

from __future__ import annotations

import re
from typing import Any, Iterable, Mapping

PATH_SYNTAX = re.compile(r"[A-Za-z0-9_<>\-*]+(?:\.[A-Za-z0-9_<>\-*]+)+")


def _normalize(value: Any) -> Any:
    if isinstance(value, str) and value.strip().lower() in {"true", "false"}:
        return value.strip().lower() == "true"
    if isinstance(value, list):
        return [_normalize(item) for item in value]
    if isinstance(value, Mapping):
        return {str(key): _normalize(item) for key, item in value.items()}
    return value


class DynamicState:
    """Flat ``collection.id.field`` store that the State Tracking Agent maintains."""

    def __init__(self, collections: Iterable[str] | None = None) -> None:
        self.collections = frozenset(collections) if collections else None
        self.values: dict[str, Any] = {}

    def path_error(self, path: str) -> str | None:
        path = str(path or "").strip().strip(".")
        if not path:
            return "path_is_empty"
        if path.startswith(("state.", "actual.", "predicted.", "_")) or ".." in path:
            return "invalid_path_syntax"
        if not PATH_SYNTAX.fullmatch(path):
            return "invalid_path_syntax"
        collection = path.split(".", 1)[0]
        if self.collections is not None and collection not in self.collections:
            return f"noncanonical_collection:{collection}"
        return None

    def change_errors(self, updates: Iterable[Mapping], removals: Iterable[Mapping]) -> list[dict[str, str]]:
        errors = []
        for kind, changes in (("update", updates), ("removal", removals)):
            for change in changes:
                path = str(change.get("path") or "").strip().strip(".")
                error = self.path_error(path)
                if error:
                    errors.append({"change_type": kind, "path": path, "error": error})
        return errors

    def apply(self, updates: Iterable[Mapping], removals: Iterable[Mapping]) -> dict[str, list]:
        delta: dict[str, list] = {"updates": [], "removals": []}
        for change in updates:
            path = str(change.get("path") or "").strip().strip(".")
            if self.path_error(path):
                continue
            old = self.values.get(path)
            self.values[path] = _normalize(change.get("value"))
            delta["updates"].append({"path": path, "old_value": old, "new_value": self.values[path]})
        for change in removals:
            path = str(change.get("path") or "").strip().strip(".")
            if path in self.values:
                delta["removals"].append({"path": path, "old_value": self.values.pop(path)})
        return delta

    def view(self) -> dict[str, Any]:
        nested: dict[str, Any] = {}
        for key in sorted(self.values):
            parts = key.split(".")
            cursor = nested
            for part in parts[:-1]:
                if not isinstance(cursor.get(part), dict):
                    if part in cursor:
                        cursor[f"{part}_value"] = cursor[part]
                    cursor[part] = {}
                cursor = cursor[part]
            cursor[parts[-1]] = self.values[key]
        return nested


class WorldLedger:
    def __init__(self, rules: Iterable[Mapping[str, str]], collections: Iterable[str] | None = None) -> None:
        self.rules = [dict(rule) for rule in rules]
        self.state = DynamicState(collections)
