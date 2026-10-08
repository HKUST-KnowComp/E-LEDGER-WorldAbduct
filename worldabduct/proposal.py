"""Evolution Proposal Agent: one episode -> one harness update or hidden-rule hypothesis."""

from __future__ import annotations

from typing import Any, Mapping

from eledger import LLM, Environment, Harness, render

from .episodes import step_of

NO_PROPOSAL = "no_proposal"
HIDDEN_RULE = "hidden_rule"


def required_result(targets: tuple[str, ...]) -> str:
    prompt_targets = "\n".join(
        f"- `{target}`: `content` is one minimal, general additive instruction for the {target} prompt."
        for target in targets
    )
    return f"""## Required Result
Analyze this one episode and return exactly one minimal result as one JSON object:
{{"thinking": "why this result follows from the evidence", "target": "<target>", "content": "<text>"}}

`target` is exactly one of:
{prompt_targets}
- `{HIDDEN_RULE}`: `content` is one uncertain, environment-specific hidden rule or side effect.
  It is validated by active experiments before it can enter the Static World Model.
- `{NO_PROPOSAL}`: the evidence does not support a safe, general change; `content` is "".

Keep any additional keys the instructions above ask for. Return only the JSON object."""


def normalize(output: Mapping[str, Any] | None, targets: tuple[str, ...]) -> dict[str, Any]:
    output = dict(output or {})
    target = str(output.get("target") or "").strip()
    content = str(output.get("content") or "").strip()
    if target not in (*targets, HIDDEN_RULE) or not content:
        target, content = NO_PROPOSAL, ""
    return {**output, "target": target, "content": content}


def propose(
    env: Environment,
    llm: LLM,
    harness: Harness,
    record: Mapping[str, Any],
    episode: Mapping[str, Any],
) -> dict[str, Any]:
    view = episode["view"]
    prompts = env.evolution_prompt_dir
    system = (prompts / f"{view}.md").read_text(encoding="utf-8").strip()
    fields = {
        **env.evolution_fields(record, harness),
        "EVIDENCE": env.episode_evidence(view, record, step_of(record, episode["step"])),
        "REQUIRED_RESULT": required_result(env.prompt_targets),
    }
    user = render((prompts / "proposal_task.md").read_text(encoding="utf-8"), fields).strip()
    call = llm.json(system, user)
    return {**episode, "result": normalize(call["output"], env.prompt_targets), "raw": call["raw"], "reasoning": call["reasoning"]}
