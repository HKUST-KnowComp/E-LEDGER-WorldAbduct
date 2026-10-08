"""DiscoveryWorld (Easy) under E-Ledger: JSON-observation ReAct agent with static world rules."""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Mapping

from eledger import LOG_ROOT, AbductionSession, Environment, Harness, WorldLedger

ROOT = Path(__file__).resolve().parent
VENDOR = ROOT / "vendor" / "discoveryworld"
THEMES = [
    "Proteomics",
    "Combinatorial Chemistry",
    "Archaeology Dating",
    "Plant Nutrients",
    "Reactor Lab",
    "Lost in Translation",
    "Space Sick",
    "It's (not) Rocket Science!",
]
DIFFICULTY = "Easy"
SPLIT_SEEDS = {"train": [0, 1], "valid": [2], "test": [3, 4]}
# DiscoveryWorldAPI thread ids must not collide between concurrent runs.
THREAD_BASE = {"train": 11000, "valid": 12000, "test": 13000, "abduction": 21000}
DECORATIVE = {"floor", "wall", "grass", "dirt", "sand", "water", "path", "soil"}
NEARBY_PER_DIRECTION = 12
LOCATION_ARG_ACTIONS = {"MOVE_DIRECTION", "ROTATE_DIRECTION", "TELEPORT_TO_LOCATION"}
FALLBACK_ACTION = {"action": "DISCOVERY_FEED_GET_UPDATES"}
# Gold hypotheses in the scorecard are never shown to any agent.
GOLD_KEYS = {"criticalHypotheses", "critical_hypotheses", "criticalQuestions", "critical_questions"}
DIALOG_BLOCK = """NOTE: You are currently in a dialog. Choose a dialog option integer.
Dialog:
```json
{dialog_box}
```"""
ACTIONS_BLOCK = """Valid actions:
```json
{known_actions}
```

Valid teleport locations:
```json
{teleport}
```

Interactable objects (inventory + directly in front of you):
```json
{interactable}
```"""


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2)


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if hasattr(value, "success") and hasattr(value, "message"):
        return {"success": bool(value.success), "message": str(value.message)}
    return str(value)


def _drop_gold(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _drop_gold(item) for key, item in value.items() if key not in GOLD_KEYS}
    if isinstance(value, list):
        return [_drop_gold(item) for item in value]
    return value


def _clip(text: Any, limit: int) -> str:
    text = str(text or "").replace("\n", " ").strip()
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _compact_object(obj: Mapping[str, Any] | None, extra: tuple[str, ...] = ()) -> dict[str, Any]:
    return {key: obj[key] for key in ("name", "uuid", "description", *extra) if key in (obj or {})}


def compact_observation(observation: Mapping[str, Any] | None) -> dict[str, Any]:
    ui = dict((observation or {}).get("ui") or {})
    ui.pop("taskProgress", None)
    if "nearbyObjects" in ui:
        nearby = ui["nearbyObjects"] or {}
        objects = {}
        for direction, items in (nearby.get("objects") or {}).items():
            kept = [
                _compact_object(item, ("distance",))
                for item in items or []
                if str(item.get("name") or "").strip().lower() not in DECORATIVE
            ]
            objects[str(direction)] = kept[:NEARBY_PER_DIRECTION]
        ui["nearbyObjects"] = {
            "distance": nearby.get("distance"),
            "note": "Decorative tiles (floor/wall/grass/etc.) were dropped. Interact only with inventory or accessibleEnvironmentObjects.",
            "objects": objects,
        }
    for key in ("inventoryObjects", "accessibleEnvironmentObjects"):
        if isinstance(ui.get(key), list):
            ui[key] = [_compact_object(item) for item in ui[key]]
    out: dict[str, Any] = {"ui": ui}
    if (observation or {}).get("errors"):
        out["errors"] = observation["errors"]
    return out


def _message(observation: Mapping[str, Any] | None) -> str:
    return str(((observation or {}).get("ui") or {}).get("lastActionMessage") or "").strip()


def _task_text(observation: Mapping[str, Any] | None) -> str:
    progress = ((observation or {}).get("ui") or {}).get("taskProgress") or []
    return "\n".join(str(item.get("description") or "").strip() for item in progress if item.get("description")).strip()


def _scorecard(api) -> dict[str, Any]:
    card = (_jsonable(api.getTaskScorecard() or []) or [{}])[0]
    return {
        "success": bool(card.get("completedSuccessfully")),
        "completed": bool(card.get("completed")),
        "procedure": float(card.get("scoreNormalized") or 0.0),
        "score": card.get("score"),
        "max_score": card.get("maxScore"),
        "score_card": [
            {
                "name": item.get("name") or "",
                "description": item.get("description") or "",
                "score": item.get("score"),
                "max_score": item.get("maxScore"),
                "completed": bool(item.get("completed")),
                **({"associated_notes": item["associatedNotes"]} if item.get("associatedNotes") else {}),
            }
            for item in card.get("scoreCard") or []
        ],
    }


