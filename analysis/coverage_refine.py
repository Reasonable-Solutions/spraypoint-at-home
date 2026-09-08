"""Rescore immutable saved topology profiles; never call the route calculator."""

import argparse
import hashlib
import json
import subprocess
from collections import Counter
from pathlib import Path

from obstruction import WITNESSES, write


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def summarize(rows, catalog):
    summary = {
        "graphs": 0,
        "profiles": 0,
        "original_trials": 0,
        "observed_rejections": 0,
        "excluding_witnesses": {},
        "strata": {},
        "examples": {},
    }
    seen = set()
    for row in rows:
        graph_id = row["graph_id"]
        if row["version"] != 1 or graph_id in seen:
            raise ValueError("duplicate graph or unknown refinement version")
        seen.add(graph_id)
        if row["original_trials"] != 4:
            raise ValueError("expected four original seeds per graph")
        scores = catalog[graph_id]["scores"]
        n, m = scores["n"], scores["m"]
        if {r["router"] for r in row["risks"]} != {
            v["id"] for v in catalog[graph_id]["graph"]["nodes"]
        }:
            raise ValueError("incomplete destination profiles")
        flags = {
            name: any(r[name] for r in row["risks"])
            for name in ["shallow_choice_risk", "avoidable_component_risk"]
        }
        if flags["avoidable_component_risk"] and not flags["shallow_choice_risk"]:
            raise ValueError("refinement is not a subset")
        for seed, destination in row["observed_failures"]:
            if not any(
                r["router"] == destination and r["avoidable_component_risk"]
                for r in row["risks"]
            ):
                raise ValueError(f"missed rejection: {graph_id} {seed} {destination}")
        failure = bool(row["observed_failures"])
        summary["graphs"] += 1
        summary["profiles"] += len(row["risks"])
        summary["original_trials"] += row["original_trials"]
        summary["observed_rejections"] += len(row["observed_failures"])
        if graph_id in WITNESSES:
            continue
        for name, flag in flags.items():
            matrix = summary["excluding_witnesses"].setdefault(
                name,
                Counter(
                    dict.fromkeys(
                        [
                            "true_positive",
                            "false_positive",
                            "true_negative",
                            "false_negative",
                        ],
                        0,
                    )
                ),
            )
            matrix[
                "true_positive"
                if flag and failure
                else "false_positive"
                if flag
                else "false_negative"
                if failure
                else "true_negative"
            ] += 1
        family = "tree" if m == n - 1 else "unicyclic" if m == n else "multicyclic"
        for stratum in [f"n={n}", family]:
            group = summary["strata"].setdefault(stratum, Counter())
            group["graphs"] += 1
            group["observed_failing_graphs"] += failure
            group["old_flagged"] += flags["shallow_choice_risk"]
            group["new_flagged"] += flags["avoidable_component_risk"]
            group["new_flagged_without_observed_failure"] += (
                flags["avoidable_component_risk"] and not failure
            )
        for label, condition in [
            (
                "removed_false_positive",
                flags["shallow_choice_risk"] and not flags["avoidable_component_risk"],
            ),
            (
                "remaining_unobserved_risk",
                flags["avoidable_component_risk"] and not failure,
            ),
        ]:
            previous = summary["examples"].get(label)
            if condition and (
                previous is None
                or (n, m, graph_id)
                < (previous["n"], previous["m"], previous["graph_id"])
            ):
                summary["examples"][label] = {
                    "graph_id": graph_id,
                    "n": n,
                    "m": m,
                    "shape": catalog[graph_id]["shape"],
                    "risks": row["risks"],
                }
    if seen != set(catalog):
        raise ValueError("incomplete graph coverage")
    return summary


def main(args):
    root = Path(__file__).resolve().parents[1]
    source_path = root / "docs/sweeps/small-v1/obstruction/report.json"
    source = json.loads(source_path.read_text())
    if sha(args.audit) != source["artifact_sha256"]["audit.jsonl"]:
        raise ValueError("archived audit checksum mismatch")
    if sha(args.catalog) != source["source_manifest"]["sha256"]["catalog.jsonl"]:
        raise ValueError("catalog checksum mismatch")
    args.output.mkdir(parents=True, exist_ok=False)
    binary = args.binary.resolve()
    output = args.output / "coverage.jsonl"
    with output.open("xb") as stream:
        subprocess.run(
            [str(binary), "coverage-refine", str(args.audit)], stdout=stream, check=True
        )
    with args.catalog.open() as stream:
        catalog = {r["id"]: r for r in map(json.loads, stream)}
    with output.open() as stream:
        summary = summarize(map(json.loads, stream), catalog)
    expected = source["summary"]
    if (
        summary["original_trials"] != expected["trials"]
        or summary["observed_rejections"] != expected["audited_rejections"]
        or summary["excluding_witnesses"]["shallow_choice_risk"]
        != expected["excluding_witnesses"]["shallow_choice_risk"]
    ):
        raise ValueError("refinement lost original observation coverage")
    sources = sorted(
        [
            root / "Cargo.toml",
            root / "Cargo.lock",
            Path(__file__).resolve(),
            root / "analysis/obstruction.py",
        ]
        + list((root / "crates").rglob("*.rs"))
        + list((root / "crates").rglob("Cargo.toml"))
    )
    report = {
        "version": 1,
        "source_audit_sha256": sha(args.audit),
        "source_report_sha256": sha(source_path),
        "parameters": source["parameters"],
        "seeds": source["seeds"],
        "routing_calculations_executed": 0,
        "source_sha256": {str(p.relative_to(root)): sha(p) for p in sources},
        "binary_sha256": sha(binary),
        "coverage_sha256": sha(output),
        "revision": subprocess.check_output(
            [
                "jj",
                "log",
                "--no-graph",
                "-r",
                "@",
                "-T",
                'change_id ++ " " ++ commit_id',
            ],
            cwd=root,
            text=True,
        ),
        "summary": summary,
    }
    for label, example in summary["examples"].items():
        write(args.output / f"{label}-catalog.json", catalog[example["graph_id"]])
    write(args.output / "report.json", report)
    print(
        json.dumps(
            {k: v for k, v in summary.items() if k != "examples"},
            indent=2,
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--audit", type=Path, default=Path("target/obstruction-v1-slack/audit.jsonl")
    )
    parser.add_argument(
        "--catalog", type=Path, default=Path("target/small-v1/catalog.jsonl")
    )
    parser.add_argument(
        "--binary", type=Path, default=Path("target/release/spraypoint-experiments")
    )
    main(parser.parse_args())
