"""Population audit of a fixed p=h=ell=1 obstruction, not a traffic campaign."""

import argparse
import hashlib
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "clickhouse"))
from load import ClickHouse

WITNESSES = {
    "a6b8408929c89117d2b64319d36117de6cd37eb0d1c6c4f4084e34d92581e734",
    "61afb16fcd3108924979f571c12f39767d8b7c5098b00b6a33497ad28e09d009",
}
QUERY = """SELECT graph_id,seed,status,forwarding_digest,unsupported_reason
FROM cases WHERE phase='construction' AND p=1 AND h=1 AND ell=1
ORDER BY graph_id,seed"""


def write(path, value):
    with path.open("x") as out:
        json.dump(value, out, sort_keys=True, indent=2, allow_nan=False)
        out.write("\n")


def summarize(audits, catalog, baselines):
    result = {
        "graphs": 0,
        "trials": 0,
        "supported_trials": 0,
        "matching_baselines": 0,
        "audited_rejections": 0,
        "excluding_witnesses": {},
        "strata": {},
        "slack": Counter(),
        "examples": {},
    }
    seen = set()
    for audit in audits:
        graph_id = audit["graph_id"]
        if graph_id in seen:
            raise ValueError("duplicate graph in audit")
        seen.add(graph_id)
        scores = catalog[graph_id]["scores"]
        n, m = scores["n"], scores["m"]
        family = "tree" if m == n - 1 else "unicyclic" if m == n else "multicyclic"
        graph_failure = any(t["error"] is not None for t in audit["trials"])
        flags = {
            name: any(r[name] for r in audit["risks"])
            for name in ["residual_disconnected", "shallow_choice_risk"]
        }
        flags["has_leaf"] = "1" in scores["degrees"]
        result["graphs"] += 1
        for trial in audit["trials"]:
            key = (graph_id, trial["seed"])
            expected = baselines.pop(key)
            error = trial["error"]
            supported = error is None
            if (
                (expected["status"] == "success") != supported
                or (trial["forwarding_digest"] or "") != expected["forwarding_digest"]
                or (error["reason"] if error else "") != expected["unsupported_reason"]
            ):
                raise ValueError(f"original campaign mismatch {key}")
            result["matching_baselines"] += 1
            result["trials"] += 1
            result["supported_trials"] += supported
            if error:
                ring = trial["rejected_ring"]
                if (
                    not ring
                    or not ring["selected_whole_components"]
                    or ring["destination"] != error["destination"]
                ):
                    raise ValueError(f"missing mechanism evidence {key}")
                result["audited_rejections"] += 1
            for slack in trial["slack"]:
                # Whole-graph early stopping censors later destinations. Only
                # count reached ring constructions, not hypothetical outcomes.
                rejected = (
                    error is not None and error["destination"] == slack["destination"]
                )
                result["slack"]["observed_destinations"] += 1
                if slack["inner_outer_balance"] < 0:
                    result["slack"][
                        "negative_balance_rejected"
                        if rejected
                        else "negative_balance_not_rejected"
                    ] += 1
                    if not rejected and "negative_balance" not in result["examples"]:
                        result["examples"]["negative_balance"] = {
                            "graph_id": graph_id,
                            "seed": trial["seed"],
                            "slack": slack,
                        }
                if any(x < 0 for x in slack["waypoint_choice_slack"].values()):
                    result["slack"][
                        "shortened_parent_rejected"
                        if rejected
                        else "shortened_parent_not_rejected"
                    ] += 1
        if graph_id not in WITNESSES:
            for name, flag in flags.items():
                matrix = result["excluding_witnesses"].setdefault(
                    name,
                    Counter(
                        {
                            "true_positive": 0,
                            "false_positive": 0,
                            "true_negative": 0,
                            "false_negative": 0,
                        }
                    ),
                )
                matrix[
                    "true_positive"
                    if flag and graph_failure
                    else "false_positive"
                    if flag
                    else "false_negative"
                    if graph_failure
                    else "true_negative"
                ] += 1
            for stratum in [
                f"n={n}",
                family,
                "leafless" if not flags["has_leaf"] else "with_leaves",
            ]:
                group = result["strata"].setdefault(stratum, Counter())
                group["graphs"] += 1
                group["graphs_with_observed_failure"] += graph_failure
                group["risk_flagged"] += flags["shallow_choice_risk"]
                group["risk_flagged_without_observed_failure"] += (
                    flags["shallow_choice_risk"] and not graph_failure
                )
            examples = []
            if graph_failure and not flags["has_leaf"]:
                examples.append("leafless_failure")
            if flags["shallow_choice_risk"] and not graph_failure:
                examples.append("risk_without_observed_failure")
            for label in examples:
                previous = result["examples"].get(label)
                if previous is None or (n, m, graph_id) < (
                    previous["n"],
                    previous["m"],
                    previous["graph_id"],
                ):
                    result["examples"][label] = {
                        "graph_id": graph_id,
                        "shape": catalog[graph_id]["shape"],
                        "n": n,
                        "m": m,
                        "trials": audit["trials"],
                        "risks": audit["risks"],
                    }
    if baselines or seen != set(catalog):
        raise ValueError("incomplete graph/baseline coverage")
    return result


