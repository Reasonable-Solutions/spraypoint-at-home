"""Use the common archive/model verifier for the routing-variance study."""

import argparse
from pathlib import Path

import routing_variance
from check_local_archive import main

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument(
        "--archive", type=Path, default=Path("docs/sweeps/routing-variance-v1")
    )
    args = p.parse_args()
    main(args.directory, args.archive, routing_variance, 8640)
