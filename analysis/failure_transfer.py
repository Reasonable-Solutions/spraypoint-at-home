"""Frozen matched-demand failure study; Rust owns every routing/flow decision.

plan -> run -> check. Check rebuilds summaries and LP models/certificates from
archived inputs, without rerouting traffic or resolving LPs. No live networking.
"""

import argparse
import copy
import gzip
import json
import math
import subprocess
from collections import Counter
from fractions import Fraction
from pathlib import Path

import networkx as nx

import allocation_bound as lp
import allocation_replication as base
import realization_gap
from allocation_oracle import fib_bytes, fib_digest
from joint_maximum_campaign import encoded, read, write

ROOT = base.ROOT
SCHEDULE = [
    {"mode": "hash", "master_seed": 0, "seeds": list(range(9200000, 9200128))},
    {
        "mode": "independent",
        "master_seed": 930001,
        "seeds": list(range(9400000, 9400128)),
    },
]
PANEL = [
    ("regular-a", "maximum-holdout-v1"),
    ("grid20", "maximum-holdout-v1"),
    ("bridge32", "realization-gap-v1"),
]


def identity():
    return base.source_identity() | {
        f"analysis/{name}.py": base.sha(ROOT / "analysis" / f"{name}.py")
        for name in [
            "failure_transfer",
            "test_failure_transfer",
            "allocation_bound",
            "allocation_oracle",
            "realization_gap",
            "joint_maximum_campaign",
            "failure_replication",
            "test_failure_replication",
            "failure_routing_seeds",
            "test_failure_routing_seeds",
        ]
    }


def network(graph):
    g = nx.Graph()
    g.add_nodes_from(n["id"] for n in graph["nodes"])
    for e in graph["edges"]:
        if not e["up"] or e["capacity"] <= 0 or g.has_edge(e["a"], e["b"]):
            raise ValueError("study requires positive-capacity intact simple graph")
        if e["a"] == e["b"] or e["a"] not in g or e["b"] not in g:
            raise ValueError("invalid edge")
        g.add_edge(e["a"], e["b"], id=e["id"])
    if any(not n["up"] for n in graph["nodes"]) or len(g) != len(graph["nodes"]):
        raise ValueError("invalid node")
    if len({e["id"] for e in graph["edges"]}) != len(graph["edges"]):
        raise ValueError("duplicate edge ID")
    return g


def select_failures(graph):
    """Highest unweighted betweenness; 12-decimal tie buckets, then stable ID."""
    g = network(graph)
    if not nx.is_connected(g):
        raise ValueError("source must be connected")
    edges = nx.edge_betweenness_centrality(g, normalized=False)
    nodes = nx.betweenness_centrality(g, normalized=False)
    edge = min(
        graph["edges"],
        key=lambda e: (
            -round(edges.get((e["a"], e["b"]), edges.get((e["b"], e["a"]))), 12),
            e["id"],
        ),
    )
    node = min(nodes, key=lambda n: (-round(nodes[n], 12), n))
    return [{"kind": "edge", "id": edge["id"]}, {"kind": "node", "id": node}]


def matched(case, failure):
    """Materialize surviving graph, keeping node/edge IDs and original demand."""
    network(case["graph"])
    if case["failures"]:
        raise ValueError("source already has failures")
    kind, target = failure["kind"], failure["id"]
    field = {"edge": "edges", "node": "nodes"}.get(kind)
    if field is None or target not in {x["id"] for x in case["graph"][field]}:
        raise ValueError("unknown failure target")
    before = copy.deepcopy(case)
    if kind == "node":
        before["endpoints"] = [n for n in before["endpoints"] if n != target]
        before["flows"] = [
            f for f in before["flows"] if target not in (f["src"], f["dst"])
        ]
    after = copy.deepcopy(before)
    after["graph"]["edges"] = [
        e
        for e in after["graph"]["edges"]
        if not (
            (kind == "edge" and e["id"] == target)
            or (kind == "node" and target in (e["a"], e["b"]))
        )
    ]
    if kind == "node":
        after["graph"]["nodes"] = [
            n for n in after["graph"]["nodes"] if n["id"] != target
        ]
    return before, after


