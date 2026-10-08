"""ScienceWorld under E-Ledger: text ReAct task agent with static world rules."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Mapping

from eledger import AbductionSession, Environment, Harness, WorldLedger

ROOT = Path(__file__).resolve().parent
TASK_NAMES = [
    "boil", "change-the-state-of-matter-of", "chemistry-mix", "chemistry-mix-paint-secondary-color",
    "chemistry-mix-paint-tertiary-color", "find-animal", "find-living-thing", "find-non-living-thing",
    "find-plant", "freeze", "grow-fruit", "grow-plant", "identify-life-stages-1", "identify-life-stages-2",
    "inclined-plane-determine-angle", "inclined-plane-friction-named-surfaces",
    "inclined-plane-friction-unnamed-surfaces", "lifespan-longest-lived",
    "lifespan-longest-lived-then-shortest-lived", "lifespan-shortest-lived",
    "measure-melting-point-known-substance", "measure-melting-point-unknown-substance", "melt",
    "mendelian-genetics-known-plant", "mendelian-genetics-unknown-plant", "power-component",
    "power-component-renewable-vs-nonrenewable-energy", "test-conductivity",
    "test-conductivity-of-unknown-substances", "use-thermometer",
]
# Variations per task and split used in the experiments.
SPLIT_LIMIT = {"train": 2, "dev": 1, "test": 2}
FEWSHOTS = json.loads((ROOT / "fewshots.json").read_text(encoding="utf-8"))
_PUT_IN_ON = re.compile(r"^put (.+) in/on (.+)$", re.IGNORECASE)
_GO_BARE = re.compile(r"^go (?!to )(.+)$", re.IGNORECASE)


def canonicalize(action: str) -> str:
    """Map leftover ALFWorld / shorthand wording onto ScienceWorld commands."""

    text = str(action or "").strip()
    if match := _PUT_IN_ON.match(text):
        return f"move {match.group(1).strip()} to {match.group(2).strip()}"
    if match := _GO_BARE.match(text):
        return f"go to {match.group(1).strip()}"
    return "look around" if text.lower() == "look" else text


def _history(initial: str, steps: list[Mapping[str, Any]]) -> str:
    blocks = [f"Step 1\nObservation: {initial}"]
    for index, step in enumerate(steps, start=2):
        observation = (step.get("observation") or {}).get("text", "")
        blocks.append(f"Step {index}\nAction: {step.get('action')}\nObservation: {observation}")
    return "\n\n".join(blocks)


def _load_env(max_steps: int):
    from scienceworld import ScienceWorldEnv

    return ScienceWorldEnv(envStepLimit=max_steps)


class ScienceWorld(Environment):
    name = "scienceworld"
    root = ROOT
    temperature = 0.0

    def __init__(self, *, max_steps: int = 50, simplifications: str = "") -> None:
        self.max_steps = max_steps
        self.simplifications = simplifications
        self.sim = _load_env(max_steps)
        self.case: Mapping[str, Any] = {}
        self.initial = ""
        self.score = 0

    def cases(self, split: str) -> list[dict[str, Any]]:
        getter = {"train": "get_variations_train", "dev": "get_variations_dev", "test": "get_variations_test"}[split]
        cases = []
        for task in TASK_NAMES:
            self.sim.load(task, 0, self.simplifications)
            for variation in list(getattr(self.sim, getter)())[: SPLIT_LIMIT[split]]:
                cases.append({"case_id": f"{task}_{variation}", "task_key": task, "task_name": task, "variation": int(variation)})
        return cases

    def reset(self, case: Mapping[str, Any]) -> dict[str, Any]:
        self.case = case
        self.sim.load(case["task_name"], case["variation"], self.simplifications)
        observation, infos = self.sim.reset()
        text = infos.get("taskDesc") or self.sim.get_task_description() or observation
        self.task = ("Your task is" + text.split("Your task is", 1)[1]).strip() if "Your task is" in text else text.strip()
        self.initial = observation
        self.score = int(infos.get("score") or 0)
        return {"task": self.task, "initial_observation": observation, "initial_goal_progress": self.sim.get_goal_progress()}

    def task_fields(self, ledger: WorldLedger, steps: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "TASK": self.task,
            "HISTORY": _history(self.initial, steps),
            "EXAMPLE": FEWSHOTS.get(self.case["task_name"]) or FEWSHOTS["find-non-living-thing"],
            "STATIC_WORLD_MODEL": self.render_rules(ledger.rules),
        }

    def parse_step(self, output: dict[str, Any], raw: str) -> dict[str, Any]:
        action = str(output.get("action") or "").strip()
        if not action:
            for line in reversed((raw or "").splitlines()):
                line = line.strip().lstrip(">").strip()
                if not line or line.lower() in {"ok", "ok."} or line.lower().startswith("think"):
                    continue
                action = line.split(":", 1)[1].strip() if line.lower().startswith("action:") else line
                break
        delta = output.get("state_delta") or output.get("predicted_state_changes") or ""
        if isinstance(delta, list):
            delta = "; ".join(str(item).strip() for item in delta if str(item).strip())
        return {
            "thought": str(output.get("thought") or "").strip(),
            "action": canonicalize(action) or "look around",
            "prediction": str(delta).strip(),
        }

    def step(self, action: str) -> dict[str, Any]:
        observation, reward, done, infos = self.sim.step(action)
        self.score = int(infos.get("score") or 0)
        return {
            "observation": {
                "text": observation,
                "reward": reward,
                "score": self.score,
                "done": bool(done),
                "goal_progress": self.sim.get_goal_progress(),
            },
            "done": bool(done) or self.score >= 100,
        }

    def evaluate(self, steps: list[dict[str, Any]]) -> dict[str, Any]:
        return {"success": self.score >= 100, "score": self.score, "metrics": {"score": self.score}}

    def close(self) -> None:
        self.sim.close()

    # --- WorldAbduct -------------------------------------------------------
    def wants_goal_judgment(self, record: Mapping[str, Any]) -> bool:
        return True

    def render_rules(self, rules: list[Mapping[str, str]]) -> str:
        lines = []
        for rule in rules:
            line = f"- {rule['rule']}"
            if rule.get("applicability"):
                line += f" (applies when: {rule['applicability']})"
            lines.append(line)
        return "\n".join(lines) or "(empty)"

    def summary_scope(self, task_key: str | None) -> str:
        if task_key is None:
            return (
                "Shared Task Agent prompt only. Inputs are already per-task summaries. Keep format, JSON, "
                "naming, anti-loop, and focus-as-submit discipline that is true for every ScienceWorld task. "
                "Drop every task-family procedure (inclined planes, circuits, melt/boil/heat, plants, genetics, "
                "chemistry, paint, conductivity boxes). Do not write 'focus as soon as you can decide', 'pick any "
                "menu number when options look identical', or 'open every closed container'. Do not invent world rules."
            )
        return (
            f"ScienceWorld task type: {task_key}. Merge this task's additive prompt proposals. Keep only "
            "instructions that help THIS task type. Drop procedures that would apply to other ScienceWorld task "
            "families. Do not invent world rules. Do not write 'focus as soon as you can decide', 'pick any menu "
            "number', or 'open every container' unless this task itself requires that."
        )

    def evolution_fields(self, record: Mapping[str, Any], harness: Harness) -> dict[str, Any]:
        task_key = record["case"]["task_key"]
        prompt = harness.render(
            "task_agent",
            {
                "TASK": record["task"],
                "HISTORY": "(history omitted; see the episode evidence)",
                "EXAMPLE": FEWSHOTS.get(task_key) or FEWSHOTS["find-non-living-thing"],
                "STATIC_WORLD_MODEL": self.render_rules(harness.rules()),
            },
            agent="task_agent",
            task_key=task_key,
        )
        return {
            "TASK": record["task"],
            "STATIC_WORLD_MODEL": self.render_rules(harness.rules()),
            "TASK_AGENT_PROMPT": prompt,
            "INITIAL_OBSERVATION": record["info"].get("initial_observation", ""),
            "INITIAL_GOAL_PROGRESS": record["info"].get("initial_goal_progress", ""),
            "SOURCE_ACTIONS": [step.get("action") for step in record["steps"] if step.get("action")],
        }

    @staticmethod
    def _compact(step: Mapping[str, Any]) -> dict[str, Any]:
        observation = step.get("observation") or {}
        return {
            "step": step["step"],
            "thought": step.get("thought", ""),
            "action": step.get("action", ""),
            "state_delta": step.get("prediction", ""),
            "observation": observation.get("text", ""),
            "reward": observation.get("reward"),
            "score": observation.get("score"),
            "done": observation.get("done"),
            "goal_progress": observation.get("goal_progress", ""),
        }

    def episode_evidence(self, view: str, record: Mapping[str, Any], step: Mapping[str, Any] | None) -> Any:
        if view == "state_consistency":
            earlier = [self._compact(item) for item in record["steps"] if item["step"] < step["step"]][-5:]
            current = self._compact(step)
            return {
                "recent_history": [{k: item[k] for k in ("step", "action", "observation")} for item in earlier],
                "this_step": {k: current[k] for k in ("step", "thought", "action", "state_delta", "observation")},
            }
        return {"episode_history": [self._compact(item) for item in record["steps"] if "observation" in item]}

    def abduction_session(self, record: Mapping[str, Any]) -> AbductionSession:
        return _Session(record["case"], self.simplifications, self.max_steps)


class _Session(AbductionSession):
    def __init__(self, case: Mapping[str, Any], simplifications: str, max_steps: int) -> None:
        self.case = case
        self.simplifications = simplifications
        self.sim = _load_env(max(50, max_steps + 5))
        self.last = self._reload()

    def _reload(self) -> dict[str, Any]:
        self.sim.load(self.case["task_name"], self.case["variation"], self.simplifications)
        observation, infos = self.sim.reset()
        return {"observation": observation, "score": int(infos.get("score") or 0), "goal_progress": self.sim.get_goal_progress()}

    def fields(self) -> dict[str, Any]:
        return {"CURRENT_OBSERVATION": self.last}

    def act(self, action: Any) -> Any:
        if isinstance(action, dict):
            action = action.get("action") or ""
        observation, reward, done, infos = self.sim.step(canonicalize(str(action)))
        feedback = {
            "observation": observation,
            "reward": reward,
            "score": int(infos.get("score") or 0),
            "done": bool(done),
            "goal_progress": self.sim.get_goal_progress(),
        }
        self.last = feedback
        if done:
            self.last = self._reload()
            feedback["reset"] = "episode ended; a fresh instance was loaded for the next comparison"
        return feedback

    def close(self) -> Any:
        self.sim.close()
        return None
