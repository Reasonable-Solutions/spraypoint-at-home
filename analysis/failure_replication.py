"""Configurable graph/failure replication of the frozen failure-transfer semantics."""

import argparse
import hashlib
import json
import math
import re
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

import networkx as nx

import allocation_bound as lp
import allocation_replication as base
import failure_transfer as study
from joint_maximum_campaign import encoded, read, write

ROOT = base.ROOT
DEFAULT = Path(__file__).with_name("failure-replication-v1.json")


def validate_config(config):
    keys = {
        "version",
        "graphs",
        "routing_seed",
        "traffic_seed",
        "pair_seed",
        "size_seed",
        "hash_start",
        "independent_start",
        "independent_master",
        "draws_per_mode",
    }
    if set(config) != keys or config["version"] != 1 or not config["graphs"]:
        raise ValueError("invalid replication configuration")
    labels = set()
    for g in config["graphs"]:
        if set(g) != {"label", "family", "n", "degree", "seed", "failure_seed"}:
            raise ValueError("invalid graph configuration")
        if not re.fullmatch(r"[a-z][a-z0-9-]*", g["label"]) or g["label"] in labels:
            raise ValueError("invalid/duplicate graph label")
        labels.add(g["label"])
        if g["family"] not in ["regular", "bridged-regular"]:
            raise ValueError("replication v1 supports regular/bridged-regular")
        if any(
            type(g[k]) is not int or not 0 <= g[k] < 2**64
            for k in ["n", "degree", "seed", "failure_seed"]
        ):
            raise ValueError("invalid graph integer")
    if any(
        type(config[k]) is not int or not 0 <= config[k] < 2**64
        for k in keys - {"graphs", "version"}
    ):
        raise ValueError("invalid sampling/traffic integer")
    if not 1 <= config["draws_per_mode"] <= 128:
        raise ValueError("bounded replication supports 1..128 draws per mode")
    if any(
        config[k] + config["draws_per_mode"] > 2**64
        for k in ["hash_start", "independent_start"]
    ):
        raise ValueError("sampling overflow")


def sampling(config):
    n = config["draws_per_mode"]
    return [
        {
            "mode": "hash",
            "master_seed": 0,
            "seeds": list(range(config["hash_start"], config["hash_start"] + n)),
        },
        {
            "mode": "independent",
            "master_seed": config["independent_master"],
            "seeds": list(
                range(config["independent_start"], config["independent_start"] + n)
            ),
        },
    ]


def select(graph, seed):
    """Outcome-independent connected-failure strata, without duplicate targets."""
    g = study.network(graph)
    if not nx.is_connected(g):
        raise ValueError("source graph disconnected")
    edge_scores = nx.edge_betweenness_centrality(g, normalized=False)
    scores = {
        "edge": {
            e["id"]: edge_scores.get(
                (e["a"], e["b"]), edge_scores.get((e["b"], e["a"]))
            )
            for e in graph["edges"]
        },
        "node": nx.betweenness_centrality(g, normalized=False),
    }
    result, eligibility = [], {}
    for kind, field in [("edge", "edges"), ("node", "nodes")]:
        eligible, excluded = [], []
        for item in sorted(graph[field], key=lambda x: x["id"]):
            failed = g.copy()
            if kind == "edge":
                failed.remove_edge(item["a"], item["b"])
            else:
                failed.remove_node(item["id"])
            (eligible if len(failed) and nx.is_connected(failed) else excluded).append(
                item["id"]
            )
        if len(eligible) < 2:
            raise ValueError(
                f"need two distinct connected {kind} failures; do not substitute graph"
            )
        high = min(eligible, key=lambda i: (-round(scores[kind][i], 12), i))
        ranked = sorted(
            (i for i in eligible if i != high),
            key=lambda i: (
                hashlib.sha256(
                    b"spraypoint-failure-selection-v1\0" + encoded([seed, kind, i])
                ).digest(),
                i,
            ),
        )
        eligibility[kind] = {
            "eligible": eligible,
            "excluded_disconnecting": excluded,
            "betweenness": {str(i): scores[kind][i] for i in sorted(scores[kind])},
        }
        for rule, i in [("high", high), ("random", ranked[0])]:
            result.append({"failure": {"kind": kind, "id": i}, "selection_rule": rule})
    return {"selected": result, "eligibility": eligibility}


def invoke(binary, *args, value=None):
    return json.loads(
        subprocess.check_output(
            [str(binary), *map(str, args)],
            input=None if value is None else encoded(value),
        )
    )