def physical(case):
    g = network(case["graph"])
    components = sorted(sorted(c) for c in nx.connected_components(g))
    distances = dict(nx.all_pairs_shortest_path_length(g))
    unreachable = [f for f in case["flows"] if f["dst"] not in distances[f["src"]]]
    raw = sum(f["demand"] for f in case["flows"])
    unreachable_raw = sum(f["demand"] for f in unreachable)
    hop_work = sum(
        f["demand"] * distances[f["src"]][f["dst"]]
        for f in case["flows"]
        if f["dst"] in distances[f["src"]]
    )
    return {
        "n": len(g),
        "m": g.number_of_edges(),
        "components": components,
        "connected": len(components) == 1,
        "diameter": nx.diameter(g) if len(components) == 1 else None,
        "edge_connectivity": nx.edge_connectivity(g),
        "offered_raw": raw,
        "unreachable_raw": unreachable_raw,
        "unreachable_flow_ids": [f["flow_id"] for f in unreachable],
        "reachable_demand_mean_shortest_hops": hop_work / (raw - unreachable_raw)
        if raw > unreachable_raw
        else None,
    }


def profile(header, samples):
    edges = header["edges"]
    total = math.fsum(e["mean"] for e in edges)
    peak = max(e["mean"] for e in edges)
    scale = Fraction(**header["demand_scale"])
    offered = float(scale * header["offered_raw"])
    if total <= 0 or offered <= 0:
        raise ValueError("empty traffic profile")
    modes = {}
    for mode in ["hash", "independent"]:
        rows = [s for s in samples if s["mode"] == mode]
        peaks = [
            float(
                scale
                * max(Fraction(v, e["capacity"]) for v, e in zip(s["loads"], edges))
            )
            for s in rows
        ]
        modes[mode] = {"count": len(rows), "mean_peak": math.fsum(peaks) / len(peaks)}
    return {
        "expected_peak": peak,
        "capacity_cost": total,
        "peak_share": peak / total,
        "peak_to_mean": peak * len(edges) / total,
        "directions": len(edges),
        "expected_mean_hops": math.fsum(e["mean"] * e["capacity"] for e in edges)
        / offered,
        "modes": modes,
    }


def ratios(numerator, denominator):
    a, b = numerator, denominator
    cost = a["capacity_cost"] / b["capacity_cost"]
    concentration = a["peak_share"] / b["peak_share"]
    expected = a["expected_peak"] / b["expected_peak"]
    if not math.isclose(cost * concentration, expected, rel_tol=1e-12):
        raise ValueError("cost/concentration identity")
    return {
        "capacity_cost": cost,
        "peak_share": concentration,
        "expected_peak": expected,
        "direction_count_factor": b["directions"] / a["directions"],
        "peak_to_mean": a["peak_to_mean"] / b["peak_to_mean"],
        "realized_mean_peak": {
            m: a["modes"][m]["mean_peak"] / b["modes"][m]["mean_peak"]
            for m in a["modes"]
        },
    }


def call(binary, command, value):
    return subprocess.check_output(
        [str(binary), command, "/dev/stdin"], input=encoded(value)
    )


