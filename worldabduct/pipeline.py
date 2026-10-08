"""WorldAbduct rounds.

``evolve`` runs one round on execution records; its output under ``out_dir``::

    proposals/<episode_id>.json          one per extracted episode
    abduction/<job_id>/result.json       one per hidden-rule hypothesis
    summaries/tasks/<task>/<target>.json task-level prompt summaries
    summaries/tasks/<task>/rules.json    task-level verified rules
    tasks/<task>/                        task-level harness layer (for Valid)
    summaries/global/*.json
    harness/                             global harness layer (for Test)

``merge`` builds a global layer from task layers chosen across rounds.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable, Mapping

from eledger import LLM, Environment, Harness, read_json, write_json, write_layer
from eledger.llm import LLMError

from .abduction import abduct
from .episodes import VIEWS, extract
from .proposal import HIDDEN_RULE, NO_PROPOSAL, propose
from .summary import normalize_rule, summarize_prompt, summarize_rules


def _digest(*parts: Any) -> str:
    return hashlib.sha1(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


def _cached(path: Path, key: str, compute) -> Any:
    """Reuse ``path`` only if it was computed from the same inputs."""

    if path.is_file() and (cached := read_json(path)).get("cache_key") == key:
        return cached
    value = {**compute(), "cache_key": key}
    write_json(path, value)
    return value


def _parent(harness: Harness) -> str | None:
    return str(harness.layer_dir) if harness.layer_dir else None


def evolve(
    env: Environment,
    llm: LLM,
    harness: Harness,
    records: Iterable[Mapping[str, Any]],
    out_dir: str | Path,
    *,
    views: tuple[str, ...] = VIEWS,
    max_actions: int = 50,
    keep_task_prompts: bool = False,
) -> Path:
    out = Path(out_dir)
    records = list(records)
    by_case = {record["case"]["case_id"]: record for record in records}

    record_keys = {case_id: _digest(record["steps"], record["evaluation"]) for case_id, record in by_case.items()}
    proposals = []
    for record in records:
        for episode in extract(env, record, views):
            print(f"propose {episode['episode_id']}", flush=True)
            try:
                proposals.append(
                    _cached(
                        out / "proposals" / f"{episode['episode_id']}.json",
                        _digest(record_keys[episode["case_id"]], _parent(harness), episode),
                        lambda: propose(env, llm, harness, record, episode),
                    )
                )
            except LLMError as exc:
                print(f"skip {episode['episode_id']}: {exc}", flush=True)

    verified: dict[str, list[dict[str, str]]] = defaultdict(list)
    seen: set[tuple[str, str]] = set()
    for proposal in proposals:
        result = proposal["result"]
        key = (proposal["case_id"], result["content"])
        if result["target"] != HIDDEN_RULE or key in seen:
            continue
        seen.add(key)
        job_id = f"{proposal['case_id']}-{hashlib.sha1(result['content'].encode()).hexdigest()[:10]}"
        print(f"abduct {job_id}", flush=True)
        record = by_case[proposal["case_id"]]
        try:
            outcome = _cached(
                out / "abduction" / job_id / "result.json",
                _digest(record_keys[proposal["case_id"]], _parent(harness), proposal["result"], max_actions),
                lambda: {
                    "source": {"episode_id": proposal["episode_id"], "view": proposal["view"], **result},
                    **abduct(env, llm, harness, record, proposal, max_actions=max_actions),
                },
            )
        except LLMError as exc:
            print(f"skip {job_id}: {exc}", flush=True)
            continue
        if outcome["status"] == "verified":
            verified[proposal["task_key"]].append(
                {"rule": outcome["rule"], "applicability": outcome["applicability"], "action_guide": outcome["action_guide"]}
            )

    improvements: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for proposal in proposals:
        result = proposal["result"]
        if result["target"] not in (NO_PROPOSAL, HIDDEN_RULE):
            improvements[proposal["task_key"]][result["target"]].append(result["content"])

    task_prompts: dict[str, dict[str, str]] = {}
    task_rules: dict[str, list[dict[str, str]]] = {}
    for task_key in sorted({record["case"]["task_key"] for record in records}):
        prompts = {}
        for target in env.prompt_targets:
            # Kept task prompts are rendered after the global layer, so they summarize only their own part.
            current = harness.evolution(target, task_key, include_global=not keep_task_prompts)
            items = improvements[task_key].get(target)
            if not items:
                prompts[target] = current
                continue
            inputs = ([current] if current else []) + items
            summary = _cached(
                out / "summaries" / "tasks" / task_key / f"{target}.json",
                _digest(inputs, env.summary_scope(task_key)),
                lambda: summarize_prompt(env, llm, target, inputs, scope=env.summary_scope(task_key)),
            )
            prompts[target] = summary["output"]
        rule_inputs = harness.rules() + verified[task_key]
        rules = _cached(
            out / "summaries" / "tasks" / task_key / "rules.json",
            _digest(rule_inputs, env.summary_scope(task_key)),
            lambda: summarize_rules(env, llm, rule_inputs, scope=env.summary_scope(task_key)),
        )
        task_prompts[task_key] = prompts
        task_rules[task_key] = rules["output"]
        write_layer(
            out / "tasks" / task_key,
            prompts=prompts,
            rules=rules["output"],
            manifest={"scope": "task", "task_key": task_key, "parent": _parent(harness), "model": llm.model},
        )
    return _global(env, llm, harness, task_prompts, task_rules, out, keep_task_prompts=keep_task_prompts)


def merge(
    env: Environment,
    llm: LLM,
    harness: Harness,
    task_layers: Mapping[str, str | Path],
    out_dir: str | Path,
    *,
    keep_task_prompts: bool = False,
) -> Path:
    """Global layer from one task layer per task (e.g. each task's accepted round)."""

    task_prompts, task_rules = {}, {}
    for task_key, layer_dir in task_layers.items():
        layer = Harness(env.prompt_dir, layer_dir)
        task_prompts[task_key] = {target: layer.evolution(target) for target in env.prompt_targets}
        task_rules[task_key] = layer.rules()
    return _global(env, llm, harness, task_prompts, task_rules, Path(out_dir), keep_task_prompts=keep_task_prompts)


def _global(
    env: Environment,
    llm: LLM,
    harness: Harness,
    task_prompts: Mapping[str, Mapping[str, str]],
    task_rules: Mapping[str, list[Mapping[str, str]]],
    out: Path,
    *,
    keep_task_prompts: bool,
) -> Path:
    prompts = {}
    for target in env.prompt_targets:
        current = harness.evolution(target)
        texts = [f"[{task}]\n{items[target]}" for task, items in sorted(task_prompts.items()) if items.get(target)]
        if not texts:
            prompts[target] = current
            continue
        inputs = ([current] if current else []) + texts
        summary = _cached(
            out / "summaries" / "global" / f"{target}.json",
            _digest(inputs, env.summary_scope(None)),
            lambda: summarize_prompt(env, llm, target, inputs, scope=env.summary_scope(None), system="global_summary"),
        )
        prompts[target] = summary["output"]
    all_rules = harness.rules() + [rule for rules in task_rules.values() for rule in rules]
    rules = _cached(
        out / "summaries" / "global" / "rules.json",
        _digest(all_rules, env.summary_scope(None)),
        lambda: summarize_rules(env, llm, all_rules, scope=env.summary_scope(None)),
    )
    return write_layer(
        out / "harness",
        prompts=prompts,
        task_prompts=task_prompts if keep_task_prompts else None,
        rules=[rule for rule in (normalize_rule(item) for item in rules["output"]) if rule],
        manifest={"scope": "global", "parent": _parent(harness), "tasks": sorted(task_prompts), "model": llm.model},
    )
