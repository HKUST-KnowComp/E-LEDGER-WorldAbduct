"""WoW E0 (live ServiceNow): ``python -m environment.wow.run {run,evolve} ...``.

Every run mutates the ServiceNow instance in ``environment/wow/.env`` and
restores the task's initial state before and after each case.
"""

from eledger.cli import main

from .env import WoW

if __name__ == "__main__":
    main(lambda args: WoW(), splits=("train", "valid", "test"), max_steps=50)