class _World:
    """Text-only DiscoveryWorldAPI: no PNG rendering, no world-history dumps."""

    def __init__(self, thread_id: int) -> None:
        os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
        os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
        os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
        if str(VENDOR) not in sys.path:
            sys.path.insert(0, str(VENDOR))
        from discoveryworld.DiscoveryWorldAPI import DiscoveryWorldAPI

        class JSONOnlyAPI(DiscoveryWorldAPI):
            def getAgentObservation(self, agentIdx):
                response = {"errors": [], "ui": {}, "vision": {}}
                ui_json = self.ui[agentIdx].renderJSON()
                response["ui"] = ui_json
                self.taskProgress = ui_json["taskProgress"]
                self.steps = ui_json["world_steps"]
                return response

        self.api = JSONOnlyAPI(threadID=thread_id)
        # The API creates a frame directory on load; no frames are rendered here.
        self.api.FRAME_DIR = f"{LOG_ROOT / 'discoveryworld' / 'frames' / f'thread{thread_id}'}/"

    def load(self, scenario: str, seed: int) -> dict[str, Any]:
        if not self.api.loadScenario(scenarioName=scenario, difficultyStr=DIFFICULTY, randomSeed=seed, numUserAgents=1):
            raise RuntimeError(f"failed to load {scenario} {DIFFICULTY} seed={seed}")
        self.api.world.saveWorldHistory = lambda: None
        return self.observation()

    def observation(self) -> dict[str, Any]:
        return self.api.getAgentObservation(agentIdx=0)

    def step(self, action: dict[str, Any]) -> tuple[Any, dict[str, Any]]:
        result = _jsonable(self.api.performAgentAction(agentIdx=0, actionJSON=action))
        self.api.tick()
        return result, self.observation()

    def prompt_fields(self, observation: Mapping[str, Any]) -> dict[str, Any]:
        ui = (observation or {}).get("ui") or {}
        location = ui.get("agentLocation") or {}
        if self.api.isAgentInDialog(agentIdx=0):
            block = DIALOG_BLOCK.format(dialog_box=_dumps(ui.get("dialog_box") or {}))
        else:
            interactable = list(ui.get("inventoryObjects") or []) + list(ui.get("accessibleEnvironmentObjects") or [])
            block = ACTIONS_BLOCK.format(
                known_actions=_dumps(self.api.listKnownActions(limited=False)),
                teleport=_dumps(self.api.listTeleportLocationsDict()),
                interactable=_dumps([_compact_object(item) for item in interactable]),
            )
        return {
            "ACTION_HELP": self.api.additionalActionDescriptionString().strip(),
            "FACING": location.get("faceDirection") or "unknown",
            "VALID_DIRS": json.dumps(location.get("directions_you_can_move") or [], ensure_ascii=False),
            "OBSERVATION": _dumps(compact_observation(observation)),
            "DIALOG_OR_ACTIONS": block,
        }


def _coerce(action_name: str, key: str, value: Any) -> Any:
    if value is None or value == "":
        return None
    if (action_name in LOCATION_ARG_ACTIONS and key == "arg1") or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    text = str(value).strip()
    return int(text) if text.lstrip("-").isdigit() else value


def parse_action(output: Mapping[str, Any]) -> dict[str, Any]:
    if "chosen_dialog_option_int" in output:
        try:
            return {"chosen_dialog_option_int": int(output["chosen_dialog_option_int"])}
        except (TypeError, ValueError):
            return {"chosen_dialog_option_int": 1}
    nested = output.get("action")
    if isinstance(nested, dict):
        name = str(nested.get("action") or "").strip()
        arg1, arg2 = nested.get("arg1", output.get("arg1")), nested.get("arg2", output.get("arg2"))
    else:
        name, arg1, arg2 = str(nested or "").strip(), output.get("arg1"), output.get("arg2")
    if not name or name.upper() == "SUBMIT":
        return dict(FALLBACK_ACTION)
    return {"action": name, "arg1": _coerce(name, "arg1", arg1), "arg2": _coerce(name, "arg2", arg2)}


def _history(steps: list[Mapping[str, Any]]) -> str:
    blocks = []
    for index, step in enumerate(steps, start=1):
        parts = [f"Step {index}"]
        if step.get("thought"):
            parts.append(f"Thought: {step['thought']}")
        parts.append(f"Action: {json.dumps(step.get('action'), ensure_ascii=False)}")
        if step.get("prediction"):
            parts.append(f"Expected result: {step['prediction']}")
        message = (step.get("observation") or {}).get("last_action_message")
        if message:
            parts.append(f"Feedback: {message}")
        blocks.append("\n".join(parts))
    return "\n\n".join(blocks) or "(no previous actions)"