def plan(args):
    out = args.directory
    out.mkdir(parents=True, exist_ok=False)
    for folder in ["requests", "observations", "fibs", "models", "solutions"]:
        (out / folder).mkdir()
    selection = {
        "version": 1,
        "panel": PANEL,
        "sampling": SCHEDULE,
        "failure_rule": "Maximum unweighted undirected edge/node betweenness, rounded to 12 decimals for ties, then minimum stable ID. Select from physical graph only.",
        "matching": "Node failure removes flows at failed host from BOTH states; surviving flow IDs, sizes and demand_scale unchanged. Failed host prefix also absent from both FIB calculations; intact node can still transit traffic.",
        "failure_semantics": "Materialized surviving graphs, no transient convergence model. Keep disconnected states as explicit physical outcomes, no conditional routing of remaining components in v1. Never replace unsupported construction.",
        "metrics": "Expected capacity cost=sum directional expected utilization; peak share=peak/sum; peak=cost*share even when edge count changes. Also report peak/mean, expected hops, physical shortest hops/connectivity, mean realized peak (128 draws per mode), physical/permitted fractional min-max LP bounds.",
        "restoration": "Recompute original matched intact case after each failed case and require byte-identical zero-traffic calculation. This is calculator restoration, not dataplane reconciliation or timing.",
        "scope": "Three previously inspected fixtures, one structurally selected edge and node each; four fixed routing configurations, two matrices and equal/elephant flows. Descriptive panel, not random failure prevalence or tail calibration. Fixed parameters and existing routing seeds; no tuning.",
        "maximum_state_rows": 192,
        "maximum_realizations": 49152,
        "networkx": nx.__version__,
        "failures": {},
    }
    pairs, inputs, requests = {}, {}, {}
    for label, archive in PANEL:
        source = ROOT / "docs/sweeps" / archive
        original = read(source / "plan.json")
        if original["binary_sha256"] != base.sha(args.binary):
            raise ValueError("binary differs from source campaign")
        for p, sha in original["source_sha256"].items():
            if (
                p.startswith("crates/") or p in ["Cargo.toml", "Cargo.lock"]
            ) and base.sha(ROOT / p) != sha:
                raise ValueError(f"calculator changed: {p}")
        inputs[str((source / "plan.json").relative_to(ROOT))] = base.sha(
            source / "plan.json"
        )
        for routing, h in base.ROUTES:
            for matrix in ["all-pairs", "permutation"]:
                for size in ["equal", "elephant80"]:
                    name = f"{label}-{routing}-h{h}-{matrix}-{size}"
                    path = source / "requests" / f"{name}.json.gz"
                    raw = read(path)
                    case = raw["case"] if "case" in raw else raw
                    inputs[str(path.relative_to(ROOT))] = base.sha(path)
                    failures = select_failures(case["graph"])
                    if selection["failures"].setdefault(label, failures) != failures:
                        raise ValueError("physical fixtures disagree")
                    for failure in failures:
                        key = f"{name}-{failure['kind']}{failure['id']}"
                        pairs[key] = {
                            "graph": label,
                            "routing": routing,
                            "h": h,
                            "matrix": matrix,
                            "size": size,
                            "failure": failure,
                            "source": str(path.relative_to(ROOT)),
                        }
                        for state, c in zip(
                            ["before", "after"], matched(case, failure)
                        ):
                            request = {"version": 1, "case": c, "sampling": SCHEDULE}
                            p = out / "requests" / f"{key}-{state}.json.gz"
                            write(p, request)
                            requests[str(p.relative_to(out))] = base.sha(p)
    write(out / "selection.json", selection)
    write(
        out / "plan.json",
        {
            "version": 1,
            "study": "failure-transfer-v1",
            "pairs": pairs,
            "requests": requests,
            "origin_sha256": inputs,
            "selection_sha256": base.sha(out / "selection.json"),
            "source_sha256": identity(),
            "binary_sha256": base.sha(args.binary),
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
            ),
        },
    )


