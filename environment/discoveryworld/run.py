"""DiscoveryWorld: ``python -m environment.discoveryworld.run {run,evolve} ...``."""

from eledger.cli import main

from .env import DiscoveryWorld

if __name__ == "__main__":
    main(lambda args: DiscoveryWorld(), splits=("train", "valid", "test"), max_steps=50)