def plan(args):
    config = read(args.config)
    validate_config(config)
    out = args.directory
    out.mkdir(parents=True, exist_ok=False)
    for folder in [
        "graphs",
        "sources",
        "requests",
        "observations",
        "fibs",
        "models",
        "solutions",
    ]:
        (out / folder).mkdir()
    # Protocol exists before graph generation, selection, or any routing outcomes.
    write(out / "protocol.json", config)
    schedule = sampling(config)
    selection = {
        "version": 1,
        "sampling": schedule,
        "failures": {},
        "semantics": "failure-transfer-v1 matched demands, fixed parameters, capacity-cost/peak-share decomposition, physical/permitted context LP; 4 flow IDs per pair, all-pairs/permutation, equal/elephant80, existing pair skew.",
        "selection": "Among connectivity-preserving failures: highest unweighted betweenness (12-decimal ties then ID), plus SHA256(seed,kind,ID)-ranked pseudorandom remaining target, separately for edge and node. Conditioned strata, not uniform arbitrary failures. Preserve excluded disconnecting IDs; no outcome-dependent replacement.",
        "questions": "Does relative permutation benefit survive? Does permitted/physical LP ratio worsen? Does expected relative improvement fail to become realized relative improvement or a realized win?",
        "aggregation": "Report each family/routing/h/matrix/size/failure-kind/selection-rule separately; equal weight per eligible graph. Construction support before/after separately; performance conditional on paired support. Within-graph draws are not graph replicates; no significance or universal tail claim.",
        "comparisons": "Relative improvement means failed/intact ratio of SprayPoint/ECMP <1; wins mean SprayPoint/ECMP <1. Use relative 1e-9 tolerance for analytic/LP comparisons and descriptive sampled means, no statistical tie guarantee.",
        "novelty": "Reject isomorphism within panel or with maximum-holdout-v1/realization-gap-v1 fixtures. Not a proof of novelty against every historical project graph. Prior grid/disconnection controls remain in failure-transfer-v1, not rerun or counted as replicas.",
        "maximum_pairs": len(config["graphs"]) * 4 * 16,
        "maximum_realizations": len(config["graphs"])
        * 4
        * 16
        * 2
        * 2
        * config["draws_per_mode"],
        "networkx": nx.__version__,
    }
    origins, known, seen = {}, {}, []
    for archive in ["maximum-holdout-v1", "realization-gap-v1"]:
        root = ROOT / "docs/sweeps" / archive
        previous = read(root / "plan.json")
        if previous["binary_sha256"] != base.sha(args.binary):
            raise ValueError("calculator binary changed")
        for path, sha in previous["source_sha256"].items():
            if (
                path.startswith("crates/") or path in ["Cargo.toml", "Cargo.lock"]
            ) and base.sha(ROOT / path) != sha:
                raise ValueError("calculator source changed")
        origins[str((root / "plan.json").relative_to(ROOT))] = base.sha(
            root / "plan.json"
        )
        for path in sorted((root / "requests").glob("*.json.gz")):
            value = read(path)
            g = value.get("case", value)["graph"]
            known.setdefault(encoded(g), study.network(g))
            origins[str(path.relative_to(ROOT))] = base.sha(path)
    pairs, local, requests = {}, {}, {}
    for spec in config["graphs"]:
        label = spec["label"]
        fixture = invoke(
            args.binary,
            "generate",
            "--family",
            spec["family"],
            "--n",
            spec["n"],
            "--degree",
            spec["degree"],
            "--seed",
            spec["seed"],
        )
        graph = fixture["graph"]
        g = study.network(graph)
        if len(g) != spec["n"] or not nx.is_connected(g):
            raise ValueError("unexpected generated graph")
        if any(nx.is_isomorphic(g, old) for old in [*known.values(), *seen]):
            raise ValueError(f"isomorphic graph {label}; stop, do not replace")
        seen.append(g)
        write(out / "graphs" / f"{label}.json", fixture)
        chosen = select(graph, spec["failure_seed"])
        selection["failures"][label] = chosen
        weighted = {
            "version": 1,
            "allocation": {
                "version": 1,
                "graph": graph,
                "routing_seeds": [config["routing_seed"]],
                "traffic_seeds": [config["traffic_seed"]],
                "flow_seeds": [config["hash_start"]],
                "flow_counts": [4],
                "include_construction": False,
            },
            "size_seeds": [config["size_seed"]],
            "pair_seeds": [config["pair_seed"]],
        }
        cases = {}
        for index in range(1, 32, 2):
            case = invoke(
                args.binary, "weighted-case", "/dev/stdin", index, value=weighted
            )
            if case["graph"] != graph:
                raise ValueError("case generator changed graph")
            matrix = (
                "all-pairs"
                if len({(f["src"], f["dst"]) for f in case["flows"]}) > len(g)
                else "permutation"
            )
            size = "equal" if (index // 2) % 2 == 0 else "elephant80"
            routing, h = case["routing"], case["params"]["h"]
            name = f"{label}-{routing}-h{h}-{matrix}-{size}"
            if name in cases:
                raise ValueError("duplicate treatment")
            cases[name] = case
            path = out / "sources" / f"{name}.json.gz"
            write(path, case)
            for failure in chosen["selected"]:
                f = failure["failure"]
                key = f"{name}-{f['kind']}{f['id']}"
                pairs[key] = {
                    "graph": label,
                    "family": spec["family"],
                    "routing": routing,
                    "h": h,
                    "matrix": matrix,
                    "size": size,
                    **failure,
                    "source": str(path.relative_to(out)),
                    "source_local": True,
                }
                for state, c in zip(["before", "after"], study.matched(case, f)):
                    p = out / "requests" / f"{key}-{state}.json.gz"
                    write(p, {"version": 1, "case": c, "sampling": schedule})
                    requests[str(p.relative_to(out))] = base.sha(p)
        expected = {
            f"{label}-{r}-h{h}-{m}-{s}"
            for r, h in base.ROUTES
            for m in ["all-pairs", "permutation"]
            for s in ["equal", "elephant80"]
        }
        if set(cases) != expected:
            raise ValueError("unexpected treatment schedule")
        # Size treatment must not change pair totals or flow identities.
        for name, c in cases.items():
            other = cases[name.replace("elephant80", "equal")]
            if lp.pair_demands(c) != lp.pair_demands(other) or [
                (f["src"], f["dst"], f["flow_id"]) for f in c["flows"]
            ] != [(f["src"], f["dst"], f["flow_id"]) for f in other["flows"]]:
                raise ValueError("flow-size matching differs")
        print(f"frozen {label}: {chosen['selected']}", flush=True)
    for folder in ["graphs", "sources"]:
        local.update(
            {
                str(p.relative_to(out)): base.sha(p)
                for p in sorted((out / folder).iterdir())
            }
        )
    local["protocol.json"] = base.sha(out / "protocol.json")
    write(out / "selection.json", selection)
    write(
        out / "plan.json",
        {
            "version": 1,
            "study": "failure-replication-v1",
            "pairs": pairs,
            "requests": requests,
            "origin_sha256": origins,
            "local_origin_sha256": local,
            "selection_sha256": base.sha(out / "selection.json"),
            "source_sha256": study.identity(),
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


def verify_selection(out):
    p = study.frozen(out)
    config, selection = read(out / "protocol.json"), read(out / "selection.json")
    validate_config(config)
    if selection["sampling"] != sampling(config):
        raise ValueError("sampling differs from protocol")
    expected = set()
    for spec in config["graphs"]:
        label = spec["label"]
        chosen = select(
            read(out / "graphs" / f"{label}.json")["graph"], spec["failure_seed"]
        )
        if selection["failures"][label] != chosen:
            raise ValueError("failure selection changed")
        for r, h in base.ROUTES:
            for matrix in ["all-pairs", "permutation"]:
                for size in ["equal", "elephant80"]:
                    for entry in chosen["selected"]:
                        f = entry["failure"]
                        key = f"{label}-{r}-h{h}-{matrix}-{size}-{f['kind']}{f['id']}"
                        expected.add(key)
                        row = p["pairs"][key]
                        if any(
                            row[k] != v
                            for k, v in {
                                "graph": label,
                                "family": spec["family"],
                                "routing": r,
                                "h": h,
                                "matrix": matrix,
                                "size": size,
                                **entry,
                            }.items()
                        ):
                            raise ValueError("pair metadata changed")
    if set(p["pairs"]) != expected:
        raise ValueError("pair coverage changed")


def below(a, b):
    return a < b and not math.isclose(a, b, rel_tol=1e-9, abs_tol=0)


def summarize(report):
    """One row per graph per stratum; no pseudo-replication by hashing or flows."""
    groups = defaultdict(list)
    for row in report["pairs"].values():
        key = (
            row["family"],
            row["routing"],
            row["h"],
            row["matrix"],
            row["size"],
            row["failure"]["kind"],
            row["selection_rule"],
        )
        groups[key].append(row)
    output = []
    for key, rows in sorted(groups.items()):
        if len({r["graph"] for r in rows}) != len(rows):
            raise ValueError("duplicate graph in summary stratum")
        paired = [r for r in rows if "transfer" in r]
        metrics = []
        for row in paired:
            a, b = row["after"], row["before"]
            x, y = a["relative_to_ecmp"], b["relative_to_ecmp"]
            metrics.append(
                {
                    "graph": row["graph"],
                    "expected_relative_transfer": x["expected_peak"]
                    / y["expected_peak"],
                    "hash_relative_transfer": x["realized_mean_peak"]["hash"]
                    / y["realized_mean_peak"]["hash"],
                    "reference_relative_transfer": x["realized_mean_peak"][
                        "independent"
                    ]
                    / y["realized_mean_peak"]["independent"],
                    "path_restriction_transfer": a["allocation_factors"][
                        "path_restriction"
                    ]
                    / b["allocation_factors"]["path_restriction"],
                    "physical_bound_transfer": a["physical_bound"]["optimum"]
                    / b["physical_bound"]["optimum"],
                    "expected_peak_transfer": row["transfer"]["expected_peak"],
                    "hash_peak_transfer": row["transfer"]["realized_mean_peak"]["hash"],
                    "expected_win_before": below(y["expected_peak"], 1),
                    "expected_win_after": below(x["expected_peak"], 1),
                    "hash_win_before": below(y["realized_mean_peak"]["hash"], 1),
                    "hash_win_after": below(x["realized_mean_peak"]["hash"], 1),
                    "expected_win_not_realized_after": below(x["expected_peak"], 1)
                    and not below(x["realized_mean_peak"]["hash"], 1),
                    "expected_relative_improvement_not_realized": below(
                        x["expected_peak"], y["expected_peak"]
                    )
                    and not below(
                        x["realized_mean_peak"]["hash"], y["realized_mean_peak"]["hash"]
                    ),
                    "path_restriction_worsened": below(
                        b["allocation_factors"]["path_restriction"],
                        a["allocation_factors"]["path_restriction"],
                    ),
                }
            )
        means, counts = {}, {}
        if metrics:
            for field, value in metrics[0].items():
                if type(value) is bool:
                    counts[field] = sum(m[field] for m in metrics)
                elif type(value) is float:
                    values = [m[field] for m in metrics]
                    means[field] = {
                        "mean": math.fsum(values) / len(values),
                        "min": min(values),
                        "max": max(values),
                    }
        output.append(
            {
                "family": key[0],
                "routing": key[1],
                "h": key[2],
                "matrix": key[3],
                "size": key[4],
                "failure_kind": key[5],
                "selection_rule": key[6],
                "graphs": len(rows),
                "paired_supported": len(paired),
                "support": {
                    s: dict(sorted(Counter(r[s]["status"] for r in rows).items()))
                    for s in ["before", "after"]
                },
                "means": means,
                "counts": counts,
                "per_graph": metrics,
            }
        )
    return {
        "version": 1,
        "state_counts": report["state_counts"],
        "models": report["models"],
        "realizations": report["realizations"],
        "strata": output,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["plan", "run", "check"])
    parser.add_argument("directory", type=Path)
    parser.add_argument("--config", type=Path, default=DEFAULT)
    parser.add_argument(
        "--binary", type=Path, default=ROOT / "target/release/spraypoint-experiments"
    )
    args = parser.parse_args()
    if args.command == "plan":
        plan(args)
        return
    verify_selection(args.directory)
    report = study.report(args, args.command == "run")
    summary = summarize(report)
    if args.command == "run":
        write(args.directory / "report.json.gz", report)
        write(args.directory / "summary.json", summary)
    else:
        if encoded(report) != encoded(
            read(args.directory / "report.json.gz")
        ) or encoded(summary) != encoded(read(args.directory / "summary.json")):
            raise ValueError("replication report replay differs")
        artifacts = {
            str(p.relative_to(args.directory)): base.sha(p)
            for p in sorted(args.directory.rglob("*"))
            if p.is_file() and p.name not in ["README.md", "verification.json"]
        }
        result = {
            "version": 1,
            "report_replay": "identical",
            "artifacts": artifacts,
            "state_counts": report["state_counts"],
            "models": report["models"],
        }
        path = args.directory / "verification.json"
        if path.exists():
            if read(path) != result:
                raise ValueError("verification manifest differs")
        else:
            write(path, result)
        print(
            json.dumps(
                {k: v for k, v in result.items() if k != "artifacts"}, sort_keys=True
            )
        )


if __name__ == "__main__":
    main()
