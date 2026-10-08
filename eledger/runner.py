"""Episode loop of E-Ledger and the ``log/{benchmark}/{model}`` layout."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Mapping

from .agents import Agent, AgentError, StateTracker
from .env import Environment
from .gate import PolicyGate
from .harness import Harness, to_text
from .ledger import WorldLedger
from .llm import LLM

LOG_ROOT = Path(__file__).resolve().parents[1] / "log"


def log_dir(benchmark: str, model: str, *parts: str) -> Path:
    return LOG_ROOT.joinpath(benchmark, model, *parts)


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(to_text(value) + "\n", encoding="utf-8")


def read_json(path: Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


class Runner:
    def __init__(self, env: Environment, harness: Harness, llm: LLM, *, max_steps: int) -> None:
        self.env = env
        self.harness = harness
        self.llm = llm
        self.max_steps = max_steps
        repairs = env.task_agent_repairs
        self.task_agent = Agent(llm, harness, "task_agent", max_repairs=repairs, strict=repairs > 0)
        self.tracker = (
            StateTracker(Agent(llm, harness, "state_tracking_agent")) if env.use_state_tracker else None
        )
        self.gate = (
            PolicyGate(env.policies(), Agent(llm, harness, "policy_context_agent"), env.tool_schemas())
            if env.use_gate
            else None
        )

    def run_case(self, case: Mapping[str, Any]) -> dict[str, Any]:
        env = self.env
        ledger = WorldLedger(self.harness.rules(), env.state_collections)
        started = time.time()
        info = env.reset(case)
        steps: list[dict[str, Any]] = []
        error = None
        for index in range(1, self.max_steps + 1):
            state_before = ledger.state.view() if self.tracker is not None else None
            try:
                result = self.task_agent(
                    env.task_fields(ledger, steps),
                    task_key=case["task_key"],
                    validate=lambda output: env.validate_step(output, ledger, steps),
                )
            except AgentError as exc:
                error = str(exc)
                steps.append({"step": index, "error": error, "task_agent": exc.calls})
                break
            record = {"step": index, **env.parse_step(result["output"], result["raw"]), "task_agent": result["calls"]}
            if state_before is not None:
                record["dynamic_state"] = state_before
            record = env.review_termination(record, steps)
            if record.get("terminate"):
                steps.append(record)
                break
            if not record.get("action"):
                record["observation"] = {"error": "No action provided but terminate is false."}
                steps.append(record)
                continue
            if self.env.use_gate:
                action, blocked = env.pre_gate(record["action"], steps)
                record["action"] = action
                if blocked:
                    verdict = {"decision": "block", "reason": blocked, "missing_context": []}
                else:
                    try:
                        verdict = self.gate.check(
                            action,
                            state=env.gate_state(action, ledger),
                            dynamic_state=ledger.state.view(),
                            fields=env.gate_fields(action, ledger),
                            validate_bindings=lambda output: env.validate_bindings(output, action, ledger),
                            task_key=case["task_key"],
                        )
                    except AgentError as exc:
                        verdict = {"decision": "stop", "reason": str(exc), "missing_context": [], "calls": exc.calls}
                record["gate"] = verdict
                if verdict["decision"] != "execute":
                    steps.append(record)
                    if verdict["decision"] == "stop":
                        error = verdict["reason"]
                        break
                    continue
            feedback = env.step(record["action"])
            record["observation"] = feedback["observation"]
            record["done"] = bool(feedback.get("done"))
            # A tool that failed before returning a result gives the tracker nothing to reconcile.
            if self.tracker is not None and not feedback.get("failed"):
                try:
                    record["state_tracking"] = self.tracker.update(
                        ledger,
                        env.tracker_fields(record, ledger),
                        validate_ids=lambda output: env.validate_tracking(output, record, ledger),
                        task_key=case["task_key"],
                    )
                except AgentError as exc:
                    error = str(exc)
                    record["state_tracking"] = {"error": error, "calls": exc.calls}
                    steps.append(record)
                    break
            steps.append(record)
            if record["done"]:
                break
        evaluation = env.evaluate(steps)
        return {
            "case": dict(case),
            "task": info["task"],
            "info": {key: value for key, value in info.items() if key != "task"},
            "model": self.llm.model,
            "harness": str(self.harness.layer_dir) if self.harness.layer_dir else None,
            "steps": steps,
            "error": error,
            "final_dynamic_state": ledger.state.view(),
            "evaluation": evaluation,
            "success": bool(evaluation.get("success")),
            "seconds": round(time.time() - started, 1),
        }

    def run_split(self, cases: list[dict[str, Any]], out_dir: Path) -> dict[str, Any]:
        out_dir.mkdir(parents=True, exist_ok=True)
        for position, case in enumerate(cases, start=1):
            path = out_dir / "cases" / f"{case['case_id']}.json"
            if path.is_file():
                print(f"[{position}/{len(cases)}] {case['case_id']}: cached", flush=True)
                continue
            print(f"[{position}/{len(cases)}] {case['case_id']}: start", flush=True)
            record = self.run_case(case)
            write_json(path, record)
            print(
                f"[{position}/{len(cases)}] {case['case_id']}: success={record['success']} "
                f"steps={len(record['steps'])}",
                flush=True,
            )
        return summarize(out_dir)


def load_records(run_dir: Path) -> list[dict[str, Any]]:
    return [read_json(path) for path in sorted((Path(run_dir) / "cases").glob("*.json"))]


def summarize(run_dir: Path) -> dict[str, Any]:
    records = load_records(run_dir)
    summary = {
        "cases": len(records),
        "success_rate": sum(r["success"] for r in records) / len(records) if records else 0.0,
        "average_steps": sum(len(r["steps"]) for r in records) / len(records) if records else 0.0,
        "failed": [r["case"]["case_id"] for r in records if not r["success"]],
    }
    extra = [r["evaluation"].get("metrics") for r in records if r["evaluation"].get("metrics")]
    for key in sorted({k for item in extra for k in item}):
        summary[key] = sum(float(item.get(key) or 0) for item in extra) / len(extra)
    write_json(Path(run_dir) / "summary.json", summary)
    return summary
