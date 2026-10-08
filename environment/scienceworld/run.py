"""ScienceWorld: ``python -m environment.scienceworld.run {run,evolve} ...``."""

from eledger.cli import main

from .env import ScienceWorld


def add_args(parser) -> None:
    parser.add_argument("--simplifications", default="", help="ScienceWorld simplification string, e.g. openDoors")


if __name__ == "__main__":
    main(
        lambda args: ScienceWorld(max_steps=args.max_steps, simplifications=args.simplifications),
        add_args=add_args,
        splits=("train", "dev", "test"),
        max_steps=50,
    )
