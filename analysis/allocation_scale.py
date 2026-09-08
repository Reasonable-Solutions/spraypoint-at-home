"""Predeclared 16/32/64-node transfer study using the existing allocation runner."""

import argparse
import json
import subprocess
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace

import allocation_replication as base


def specs():
    result = []
    for n in [16, 32, 64]:
        # Grid aspect ratios 4x4, 4x8, 8x8; Clos has four spines at each size.
        for family, size, degree, seed in [
            ("ring", n, 2, 0),
            ("grid", 4 if n < 64 else 8, n // (4 if n < 64 else 8), 0),
            ("clos", n - 4, 4, 0),
            ("bridged-regular", n, 4, 42),
            *[("regular", n, d, seed) for d in [4, 6] for seed in [42, 72555]],
        ]:
            result.append(
                {
                    "n": n,
                    "family": family,
                    "generator_n": size,
                    "degree": degree,
                    "seed": seed,
                }
            )
    return result


def invoke(binary, *args):
    return json.loads(subprocess.check_output([str(binary), *map(str, args)]))


def plan(args):
    output = args.output
    output.mkdir(parents=True, exist_ok=False)
    (output / "fixtures").mkdir()
    (output / "requests").mkdir()
    (output / "observations").mkdir()
    # Persist the complete outcome-independent selection before any calculation.
    base.write(output / "selection.json", {"version": 1, "specs": specs()})
    panel, request_hashes = [], {}
    for index, spec in enumerate(specs()):
        fixture = invoke(
            args.binary,
            "generate",
            "--family",
            spec["family"],
            "--n",
            spec["generator_n"],
            "--degree",
            spec["degree"],
            "--seed",
            spec["seed"],
        )
        if len(fixture["graph"]["nodes"]) != spec["n"]:
            raise ValueError("fixture size mismatch")
        fixture_path = output / "fixtures" / f"{index:02}.json"
        base.write(fixture_path, fixture)
        # Exact combinatorial scores except subset enumeration, explicitly
        # unavailable above eight nodes. No approximate expansion substituted.
        scored = invoke(
            args.binary, "score", fixture_path, "--subset-max-n", 8, "--with-id"
        )
        graph_id = scored["graph_digest"]
        if not scored["scores"]["connected"]:
            raise ValueError("disconnected fixture")
        request = {
            "version": 1,
            "graph": fixture["graph"],
            "routing_seeds": [0, 1, 42, 72555],
            "traffic_seeds": base.TRAFFIC_SEEDS,
            "flow_seeds": base.FLOW_SEEDS,
            "flow_counts": [1, 16],
            "include_construction": True,
        }
        path = output / "requests" / f"{graph_id}.json"
        base.write(path, request)  # Duplicate IDs are an error, not extra weight.
        request_hashes[path.name] = base.sha(path)
        panel.append(
            {
                "id": graph_id,
                "spec": spec,
                "fixture": fixture,
                "scores": scored["scores"],
            }
        )
        print(
            f"planned n={spec['n']} {spec['family']} d={spec['degree']} seed={spec['seed']}",
            flush=True,
        )
    base.write(output / "panel.json", panel)
    base.write(
        output / "plan.json",
        {
            "version": 1,
            "study": "allocation-scale-v1",
            "policy": "bounded-small-v1",
            "p": 2,
            "ell": 1,
            "cohort_description": "24 predeclared structured/generated fixtures at n=16,32,64; not an exhaustive or uniform graph population",
            "selection_sha256": base.sha(output / "selection.json"),
            "panel_sha256": base.sha(output / "panel.json"),
            "request_sha256": request_hashes,
            "source_sha256": base.source_identity(),
            "binary_sha256": base.sha(args.binary),
            "requested_observations": sum(
                len(
                    base.expected_keys(
                        json.loads((output / "requests" / name).read_text())
                    )
                )
                for name in request_hashes
            ),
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
                text=True,
                cwd=base.ROOT,
            ),
        },
    )


def summarize_graphs(records):
    names = [
        "load_ratio",
        "hop_ratio",
        "sampled_paths_ratio",
        "ecmp_h1",
        "ecmp_h2",
        "spf_single_h1",
        "spf_single_h2",
    ]
    good = [r for r in records if r["supported_graphs"]]
    return {
        "requested_graphs": len(records),
        "supported_graphs": len(good),
        "requested_pairs": sum(r["requested_pairs"] for r in records),
        "supported_pairs": sum(r["supported_pairs"] for r in records),
        **{name: base.mean(r[name] for r in good) for name in names},
    }


