"""Command line shared by ``python -m environment.<benchmark>.run``.

    run     run one split with a harness; writes log/{benchmark}/{model}/{run_name}
    evolve  one WorldAbduct round on saved records; writes
            log/{benchmark}/{model}/evolution/{round_name}
    merge   global harness from chosen task layers; writes
            log/{benchmark}/{model}/evolution/{round_name}/harness
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Callable

from .env import Environment
from .harness import Harness
from .llm import LLM, load_config
from .runner import LOG_ROOT, Runner, load_records, log_dir

API_CONFIG = LOG_ROOT.parent / "configs" / "api.yaml"


def main(
    make_env: Callable[[argparse.Namespace], Environment],
    *,
    add_args: Callable[[argparse.ArgumentParser], None] | None = None,
    splits: tuple[str, ...],
    max_steps: int,
) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", type=Path, default=API_CONFIG)
    parser.add_argument("--model")
    parser.add_argument("--base-url")
    parser.add_argument("--api-key")
    parser.add_argument(
        "--harness",
        type=Path,
        help="Evolved harness layer. Omit for the initial harness; evolve defaults to the one its records used.",
    )
    parser.add_argument("--tasks", type=lambda value: value.split(","), help="Only these task keys, comma-separated.")
    parser.add_argument("--max-steps", type=int, default=max_steps)
    if add_args:
        add_args(parser)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run")
    run.add_argument("--split", choices=splits, required=True)
    run.add_argument("--run-name", help="Defaults to the split name.")
    run.add_argument("--limit", type=int, default=0)
    evolve = commands.add_parser("evolve")
    evolve.add_argument("--records", type=Path, nargs="+", required=True, help="Run directories to evolve from.")
    evolve.add_argument("--round-name", required=True)
    evolve.add_argument("--failed-only", action="store_true")
    evolve.add_argument("--views", nargs="+")
    evolve.add_argument("--max-actions", type=int, default=50)
    evolve.add_argument("--keep-task-prompts", action="store_true")
    merge = commands.add_parser("merge")
    merge.add_argument("--layers", type=Path, nargs="+", required=True, help="Task layers, e.g. .../round-2/tasks/task3")
    merge.add_argument("--round-name", required=True)
    merge.add_argument("--keep-task-prompts", action="store_true")
    args = parser.parse_args()

    env = make_env(args)
    config = load_config(args.api, model=args.model, base_url=args.base_url, api_key=args.api_key)
    if config.get("temperature") is None:
        config["temperature"] = env.temperature
    llm = LLM.from_config(config)
    harness = Harness(env.prompt_dir, args.harness)
    try:
        if args.command == "run":
            cases = env.cases(args.split)
            if args.tasks:
                cases = [case for case in cases if case["task_key"] in args.tasks]
            if args.limit:
                cases = cases[: args.limit]
            out = log_dir(env.name, llm.model, args.run_name or args.split)
            print(Runner(env, harness, llm, max_steps=args.max_steps).run_split(cases, out), flush=True)
            return
        from worldabduct import VIEWS, evolve as run_evolution, merge as run_merge

        out = log_dir(env.name, llm.model, "evolution", args.round_name)
        if args.command == "merge":
            layers = {path.name: path for path in args.layers}
            layer = run_merge(env, llm, harness, layers, out, keep_task_prompts=args.keep_task_prompts)
        else:
            records = [record for path in args.records for record in load_records(path)]
            if args.failed_only:
                records = [record for record in records if not record["success"]]
            if args.tasks:
                records = [record for record in records if record["case"]["task_key"] in args.tasks]
            if not records:
                raise SystemExit(f"No records to evolve under {[str(path) for path in args.records]}.")
            if args.harness is None:
                used = {record["harness"] for record in records}
                if len(used) > 1:
                    raise SystemExit(f"Records were run with different harnesses {sorted(map(str, used))}; pass --harness.")
                harness = Harness(env.prompt_dir, used.pop() if used else None)
            layer = run_evolution(
                env,
                llm,
                harness,
                records,
                out,
                views=tuple(args.views or VIEWS),
                max_actions=args.max_actions,
                keep_task_prompts=args.keep_task_prompts,
            )
        print(f"evolved harness: {layer}", flush=True)
    finally:
        env.close()