def main(args):
    root = Path(__file__).resolve().parents[1]
    manifest = json.loads((root / "docs/sweeps/small-v1/manifest.json").read_text())
    for name in ["catalog.jsonl", "config.json"]:
        with (args.dataset / name).open("rb") as src:
            if (
                hashlib.file_digest(src, "sha256").hexdigest()
                != manifest["sha256"][name]
            ):
                raise ValueError(f"source checksum mismatch: {name}")
    client = ClickHouse(args.database)
    if json.loads(client.rows("SELECT raw FROM provenance")[0]["raw"]) != manifest:
        raise ValueError("ClickHouse/source provenance mismatch")
    args.output.mkdir(parents=True, exist_ok=False)
    baseline_rows = client.rows(QUERY)
    baselines = {(r["graph_id"], int(r["seed"])): r for r in baseline_rows}
    if len(baselines) != len(baseline_rows):
        raise ValueError("duplicate baseline key")
    write(args.output / "baselines.json", {"query": QUERY, "rows": baseline_rows})
    binary = args.binary.resolve()
    audit_file = args.output / "audit.jsonl"
    with audit_file.open("xb") as out:
        subprocess.run(
            [str(binary), "obstruction-audit", str(args.dataset)],
            stdout=out,
            check=True,
        )
    with (args.dataset / "catalog.jsonl").open() as src:
        catalog = {r["id"]: r for r in map(json.loads, src)}
    with audit_file.open() as src:
        summary = summarize(map(json.loads, src), catalog, baselines)
    source_paths = sorted(
        [root / "Cargo.lock", root / "Cargo.toml", Path(__file__).resolve()]
        + list((root / "crates").rglob("*.rs"))
        + list((root / "crates").rglob("Cargo.toml"))
    )
    report = {
        "version": 1,
        "parameters": {"p": 1, "h": 1, "ell": 1, "policy": "bounded-small-v1"},
        "seeds": manifest["plan"]["config"]["routing_seeds"],
        "source_manifest": manifest,
        "baseline_query": QUERY,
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
        "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
        "source_sha256": {
            str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in source_paths
        },
        "artifact_sha256": {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(args.output.iterdir())
        },
        "summary": summary,
    }
    write(args.output / "report.json", report)
    # Small reusable counterexamples selected deterministically by graph ID,
    # never used to tune the fixed risk definitions above.
    for label, example in summary["examples"].items():
        write(args.output / f"{label}-catalog.json", catalog[example["graph_id"]])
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
    parser.add_argument("--dataset", type=Path, default=Path("target/small-v1"))
    parser.add_argument(
        "--binary", type=Path, default=Path("target/release/spraypoint-experiments")
    )
    parser.add_argument("--database", default="spraypoint_small_v1")
    main(parser.parse_args())
