"""Family transfer with equal pair totals, equal/80%-elephant flows and fixed FIBs."""

import argparse
import json
import math
import subprocess
from collections import defaultdict
from pathlib import Path

import allocation_replication as base
import allocation_scale as scale
import edge_ensemble as ensemble
import ensemble_holdout as holdout


def specs():
    return [
        {"family": family, "n": n, "generator_n": size, "degree": degree, "seed": seed}
        for n in [16, 32]
        for family, size, degree, seed in [
            ("grid", 4, n // 4, 0),
            ("clos", n - 4, 4, 0),
            ("bridged-regular", n, 4, 104729),
            ("connected-random", n, 4, 104729),
        ]
    ]


def identity():
    return holdout.identity() | {
        "analysis/weighted_transfer.py": base.sha(Path(__file__))
    }


def plan(args):
    out = args.output
    out.mkdir(parents=True, exist_ok=False)
    for folder in ["requests", "observations", "fixtures"]:
        (out / folder).mkdir()
    base.write(
        out / "selection.json",
        {
            "version": 1,
            "specs": specs(),
            "flow_counts": [1, 4, 16],
            "size_models": ["equal", "elephant80"],
            "size_seeds": [12345, 67890],
            "hypotheses": [
                "degree-6 regular permutation advantage need not transfer to every topology family",
                "at 16 IDs an 80%-elephant keeps realization error higher than equal flows",
                "path counts alone cannot capture load changes caused by flow sizes",
            ],
            "scope": "families held out of the degree-6 decomposition; grid/Clos fixtures were previously in the exploratory scale panel, not globally untouched data",
            "demand": "fixed equal endpoint-pair totals and total offered demand n; one elephant has 80% of each pair's demand, remaining flows equally share 20%; count=1 is identical in both models",
        },
    )
    hashes, panel = {}, []
    for i, s in enumerate(specs()):
        fixture = scale.invoke(
            args.binary,
            "generate",
            "--family",
            s["family"],
            "--n",
            s["generator_n"],
            "--degree",
            s["degree"],
            "--seed",
            s["seed"],
        )
        path = out / "fixtures" / f"{i}.json"
        base.write(path, fixture)
        scored = scale.invoke(
            args.binary, "score", path, "--subset-max-n", 8, "--with-id"
        )
        if (
            not scored["scores"]["connected"]
            or len(fixture["graph"]["nodes"]) != s["n"]
        ):
            raise ValueError("bad physical graph")
        graph = scored["graph_digest"]
        request = {
            "version": 1,
            "size_seeds": [12345, 67890],
            "allocation": {
                "version": 1,
                "graph": fixture["graph"],
                "routing_seeds": [42, 72555],
                "traffic_seeds": [909, 910],
                "flow_seeds": base.FLOW_SEEDS,
                "flow_counts": [1, 4, 16],
                "include_construction": False,
            },
        }
        path = out / "requests" / f"{graph}.json"
        base.write(path, request)
        hashes[path.name] = base.sha(path)
        panel.append({"graph_id": graph, "spec": s, "scores": scored["scores"]})
    base.write(out / "panel.json", panel)
    base.write(
        out / "plan.json",
        {
            "version": 1,
            "study": "weighted-transfer-v1",
            "policy": "bounded-small-v1",
            "p": 2,
            "ell": 1,
            "h": [1, 2],
            "source_sha256": identity(),
            "binary_sha256": base.sha(args.binary),
            "selection_sha256": base.sha(out / "selection.json"),
            "panel_sha256": base.sha(out / "panel.json"),
            "request_sha256": hashes,
            "expected_observations": 6912,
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


def key(t):
    return (*[t["base"][k] for k in base.FIELDS], t["sizes"], t["size_seed"])


def expected_keys(request):
    return {
        (*k, sizes, seed)
        for k in base.expected_keys(request["allocation"])
        if k[3] != "hub"
        for sizes in ["equal", "elephant80"]
        for seed in (
            request["size_seeds"][:1] if sizes == "equal" else request["size_seeds"]
        )
    }


def validate(rows, request, graph):
    lookup, fibs, matrices, flows, expected, paths = (
        {},
        defaultdict(set),
        defaultdict(set),
        defaultdict(set),
        defaultdict(set),
        defaultdict(set),
    )
    n = len(request["allocation"]["graph"]["nodes"])
    for row in rows:
        k = key(row["treatment"])
        route, h, rs, traffic, ts, _fs, count, sizes, ss = k
        if k in lookup or row["graph_digest"] != graph:
            raise ValueError("duplicate case or wrong graph")
        lookup[k] = row
        fibs[(route, h, rs)].add(
            (row["forwarding_digest"], json.dumps(row["error"], sort_keys=True))
        )
        matrices[(traffic, ts)].add(row["pair_demand_digest"])
        flows[(traffic, ts, count, sizes, ss)].add(row["flow_digest"])
        expected[(route, h, rs, traffic, ts)].add(
            json.dumps(row["expected"], sort_keys=True)
        )
        a = row["actual"]
        if a is None:
            if (
                route != "spraypoint"
                or not row["error"]
                or row["expected"] is not None
                or row["forwarding_digest"] is not None
            ):
                raise ValueError("invalid unsupported classification")
        else:
            if (
                row["error"] is not None
                or not row["forwarding_digest"]
                or row["expected"] is None
            ):
                raise ValueError("invalid success classification")
            if (
                a["offered_demand"] != a["delivered_demand"]
                or base.number(a["offered_demand"]) != n
            ):
                raise ValueError("demand or delivery mismatch")
            if not math.isclose(
                a["total_link_demand"] / n,
                a["demand_weighted_mean_hops"],
                rel_tol=1e-10,
            ):
                raise ValueError("weighted hops mismatch")
            if any(
                not math.isfinite(v) or v <= 0
                for v in [
                    base.number(a["peak_utilization"]),
                    a["total_link_demand"],
                    row["expected"]["peak_expected_utilization"],
                ]
            ):
                raise ValueError("nonpositive/nonfinite metric")
            paths[k[:7]].add(a["mean_sampled_paths"])
        effective = (
            count if sizes == "equal" or count == 1 else 1 / (0.64 + 0.04 / (count - 1))
        )
        if not math.isclose(row["effective_flows_per_pair"], effective, rel_tol=1e-10):
            raise ValueError("effective flow count mismatch")
    if set(lookup) != expected_keys(request):
        raise ValueError("incomplete schedule")
    if any(
        len(v) != 1
        for collection in [fibs, matrices, flows, expected, paths]
        for v in collection.values()
    ):
        raise ValueError("fixed FIB/pair-demand/path invariant changed")
    for k, row in lookup.items():
        if k[6] == 1:
            equal = lookup[(*k[:7], "equal", request["size_seeds"][0])]
            if (
                row["flow_digest"] != equal["flow_digest"]
                or row["actual"] != equal["actual"]
            ):
                raise ValueError("one-flow degeneracy violated")
    return lookup


def verified(out):
    p = json.loads((out / "plan.json").read_text())
    for name in ["selection", "panel"]:
        if base.sha(out / f"{name}.json") != p[f"{name}_sha256"]:
            raise ValueError("plan input changed")
    for name, digest in p["request_sha256"].items():
        if base.sha(out / "requests" / name) != digest:
            raise ValueError("request changed")
    return p


def run(args):
    p = verified(args.output)
    if p["source_sha256"] != identity() or p["binary_sha256"] != base.sha(args.binary):
        raise ValueError("implementation changed; use a fresh directory")
    for name in sorted(p["request_sha256"]):
        request = args.output / "requests" / name
        path = args.output / "observations" / f"{request.stem}.jsonl"
        marker = path.with_suffix(".done.json")
        if marker.exists():
            if base.sha(path) != json.loads(marker.read_text())["sha256"]:
                raise ValueError("checkpoint changed")
            continue
        with path.open("xb") as stream:
            subprocess.run(
                [str(args.binary), "weighted-allocation", str(request)],
                stdout=stream,
                check=True,
            )
        rows = base.rows(path)
        validate(rows, json.loads(request.read_text()), request.stem)
        base.write(marker, {"sha256": base.sha(path), "rows": len(rows)})
        print(f"completed {request.stem[:12]}: {len(rows)} rows", flush=True)


def compare(a, b):
    return (
        ensemble.decomposition(
            a["expected"],
            b["expected"],
            base.number(a["actual"]["peak_utilization"]),
            base.number(b["actual"]["peak_utilization"]),
        )
        if a["actual"]
        else None
    )


def balanced(rows):
    good = defaultdict(list)
    for graph, v in rows:
        if v is not None:
            good[graph].append(v)
    return {
        "requested_pairs": len(rows),
        "supported_pairs": sum(map(len, good.values())),
        "mean": base.mean(base.mean(vs) for vs in good.values()),
    }


def analyze(args):
    p = verified(args.output)
    groups, contrasts, hashes = defaultdict(list), defaultdict(list), {}
    total, supported = 0, 0
    for item in json.loads((args.output / "panel.json").read_text()):
        graph = item["graph_id"]
        family = item["spec"]["family"]
        req = json.loads((args.output / "requests" / f"{graph}.json").read_text())
        path = args.output / "observations" / f"{graph}.jsonl"
        digest = base.sha(path)
        if digest != json.loads(path.with_suffix(".done.json").read_text())["sha256"]:
            raise ValueError("checkpoint changed")
        hashes[path.name] = digest
        rows = validate(base.rows(path), req, graph)
        total += len(rows)
        supported += sum(r["actual"] is not None for r in rows.values())
        for k, a in rows.items():
            route, h, _rs, traffic, _ts, _fs, count, sizes, _ss = k
            if route != "spraypoint":
                continue
            for baseline in ["spf_ecmp", "spf_single"]:
                b = rows[(baseline, 1, *k[2:])]
                values = compare(a, b)
                for cohort in ["all", family, graph]:
                    groups[(cohort, h, baseline, traffic, count, sizes)].append(
                        (graph, values)
                    )
                if sizes == "elephant80":
                    ae = rows[(*k[:7], "equal", req["size_seeds"][0])]
                    be = rows[(baseline, 1, *k[2:7], "equal", req["size_seeds"][0])]
                    equal = compare(ae, be)
                    metrics = (
                        None
                        if values is None
                        else {
                            "peak_ratio_multiplier": values["actual_peak_ratio"]
                            / equal["actual_peak_ratio"],
                            "model_error_change": holdout.prediction(values)[
                                "absolute_log_error"
                            ]
                            - holdout.prediction(equal)["absolute_log_error"],
                            "spray_peak_multiplier": base.number(
                                a["actual"]["peak_utilization"]
                            )
                            / base.number(ae["actual"]["peak_utilization"]),
                            "baseline_peak_multiplier": base.number(
                                b["actual"]["peak_utilization"]
                            )
                            / base.number(be["actual"]["peak_utilization"]),
                        }
                    )
                    for cohort in ["all", family, graph]:
                        for metric in [
                            "peak_ratio_multiplier",
                            "model_error_change",
                            "spray_peak_multiplier",
                            "baseline_peak_multiplier",
                        ]:
                            contrasts[
                                (cohort, h, baseline, traffic, count, metric)
                            ].append(
                                (graph, None if metrics is None else metrics[metric])
                            )
    if total != p["expected_observations"]:
        raise ValueError("incomplete campaign")
    report = {
        "version": 1,
        "plan_sha256": base.sha(args.output / "plan.json"),
        "analysis_sha256": base.sha(Path(__file__)),
        "observations": total,
        "supported_observations": supported,
        "observation_sha256": hashes,
        "summaries": [
            dict(zip(["cohort", "h", "baseline", "traffic", "flow_ids", "sizes"], k))
            | holdout.summary(v)
            for k, v in sorted(groups.items())
        ],
        "paired_size_contrasts": [
            dict(zip(["cohort", "h", "baseline", "traffic", "flow_ids", "metric"], k))
            | balanced(v)
            for k, v in sorted(contrasts.items())
        ],
    }
    base.write(args.result, report)
    for r in report["summaries"]:
        if (
            r["cohort"]
            in ["all", "grid", "clos", "bridged-regular", "connected-random"]
            and r["h"] == 2
            and r["baseline"] == "spf_ecmp"
            and r["flow_ids"] == 16
        ):
            print(
                json.dumps(
                    {
                        k: r[k]
                        for k in [
                            "cohort",
                            "traffic",
                            "sizes",
                            "supported_cases",
                            "requested_cases",
                            "expected_peak_ratio",
                            "actual_peak_ratio",
                            "absolute_log_error",
                        ]
                    },
                    sort_keys=True,
                )
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["plan", "run", "analyze"])
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--binary",
        type=Path,
        default=base.ROOT / "target/release/spraypoint-experiments",
    )
    parser.add_argument("--result", type=Path)
    args = parser.parse_args()
    args.binary = args.binary.resolve()
    if args.command == "analyze" and args.result is None:
        parser.error("analyze requires --result")
    {"plan": plan, "run": run, "analyze": analyze}[args.command](args)