def frozen(out):
    p = read(out / "plan.json")
    if base.sha(out / "selection.json") != p["selection_sha256"]:
        raise ValueError("selection changed")
    for name, sha in p["requests"].items():
        if base.sha(out / name) != sha:
            raise ValueError(f"request changed: {name}")
    for name, sha in p["origin_sha256"].items():
        if base.sha(ROOT / name) != sha:
            raise ValueError(f"source fixture changed: {name}")
    for name, sha in p.get("local_origin_sha256", {}).items():
        if base.sha(out / name) != sha:
            raise ValueError(f"local source fixture changed: {name}")
    sampling = read(out / "selection.json")["sampling"]
    for key, spec in p["pairs"].items():
        original = read((out if spec.get("source_local") else ROOT) / spec["source"])
        original = original.get("case", original)
        for state, case in zip(["before", "after"], matched(original, spec["failure"])):
            if read(out / "requests" / f"{key}-{state}.json.gz") != {
                "version": 1,
                "case": case,
                "sampling": sampling,
            }:
                raise ValueError("matched-demand transform changed")
    return p


def zero(case):
    return case | {"flows": [], "demand_scale": {"numerator": 0, "denominator": 1}}


def model_result(out, case, fib, run):
    model = lp.build_model(case["graph"], lp.pair_demands(case), fib)
    md = lp.digest(model)
    mp, sp = out / "models" / f"{md}.json.gz", out / "solutions" / f"{md}.json.gz"
    if run and not mp.exists():
        write(mp, model)
    if read(mp) != json.loads(encoded(model)):
        raise ValueError("model changed")
    if run and not sp.exists():
        write(sp, lp.solve(model))
    solution = read(sp)
    checks = lp.certificate_checks(model, solution["certificate"])
    if solution["model_sha256"] != md or solution["checks"] != checks:
        raise ValueError("certificate changed")
    return {"model": md, "optimum": checks["primal_utilization"]}


def state_result(out, key, state, run, binary):
    request = read(out / "requests" / f"{key}-{state}.json.gz")
    case = request["case"]
    result = {"physical": physical(case)}
    if not result["physical"]["connected"]:
        return result | {"status": "physical_disconnected"}
    result["physical_bound"] = model_result(out, case, None, run)
    path = out / "observations" / f"{key}-{state}.json.gz"
    if run and not path.exists():
        rows = [
            json.loads(line)
            for line in call(binary, "realization", request).splitlines()
        ]
        realization_gap.validate(rows, request)
        write(path, rows)
    header, samples = realization_gap.validate(read(path), request)
    result["header"] = {k: v for k, v in header.items() if k != "edges"}
    if header["error"] is not None:
        if (
            case["routing"] != "spraypoint"
            or header["error"].get("kind") != "unsupported"
        ):
            raise ValueError(f"unexpected calculator failure: {header['error']}")
        return result | {"status": "construction_unsupported"}
    fd = header["forwarding_digest"]
    path = out / "fibs" / f"{fd}.json.gz"
    if run and not path.exists():
        fib = json.loads(call(binary, "replay", zero(case)))["calculation"]["Ok"][
            "forwarding"
        ]
        if fib_digest(fib) != fd:
            raise ValueError("realization/calculator FIB mismatch")
        with path.open("xb") as stream:
            stream.write(gzip.compress(fib_bytes(fib), mtime=0))
    fib = read(path)
    if fib_digest(fib) != fd:
        raise ValueError("archived FIB digest mismatch")
    result["permitted_bound"] = model_result(out, case, fib, run)
    result["profile"] = profile(header, samples)
    physical_opt = result["physical_bound"]["optimum"]
    permitted_opt = result["permitted_bound"]["optimum"]
    peak = result["profile"]["expected_peak"]
    if physical_opt > permitted_opt + 1e-8 or permitted_opt > peak + 1e-8:
        raise ValueError("allocation bound ordering")
    result["allocation_factors"] = {
        "path_restriction": permitted_opt / physical_opt,
        "expected_allocation": peak / permitted_opt,
        "realization": {
            m: r["mean_peak"] / peak for m, r in result["profile"]["modes"].items()
        },
    }
    return result | {"status": "supported"}


