"""Read-only reproduction of the first archived graph-feature mismatch."""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "analysis"))
# Match the campaign's import order (thread limits before NumPy/SciPy).
# isort: off
import regime_campaign as campaign
import regime_analysis as analysis
# isort: on


def graphs(out):
    result = {}
    for name in ["catalog.json.gz", "references.json.gz"]:
        for row in campaign.read(out / name).values():
            if row["status"] != "generated":
                continue
            graph = campaign.read(out / row["graph"])
            case = {"graph": graph, "endpoints": [], "flows": []}
            for state in campaign.protocol.STATES:
                changed = campaign.protocol.materialize(case, state, row["failures"])
                if changed is not None:
                    g = changed["graph"]
                    result[campaign.protocol.digest(g)] = g
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    indexed = graphs(args.directory)
    print(json.dumps({"indexed_graphs": len(indexed)}), flush=True)
    for index, path in enumerate(sorted((args.directory / "scores").glob("*.json.gz"))):
        saved = campaign.read(path)
        graph = indexed[saved["graph_digest"]]
        actual = analysis.structural_features(graph)
        expected = saved["features"]
        if campaign.encoded(actual) != campaign.encoded(expected):
            differences = {
                key: {"saved": expected[key], "replayed": actual[key]}
                for key in expected
                if campaign.encoded(expected[key]) != campaign.encoded(actual[key])
            }
            print(
                json.dumps(
                    {
                        "index": index,
                        "path": str(path),
                        "n": len(graph["nodes"]),
                        "differences": differences,
                    },
                    indent=2,
                ),
                flush=True,
            )
            return
        if (index + 1) % 100 == 0:
            print(json.dumps({"checked": index + 1}), flush=True)
    print("All graph features replayed exactly", flush=True)


if __name__ == "__main__":
    main()
