"""Run the checked-in, read-only exploratory queries and retain their results."""

import argparse
import json
from pathlib import Path

from load import ClickHouse


def analyze(args):
    args.output.mkdir(parents=True, exist_ok=False)
    client = ClickHouse(args.database, args.port)
    for path in sorted((Path(__file__).parent / "queries").glob("*.sql")):
        if args.only and path.stem not in args.only:
            continue
        rows = client.rows(path.read_text())
        result = {"database": args.database, "query": path.read_text(), "rows": rows}
        with (args.output / (path.stem + ".json")).open("x") as stream:
            json.dump(result, stream, indent=2, sort_keys=True)
            stream.write("\n")
        print(path.stem, json.dumps(rows), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--database", default="spraypoint_small_v1")
    parser.add_argument("--port", type=int, default=8123)
    parser.add_argument("--only", nargs="+", help="Run just these query file stems")
    analyze(parser.parse_args())
