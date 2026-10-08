"""Consolidate proposals into prompt layers and verified rules into W_S."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from eledger import LLM, Environment, to_text


PLACEHOLDER_RULES = {"...", "…", ".", "n/a", "none", "null", "hypothesis", "(empty)", "empty"}


def _prompt(env: Environment, name: str) -> str:
    path = env.evolution_prompt_dir / f"{name}.md"
    if not path.is_file():
        path = env.evolution_prompt_dir / "prompt_summary.md"
    return path.read_text(encoding="utf-8").strip()


def summarize_prompt(
    env: Environment,
    llm: LLM,
    target: str,
    improvements: Sequence[str],
    *,
    scope: str,
    system: str = "prompt_summary",
) -> dict[str, Any]:
    items = [item.strip() for item in improvements if item and item.strip()]
    user = (
        f"Target prompt:\n{target}\n\nScope:\n{scope}\n\nProposed improvements:\n\n"
        + "\n\n".join(items)
        + f"\n\nRequired output:\nReturn the complete consolidated instruction set for {target} as plain "
        "text. The output may contain multiple instructions. Remove duplicate or semantically overlapping "
        "instructions while preserving all distinct compatible improvements. Drop every improvement that "
        "contradicts another one and keep neither side; return an empty response if nothing remains. Do not "
        "output analysis, explanation, headings, JSON, or the target name."
    )
    call = llm.text(_prompt(env, system), user)
    return {"target": target, "scope": scope, "input": items, "output": call["output"], "raw": call["raw"]}


def normalize_rule(item: Mapping[str, Any]) -> dict[str, str] | None:
    rule = str(item.get("rule") or "").strip()
    if rule.lower() in PLACEHOLDER_RULES or not rule:
        return None
    return {
        "rule": rule,
        "applicability": str(item.get("applicability") or "").strip(),
        "action_guide": str(item.get("action_guide") or "").strip(),
    }


def summarize_rules(env: Environment, llm: LLM, rules: Sequence[Mapping[str, Any]], *, scope: str) -> dict[str, Any]:
    """Remove near-duplicates and drop contradicting rules; unusable output keeps the input."""

    originals = [item for item in (normalize_rule(rule) for rule in rules) if item]
    unique = list({item["rule"]: item for item in originals}.values())
    if len(unique) <= 1:
        return {"scope": scope, "status": "skipped_no_model", "input": unique, "output": unique}
    user = f"""Scope:
{scope}

## Hidden Rules
{to_text(unique)}

## Required Output
Output exactly one JSON object:
{{"rules": [{{"rule": "verified world rule", "applicability": "where the rule applies", "action_guide": "validated action guidance"}}]}}

Drop every rule that contradicts another one and keep neither side; `rules` may be empty.
Output only the JSON object."""
    call = llm.json(_prompt(env, "hidden_rule_summary"), user)
    returned = (call["output"] or {}).get("rules")
    cleaned = [item for item in (normalize_rule(rule) for rule in returned or [] if isinstance(rule, dict)) if item]
    # A missing or non-list `rules` is a failed call; an empty list means every rule conflicted.
    if not isinstance(returned, list) or len(cleaned) > len(unique):
        return {"scope": scope, "status": "fallback_unusable_output", "input": unique, "output": unique, "raw": call["raw"]}
    return {"scope": scope, "status": "summarized", "input": unique, "output": cleaned, "raw": call["raw"]}
