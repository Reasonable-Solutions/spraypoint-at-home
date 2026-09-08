"""Fail-fast exact replay of all archived scores without replaying traffic reports."""

import argparse
import json
from collections import Counter
from pathlib import Path

import diagnose
import features

campaign = features.campaign


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("receipt", type=Path)
    args = parser.parse_args()
    graphs = diagnose.graphs(args.directory)
    paths = sorted((args.directory / "scores").glob("*.json.gz"))
    changed = Counter()
    hashes = {}
    for index, path in enumerate(paths, 1):
        before = campaign.base.sha(path)
        saved = campaign.read(path)
        if path.name != f"{saved['graph_digest']}.json.gz":
            raise ValueError(f"score filename/key mismatch: {path}")
        original = features.original_features(graphs[saved["graph_digest"]])
        actual = features.normalize_histogram(original)
        features.require_equal(saved["features"], actual, str(path))
        for key in original:
            if campaign.encoded(original[key]) != campaign.encoded(
                saved["features"][key]
            ):
                changed[key] += 1
        if campaign.base.sha(path) != before:
            raise ValueError(f"score changed while auditing: {path}")
        hashes[path.name] = before
        if index % 100 == 0 or index == len(paths):
            print(
                json.dumps(
                    {
                        "scores_checked": index,
                        "scores_total": len(paths),
                        "normalized_differences": dict(changed),
                    }
                ),
                flush=True,
            )
    if not paths:
        raise ValueError("no archived scores")
    receipt = {
        "version": 1,
        "exact_after_histogram_key_normalization": True,
        "scores": hashes,
        "normalized_differences": dict(changed),
        "sources": {
            p.name: campaign.base.sha(p) for p in Path(__file__).parent.glob("*.py")
        },
        "plan_sha256": campaign.base.sha(args.directory / "plan.json"),
    }
    campaign.write(args.receipt, receipt)


if __name__ == "__main__":
    main()
