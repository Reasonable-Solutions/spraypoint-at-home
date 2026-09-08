"""Verify extracted fixtures, exact sensitivity replay and optional cross-process identity."""

import argparse
from pathlib import Path

import exemplars as e


def check(folder, comparison=None):
    manifest = e.read(folder / "manifest.json")
    paths = {
        str(p.relative_to(folder)): e.sha(p)
        for p in sorted(folder.rglob("*.json"))
        if p.name != "manifest.json"
    }
    if paths != manifest["files"]:
        raise ValueError("artifact hash/inventory mismatch")
    report = e.read(folder / "report.json")
    for name, digest in report["source_sha256"].items():
        if e.sha(e.ROOT / name) != digest:
            raise ValueError(f"analysis source changed: {name}")
    seeds = report["source_manifest"]["plan"]["config"]["routing_seeds"]
    rows_checked = 0
    for example in report["examples"]:
        graph_folder = folder / "graphs" / example["graph_id"]
        rows = e.read(graph_folder / "measurements.json")
        lookup = {e.surface.key(r): r for r in rows}
        if len(rows) != len(lookup):
            raise ValueError("duplicate measurement")
        replay = e.cells(rows, lookup, seeds)
        if e.encoded(replay) != e.encoded(e.read(graph_folder / "sensitivity.json")):
            raise ValueError("sensitivity replay differs")
        if e.encoded(
            [r for r in replay if r["params"] == example["focus_params"]]
        ) != e.encoded(example["focus"]):
            raise ValueError("focus summary differs")
        catalog = e.read(graph_folder / "catalog.json")
        case = e.read(graph_folder / "case.json")
        observation = e.read(graph_folder / "representative-observation.json")
        if (
            case["graph"] != catalog["graph"]
            or catalog["id"] != example["graph_id"]
            or observation["case_id"] != example["representative_case_id"]
        ):
            raise ValueError("fixture identity mismatch")
        task = observation["scheduled"]
        if (
            case["params"] != task["params"]
            or case["routing_seed"] != task["seed"]
            or case["failures"] != task["failures"]
            or case["routing"] != task["routing"]
        ):
            raise ValueError("fixture schedule mismatch")
        rows_checked += len(rows)
    if comparison is not None:
        other = e.read(comparison / "manifest.json")
        if e.encoded(other) != e.encoded(manifest):
            raise ValueError("cross-process extraction differs")
        check(comparison)
    return {
        "version": 1,
        "exact_sensitivity_replay": True,
        "cross_process_artifact_identity": comparison is not None,
        "graphs": len(report["examples"]),
        "measurement_rows": rows_checked,
        "files": len(paths),
        "manifest_sha256": e.sha(folder / "manifest.json"),
        "checker_sha256": e.sha(Path(__file__)),
        "new_routing_or_traffic_runs": 0,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--compare", type=Path)
    parser.add_argument("--receipt", type=Path)
    args = parser.parse_args()
    result = check(args.directory, args.compare)
    if args.receipt:
        e.write(args.receipt, result)
    print(e.encoded(result).decode(), end="")
