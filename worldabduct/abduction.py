"""Hidden-rule abduction: test one hypothesis with actions in a fresh environment copy."""

from __future__ import annotations

from typing import Any, Mapping

from eledger import LLM, Environment, Harness, render

from .episodes import step_of

ABDUCTION_CONTRACT = """## Required Output
Choose exactly one decision and return only its JSON object.

Run one validation action:
{"decision": "act", "thinking": "...", "hypothesis": {"rule": "current testable rule", "applicability": "where and when it applies", "predicted_observations": ["..."], "action_plan": ["..."]}, "action": <one action in the format described above>}

Replace the working hypothesis (no action this turn; history is kept):
{"decision": "revise", "thinking": "...", "hypothesis": {"rule": "...", "applicability": "...", "predicted_observations": ["..."], "action_plan": ["..."]}}

Stop because this run independently supports a rule:
{"decision": "verified", "thinking": "...", "rule": "non-empty verified rule", "applicability": "where and when it applies", "conclusion": "how the validation evidence supports it"}

Stop because the rule cannot be verified:
{"decision": "unresolved", "thinking": "...", "conclusion": "why the evidence cannot verify the rule"}"""


def abduct(
    env: Environment,
    llm: LLM,
    harness: Harness,
    record: Mapping[str, Any],
    proposal: Mapping[str, Any],
    *,
    max_actions: int,
    max_revisions: int = 3,
) -> dict[str, Any]:
    prompts = env.evolution_prompt_dir
    system = (prompts / "abduction.md").read_text(encoding="utf-8").strip()
    template = (prompts / "abduction_task.md").read_text(encoding="utf-8")
    hypothesis = proposal["result"]
    evidence = env.episode_evidence(proposal["view"], record, step_of(record, proposal["step"]))
    current: dict[str, Any] = {"rule": hypothesis["content"]}
    history: list[dict[str, Any]] = []
    calls: list[dict[str, Any]] = []
    revisions = parse_failures = 0
    status, rule, applicability, conclusion = "max_actions", "", "", "Maximum validation actions reached."
    session = env.abduction_session(record)
    try:
        while len(history) < max_actions:
            fields = {
                **env.evolution_fields(record, harness),
                **session.fields(),
                "SOURCE_PROPOSAL": dict(hypothesis),
                "SOURCE_EVIDENCE": evidence,
                "HYPOTHESIS": current,
                "HISTORY": history,
                "BUDGET": {"actions_left": max_actions - len(history), "revisions_left": max_revisions - revisions},
            }
            call = llm.json(system, render(template, fields).strip() + "\n\n" + ABDUCTION_CONTRACT)
            calls.append({"raw": call["raw"], "reasoning": call["reasoning"], "output": call["output"]})
            output = call["output"] or {}
            decision = str(output.get("decision") or "")
            if decision == "verified" and str(output.get("rule") or "").strip():
                status = "verified"
                rule = str(output["rule"]).strip()
                applicability = str(output.get("applicability") or "").strip()
                conclusion = str(output.get("conclusion") or "").strip()
                break
            if decision in {"unresolved", "rejected"}:
                status, conclusion = "unresolved", str(output.get("conclusion") or "").strip()
                break
            if decision == "revise":
                if revisions >= max_revisions:
                    status, conclusion = "max_revisions", "Maximum hypothesis revisions reached."
                    break
                current = dict(output.get("hypothesis") or current)
                revisions += 1
                continue
            if decision != "act" or output.get("action") in (None, "", {}):
                parse_failures += 1
                if parse_failures >= 2:
                    status, conclusion = "unresolved", "model returned no usable decision twice"
                    break
                continue
            if isinstance(output.get("hypothesis"), dict):
                current = {**current, **output["hypothesis"]}
            try:
                feedback = session.act(output["action"])
            except Exception as exc:  # noqa: BLE001 - a failed experiment is evidence too
                feedback = {"execution_error": f"{type(exc).__name__}: {exc}"}
            history.append({"action": output["action"], "feedback": feedback})
    finally:
        cleanup = session.close()
    result = {
        "status": status,
        "rule": rule,
        "applicability": applicability,
        "conclusion": conclusion,
        "hypothesis": current,
        "revisions": revisions,
        "history": history,
        "cleanup": cleanup,
        "calls": calls,
        "action_guide": "",
    }
    if status == "verified" and (prompts / "action_guidance.md").is_file():
        result["action_guide"] = guide(env, llm, harness, record, result)
    return result


def guide(env: Environment, llm: LLM, harness: Harness, record: Mapping[str, Any], result: Mapping[str, Any]) -> str:
    prompts = env.evolution_prompt_dir
    fields = {
        **env.evolution_fields(record, harness),
        "RULE": result["rule"],
        "APPLICABILITY": result["applicability"],
        "VALIDATION_HISTORY": result["history"],
        "TRAJECTORY": env.episode_evidence("world_gap", record, None),
    }
    call = llm.json(
        (prompts / "action_guidance.md").read_text(encoding="utf-8").strip(),
        render((prompts / "action_guidance_task.md").read_text(encoding="utf-8"), fields).strip(),
    )
    return str((call["output"] or {}).get("action_guide") or "").strip()
