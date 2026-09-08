"""Resume only verification/export with an explicit JSON-key normalization amendment."""

import argparse
import fcntl
import json
import sys
from pathlib import Path

import features

campaign = features.campaign
analysis = features.analysis
sys.path.insert(0, str(features.ROOT / "experiments/cached-campaign"))
import runner


def check_audit(out, audit_path):
    audit = campaign.read(audit_path)
    if audit.get("exact_after_histogram_key_normalization") is not True:
        raise ValueError("missing successful exact score audit")
    if audit["plan_sha256"] != campaign.base.sha(out / "plan.json"):
        raise ValueError("audit belongs to a different plan")
    for name, digest in audit["sources"].items():
        if campaign.base.sha(Path(__file__).parent / name) != digest:
            raise ValueError(f"audit source changed: {name}")
    paths = sorted((out / "scores").glob("*.json.gz"))
    actual = {p.name: campaign.base.sha(p) for p in paths}
    if not actual or actual != audit["scores"]:
        raise ValueError("score inventory changed after audit")
    return audit


def install_observers():
    """Progress only; report rows and all scientific calculations stay unchanged."""
    original_row = analysis.data_row
    original_analyze = analysis.analyze
    rows = 0
    scores = 0

    def data_row(*args, **kwargs):
        nonlocal rows
        result = original_row(*args, **kwargs)
        rows += 1
        if rows % 10000 == 0:
            print(json.dumps({"verification_report_rows": rows}), flush=True)
        return result

    def analyze(*args, **kwargs):
        print("verification: exact report replay started", flush=True)
        result = original_analyze(*args, **kwargs)
        print("verification: exact report replay passed", flush=True)
        return result

    def structural_features(graph):
        nonlocal scores
        result = features.structural_features(graph)
        scores += 1
        if scores % 100 == 0:
            print(json.dumps({"verification_features": scores}), flush=True)
        return result

    analysis.data_row = data_row
    analysis.analyze = analyze
    analysis.structural_features = structural_features


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--audit", type=Path, required=True)
    args = parser.parse_args()
    out = args.directory.resolve()
    # Same exclusive coordinator lock as the existing campaign executor.
    with (out / "locks/flat-cpu-coordinator").open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        runner.install(out)  # Retains the full frozen-source and activation gates.
        audit = check_audit(out, args.audit)
        sources = {
            p.name: campaign.base.sha(p) for p in Path(__file__).parent.glob("*.py")
        }
        report_names = ["report", "surface", "controls", "references-report"]
        reports = {
            f"{name}.json.gz": campaign.base.sha(out / f"{name}.json.gz")
            for name in report_names
        }
        folder = out / "executors/feature-json-v1"
        campaign.write(folder / "score-audit.json", audit)
        campaign.write(
            folder / "activation.json",
            {
                "version": 1,
                "method": "integer-distance-histogram-keys-to-json-strings-v1",
                "comparison": "exact canonical bytes; no numeric tolerance",
                "sources": sources,
                "plan_sha256": campaign.base.sha(out / "plan.json"),
                "reports": reports,
                "audit_sha256": campaign.base.sha(folder / "score-audit.json"),
            },
        )
        install_observers()
        print("pipeline phase: check (JSON-key normalization amendment)", flush=True)
        analysis.verify(
            argparse.Namespace(directory=out, binary=out / "bin/spraypoint-experiments")
        )
        for name, digest in reports.items():
            if campaign.base.sha(out / name) != digest:
                raise ValueError(f"report changed during verification: {name}")
        if sources != {
            p.name: campaign.base.sha(p) for p in Path(__file__).parent.glob("*.py")
        }:
            raise ValueError("verification adapter changed during execution")
        print("pipeline phase: export", flush=True)
        analysis.export(out)
        print("verification and Parquet export complete", flush=True)


if __name__ == "__main__":
    main()