class DiscoveryWorld(Environment):
    name = "discoveryworld"
    root = ROOT
    temperature = 0.0

    def __init__(self) -> None:
        self.world: _World | None = None
        self.thread = 0

    def cases(self, split: str) -> list[dict[str, Any]]:
        self.thread = THREAD_BASE[split]
        return [
            {"case_id": f"{slugify(theme)}_s{seed}", "task_key": slugify(theme), "scenario": theme, "seed": seed}
            for theme in THEMES
            for seed in SPLIT_SEEDS[split]
        ]

    def reset(self, case: Mapping[str, Any]) -> dict[str, Any]:
        self.thread += 1
        self.world = _World(self.thread)
        self.observation = self.world.load(case["scenario"], case["seed"])
        self.task = _task_text(self.observation) or "(missing task description)"
        return {"task": self.task, "scenario": case["scenario"], "difficulty": DIFFICULTY, "seed": case["seed"]}

    def task_fields(self, ledger: WorldLedger, steps: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            **self.world.prompt_fields(self.observation),
            "TASK": self.task,
            "HISTORY": _history(steps),
            "STATIC_WORLD_MODEL": self.render_rules(ledger.rules),
        }

    def parse_step(self, output: dict[str, Any], raw: str) -> dict[str, Any]:
        return {
            "thought": str(output.get("thought") or "").strip(),
            "action": parse_action(output),
            "prediction": str(output.get("state_prediction") or output.get("expected_result") or "").strip(),
        }

    def step(self, action: dict[str, Any]) -> dict[str, Any]:
        seen = compact_observation(self.observation)
        result, self.observation = self.world.step(action)
        self.task = _task_text(self.observation) or self.task
        done = bool(self.world.api.areTasksComplete())
        return {
            "observation": {
                "last_action_message": _message(self.observation),
                "result": result,
                "done": done,
                "seen_before_action": seen,
                "evaluator": _scorecard(self.world.api),
            },
            "done": done,
        }

    def evaluate(self, steps: list[dict[str, Any]]) -> dict[str, Any]:
        card = _scorecard(self.world.api)
        self.world = None
        return {**card, "metrics": {"procedure": card["procedure"]}}

    # --- WorldAbduct -------------------------------------------------------
    def render_rules(self, rules: list[Mapping[str, str]]) -> str:
        return "\n\n".join(rule["rule"] for rule in rules) or "(none yet)"

    def wants_goal_judgment(self, record: Mapping[str, Any]) -> bool:
        return True

    def summary_scope(self, task_key: str | None) -> str:
        return "All DiscoveryWorld themes." if task_key is None else f"DiscoveryWorld theme: {task_key}."

    def evolution_fields(self, record: Mapping[str, Any], harness: Harness) -> dict[str, Any]:
        info = record["info"]
        return {
            "TASK": record["task"],
            "SCENARIO": f"{info['scenario']} / {info['difficulty']} / seed {info['seed']}",
            "HARNESS_PROMPT": harness.template("task_agent"),
            "PROMPT_ADDITIONS": harness.evolution("task_agent") or "(none yet)",
            "STATIC_WORLD_MODEL": self.render_rules(harness.rules()),
        }

    @staticmethod
    def _trace(record: Mapping[str, Any]) -> list[dict[str, Any]]:
        return [
            {
                "step": step["step"],
                "action": {k: v for k, v in (step.get("action") or {}).items() if v is not None},
                "state_prediction": _clip(step.get("prediction"), 200),
                "last_action_message": _clip((step.get("observation") or {}).get("last_action_message"), 400),
            }
            for step in record["steps"]
            if "observation" in step
        ]

    def episode_evidence(self, view: str, record: Mapping[str, Any], step: Mapping[str, Any] | None) -> Any:
        if view == "state_consistency":
            observation = step.get("observation") or {}
            return {
                "step": step["step"],
                "observation_before_action": observation.get("seen_before_action") or {},
                "action": step.get("action"),
                "state_prediction": step.get("prediction") or "(empty)",
                "actual_feedback": observation.get("last_action_message") or "(empty)",
            }
        evaluation = _drop_gold(record["evaluation"])
        curve = [
            {
                "step": step["step"],
                "procedure": step["observation"]["evaluator"]["procedure"],
                "completed_items": [
                    item["name"] for item in step["observation"]["evaluator"]["score_card"] if item["completed"]
                ],
            }
            for step in record["steps"]
            if "observation" in step
        ]
        return {
            "compressed_trajectory": self._trace(record),
            "oracle_evaluator": {
                **{k: evaluation.get(k) for k in ("success", "completed", "procedure", "score", "max_score")},
                "n_steps": len(record["steps"]),
                "score_card": evaluation.get("score_card"),
                "score_curve": curve,
            },
        }

    def abduction_session(self, record: Mapping[str, Any]) -> AbductionSession:
        self.thread += 1
        return _Session(record, THREAD_BASE["abduction"] + self.thread)


class _Session(AbductionSession):
    def __init__(self, record: Mapping[str, Any], thread_id: int) -> None:
        self.world = _World(thread_id)
        self.observation = self.world.load(record["info"]["scenario"], record["info"]["seed"])
        self.trace = DiscoveryWorld._trace(record)

    def fields(self) -> dict[str, Any]:
        return {**self.world.prompt_fields(self.observation), "SOURCE_TRACE": self.trace}

    def act(self, action: Any) -> Any:
        action = parse_action(action if isinstance(action, dict) else {"action": action})
        result, self.observation = self.world.step(action)
        return {"action": action, "result": result, "last_action_message": _message(self.observation)}

    def close(self) -> Any:
        self.world = None
        return None