def report(args, run, inherited=None):
    out = args.directory
    p = frozen(out)
    if run and (
        p["source_sha256"] != identity() or p["binary_sha256"] != base.sha(args.binary)
    ):
        raise ValueError("implementation changed after freeze")
    pairs = {}
    for key, spec in sorted(p["pairs"].items()):
        before = read(out / "requests" / f"{key}-before.json.gz")["case"]
        restore_path = out / "observations" / f"{key}-restoration.json.gz"
        # Save both calculations: byte equality is checked before canonical archival.
        initial = (
            call(args.binary, "replay", zero(before))
            if run and not restore_path.exists()
            else None
        )
        states = {
            s: state_result(out, key, s, run, args.binary) for s in ["before", "after"]
        }
        if initial is not None:
            restored = call(args.binary, "replay", zero(before))
            if initial != restored:
                raise ValueError("restored calculation differs")
            write(
                restore_path,
                {"initial": json.loads(initial), "restored": json.loads(restored)},
            )
        restored = read(restore_path)
        if restored["initial"] != restored["restored"]:
            raise ValueError("restoration archive differs")
        calculation = restored["initial"]["calculation"]
        if states["before"]["status"] == "supported":
            # Sorted artifact encoding loses struct order; compare structure here.
            fd = states["before"]["header"]["forwarding_digest"]
            if calculation["Ok"]["forwarding"] != read(out / "fibs" / f"{fd}.json.gz"):
                raise ValueError("restoration FIB disagrees with observation")
        elif calculation.get("Err") != states["before"]["header"]["error"]:
            raise ValueError("restoration construction error disagrees")
        pairs[key] = spec | states | {"calculator_restoration_matches": True}
        if all(s["status"] == "supported" for s in states.values()):
            pairs[key]["transfer"] = ratios(
                states["after"]["profile"], states["before"]["profile"]
            )
        if run:
            print(
                key,
                states["before"]["status"],
                "->",
                states["after"]["status"],
                flush=True,
            )
    baselines = (inherited or {}) | pairs
    for key, row in pairs.items():
        baseline_key = row.get(
            "baseline_key",
            key.replace(f"-{row['routing']}-h{row['h']}-", "-spf_ecmp-h1-"),
        )
        for state in ["before", "after"]:
            a, b = row[state], baselines[baseline_key][state]
            if a["status"] == b["status"] == "supported":
                a["relative_to_ecmp"] = ratios(a["profile"], b["profile"])
    return {
        "version": 1,
        "pairs": pairs,
        "state_counts": {
            state: dict(
                sorted(Counter(r[state]["status"] for r in pairs.values()).items())
            )
            for state in ["before", "after"]
        },
        "models": len(list((out / "models").glob("*.gz"))),
        "realizations": sum(
            sum(m["count"] for m in r[s].get("profile", {}).get("modes", {}).values())
            for r in pairs.values()
            for s in ["before", "after"]
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["plan", "run", "check"])
    parser.add_argument("directory", type=Path)
    parser.add_argument(
        "--binary", type=Path, default=ROOT / "target/release/spraypoint-experiments"
    )
    args = parser.parse_args()
    if args.command == "plan":
        plan(args)
    elif args.command == "run":
        write(args.directory / "report.json", report(args, True))
    else:
        result = report(args, False)
        if encoded(result) != encoded(read(args.directory / "report.json")):
            raise ValueError("report replay differs")
        artifacts = {
            str(p.relative_to(args.directory)): base.sha(p)
            for p in sorted(args.directory.rglob("*"))
            if p.is_file() and p.name not in ["README.md", "verification.json"]
        }
        verified = {
            "version": 1,
            "report_replay": "identical",
            "artifacts": artifacts,
            "state_counts": result["state_counts"],
            "models": result["models"],
        }
        path = args.directory / "verification.json"
        if path.exists():
            if read(path) != verified:
                raise ValueError("artifact manifest changed")
        else:
            write(path, verified)
        print(
            json.dumps(
                {k: v for k, v in verified.items() if k != "artifacts"}, sort_keys=True
            )
        )


if __name__ == "__main__":
    main()