def analyze(args):
    output = args.output
    base.analyze(
        SimpleNamespace(output=output, result=args.result.with_suffix(".base.json"))
    )
    result = json.loads(args.result.with_suffix(".base.json").read_text())
    panel = {r["id"]: r for r in json.loads((output / "panel.json").read_text())}
    grouped = defaultdict(list)
    for r in result["graphs"]:
        spec = panel[r["graph_id"]]["spec"]
        family = spec["family"] + (
            f"-d{spec['degree']}" if spec["family"] == "regular" else ""
        )
        for cohort in [f"n={spec['n']}", family, f"n={spec['n']}/{family}"]:
            grouped[(cohort, r["traffic"], r["flow_ids"], r["scope"])].append(r)
    result["stratified_surfaces"] = [
        {
            "cohort": cohort,
            "traffic": traffic,
            "flow_ids": count,
            "scope": scope,
            **summarize_graphs(rs),
        }
        for (cohort, traffic, count, scope), rs in sorted(grouped.items())
    ]
    construction_rows, path_rows = [], []
    for graph_id in sorted(panel):
        request = json.loads((output / "requests" / f"{graph_id}.json").read_text())
        observations = base.rows(output / "observations" / f"{graph_id}.jsonl")
        lookup = base.validate(observations, request, graph_id)
        seen = {}
        for row in observations:
            t = row["treatment"]
            key = (t["routing"], t["h"], t["routing_seed"])
            diagnostic = {
                "construction": row.get("construction"),
                "error": row["error"],
                "forwarding_digest": row["forwarding_digest"],
            }
            if key in seen and seen[key] != diagnostic:
                raise ValueError("construction changed across traffic/hash seeds")
            seen[key] = diagnostic
            if row["metrics"] is not None and row.get("construction") is None:
                raise ValueError("missing requested construction metadata")
            if t["routing"] == "spraypoint" and row["metrics"]:
                levels = row["construction"]["achieved_levels"]
                if len(levels) != len(request["graph"]["nodes"]) or any(
                    l not in [0, 1] for l in levels
                ):
                    raise ValueError("invalid achieved levels")
        for (routing, h, seed), diagnostic in sorted(seen.items()):
            construction_rows.append(
                {
                    "graph_id": graph_id,
                    "routing": routing,
                    "h": h,
                    "routing_seed": seed,
                    **diagnostic,
                }
            )
        # Demand-sampled hop stretch against the matching shortest-path baseline;
        # not the mean of every permitted path's stretch.
        local = defaultdict(list)
        for row in observations:
            t = row["treatment"]
            if t["routing"] != "spraypoint" or not row["metrics"]:
                continue
            baseline = lookup[
                (
                    "spf_ecmp",
                    1,
                    t["routing_seed"],
                    t["traffic"],
                    t["traffic_seed"],
                    t["flow_seed"],
                    t["flow_ids"],
                )
            ]
            stretch = row["metrics"]["mean_hops"] / baseline["metrics"]["mean_hops"]
            if stretch < 1 - 1e-12:
                raise ValueError("sampled stretch below one")
            local[(t["h"], t["traffic"], t["flow_ids"])].append(stretch)
        for (h, traffic, count), values in sorted(local.items()):
            path_rows.append(
                {
                    "graph_id": graph_id,
                    "h": h,
                    "traffic": traffic,
                    "flow_ids": count,
                    "mean_hop_ratio_to_ecmp": base.mean(values),
                }
            )
    result["construction"] = construction_rows
    result["sampled_stretch"] = path_rows
    result["scale_analysis_sha256"] = base.sha(Path(__file__))
    base.write(args.result, result)
    for r in result["stratified_surfaces"]:
        if r["scope"] == "all" and r["cohort"] in ["n=16", "n=32", "n=64"]:
            print(json.dumps(r, sort_keys=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["plan", "run", "analyze"])
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--binary",
        type=Path,
        default=base.ROOT / "target/release/spraypoint-experiments",
    )
    parser.add_argument("--limit-graphs", type=int)
    parser.add_argument("--result", type=Path)
    args = parser.parse_args()
    args.binary = args.binary.resolve()
    if args.command == "plan":
        plan(args)
    elif args.command == "run":
        if not (args.output / "plan.json").exists():
            parser.error("run requires a previously planned directory")
        base.run(args)
    else:
        if args.result is None:
            parser.error("analyze requires --result PATH")
        analyze(args)
