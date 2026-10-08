"""Split one execution record into the four WorldAbduct views.

- ``state_consistency``: one executed step; predicted change vs feedback vs W_D update.
- ``policy_gate``: one action that did not pass code approval.
- ``goal_judgment``: the whole case with evaluator feedback.
- ``world_gap``: the whole case, looking for unobserved policy-relevant transitions.
"""

from __future__ import annotations

from typing import Any, Mapping

from eledger import Environment

VIEWS = ("state_consistency", "policy_gate", "goal_judgment", "world_gap")


def extract(env: Environment, record: Mapping[str, Any], views: tuple[str, ...] = VIEWS) -> list[dict[str, Any]]:
    case_id = record["case"]["case_id"]
    episodes = []
    for step in record["steps"]:
        gate = step.get("gate") or {}
        if gate and gate.get("decision") != "execute":
            view = "policy_gate"
        elif env.is_state_episode(record, step):
            view = "state_consistency"
        else:
            continue
        if view in views:
            episodes.append({"view": view, "step": step["step"]})
    if "goal_judgment" in views and env.wants_goal_judgment(record):
        episodes.append({"view": "goal_judgment", "step": None})
    if "world_gap" in views:
        episodes.append({"view": "world_gap", "step": None})
    return [
        {
            **item,
            "case_id": case_id,
            "task_key": record["case"]["task_key"],
            "episode_id": f"{case_id}-{item['view']}" + (f"-{item['step']:03d}" if item["step"] else ""),
        }
        for item in episodes
    ]


def step_of(record: Mapping[str, Any], index: int | None) -> Mapping[str, Any] | None:
    if index is None:
        return None
    return next(step for step in record["steps"] if step["step"] == index)
