"""One harness version H: base prompt templates plus an evolved layer.

The base templates live in ``environment/<benchmark>/prompts/harness``. An
evolved layer is the only thing WorldAbduct writes::

    <layer>/evolution/<agent>.md                 additive instruction for every task
    <layer>/evolution/tasks/<task_key>/<agent>.md additive instruction for one task
    <layer>/world_model.json                      {"rules": [{rule, applicability, action_guide}]}

Templates use ``{{FIELD}}`` placeholders. ``{{EVOLUTION_PROMPT}}`` is filled
with the evolved instructions of the agent that owns the template.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any, Mapping

PLACEHOLDER = re.compile(r"\{\{([A-Z0-9_]+)\}\}")


def to_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


def render(template: str, fields: Mapping[str, Any]) -> str:
    """Fill every placeholder in one pass; inserted values are never re-scanned."""

    def fill(match: re.Match) -> str:
        value = fields[match.group(1)]
        return value if isinstance(value, str) else to_text(value)

    return PLACEHOLDER.sub(fill, template)


class Harness:
    def __init__(self, prompt_dir: str | Path, layer_dir: str | Path | None = None) -> None:
        self.prompt_dir = Path(prompt_dir)
        self.layer_dir = Path(layer_dir) if layer_dir else None

    def has(self, name: str) -> bool:
        return (self.prompt_dir / f"{name}.md").is_file()

    def template(self, name: str) -> str:
        return (self.prompt_dir / f"{name}.md").read_text(encoding="utf-8").strip()

    def evolution(self, agent: str, task_key: str | None = None, *, include_global: bool = True) -> str:
        if self.layer_dir is None:
            return ""
        paths = [self.layer_dir / "evolution" / f"{agent}.md"] if include_global else []
        if task_key:
            paths.append(self.layer_dir / "evolution" / "tasks" / task_key / f"{agent}.md")
        parts = [path.read_text(encoding="utf-8").strip() for path in paths if path.is_file()]
        return "\n\n".join(part for part in parts if part)

    def render(self, name: str, fields: Mapping[str, Any], *, agent: str, task_key: str | None = None) -> str:
        values = {"EVOLUTION_PROMPT": self.evolution(agent, task_key), **fields}
        return render(self.template(name), values).strip()

    def rules(self) -> list[dict[str, str]]:
        path = self.layer_dir / "world_model.json" if self.layer_dir else None
        if path is None or not path.is_file():
            return []
        return list(json.loads(path.read_text(encoding="utf-8")).get("rules") or [])


def write_layer(
    layer_dir: str | Path,
    *,
    prompts: Mapping[str, str] | None = None,
    task_prompts: Mapping[str, Mapping[str, str]] | None = None,
    rules: list[Mapping[str, str]] | None = None,
    manifest: Mapping[str, Any] | None = None,
) -> Path:
    layer = Path(layer_dir)
    if layer.exists():
        shutil.rmtree(layer)
    (layer / "evolution").mkdir(parents=True)
    for agent, text in (prompts or {}).items():
        if text.strip():
            (layer / "evolution" / f"{agent}.md").write_text(text.strip() + "\n", encoding="utf-8")
    for task_key, items in (task_prompts or {}).items():
        for agent, text in items.items():
            if text.strip():
                path = layer / "evolution" / "tasks" / task_key / f"{agent}.md"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text.strip() + "\n", encoding="utf-8")
    (layer / "world_model.json").write_text(to_text({"rules": list(rules or [])}) + "\n", encoding="utf-8")
    if manifest:
        (layer / "manifest.json").write_text(to_text(manifest) + "\n", encoding="utf-8")
    return layer
