"""Frozen deep-panel diagnostic of actual hashing versus joint ideal choices."""

import argparse
import gzip
import hashlib
import json
import math
import subprocess
from collections import Counter
from pathlib import Path

import allocation_replication as base

GRAPHS = [
    ("routing-variance-v1", "fe5a5cbf", "grid16"),
    ("routing-variance-v1", "ef1db65c", "irregular16"),
    ("routing-variance-v1", "29c2f878", "bridge32"),
    ("ensemble-holdout-v1", "56720461", "regular16"),
]
SAMPLING = [
    {"mode": "hash", "master_seed": 0, "seeds": list(range(2000000, 2000512))},
    {"mode": "independent", "master_seed": 424242, "seeds": list(range(512))},
]


def identity():
    return base.source_identity() | {
        "analysis/realization_gap.py": base.sha(Path(__file__))
    }


def read(p):
    return json.loads(p.read_text())


def plan(args):
    p = args.directory
    p.mkdir(parents=True, exist_ok=False)
    for name in ["requests", "weighted", "observations"]:
        (p / name).mkdir()
    selection = {
        "version": 1,
        "study": "realization-gap-v1",
        "graphs": GRAPHS,
        "sampling": SAMPLING,
        "flow_ids": 4,
        "pair_seed": 11001,
        "routing_seed": 42,
        "matrix_seed": 909,
        "size_seed": 12345,
        "policy": "bounded-small-v1",
        "p": 2,
        "ell": 1,
        "hypotheses": [
            "hash edge moments may differ from ideal",
            "maximum-taking and near-tied edges may explain residual even when moments agree",
        ],
        "near_thresholds": [0.99, 0.95, 0.9],
        "ranks": [2, 4, 8],
        "quantiles": "nearest-rank median/p95",
        "covariance": "eight highest-expected edges, unbiased sample denominator n-1",
        "ties": "actual exact integer/capacity cross-products; expected exact floating point with additional rel1e-12 sensitivity",
        "inference": "diagnostic selected cases, inspected pair seed; no fitting, holdout claim, sample expansion or replacement",
    }
    base.write(p / "selection.json", selection)
    inputs, requests = {}, {}
    for origin, prefix, family in GRAPHS:
        path = base.ROOT / "docs/sweeps" / origin / "requests.json"
        source = read(path)
        graph, r = next((g, r) for g, r in source.items() if g.startswith(prefix))
        inputs[str(path.relative_to(base.ROOT))] = base.sha(path)
        if "allocation" not in r:
            r = {"version": 1, "allocation": r, "size_seeds": [12345]}
        r.update(
            size_seeds=[12345],
            pair_seeds=[11001],
            edge_local=False,
            routing_variance=False,
        )
        r["allocation"].update(
            routing_seeds=[42],
            traffic_seeds=[909],
            flow_seeds=[2000000],
            flow_counts=[4],
            include_construction=False,
        )
        wp = p / "weighted" / f"{graph}.json"
        base.write(wp, r)
        # weighted schedule: four strategies x two matrices x two sizes x two
        # pair treatments. Odd indices select the explicitly skewed treatment.
        for index in range(1, 32, 2):
            case = json.loads(
                subprocess.check_output(
                    [str(args.binary), "weighted-case", str(wp), str(index)]
                )
            )
            routing = case["routing"]
            if case["graph"] != r["allocation"]["graph"]:
                raise ValueError("physical graph changed")
            h = case["params"]["h"]
            traffic = (
                "all-pairs"
                if len({(f["src"], f["dst"]) for f in case["flows"]})
                > len(case["graph"]["nodes"])
                else "permutation"
            )
            sizes = "equal" if (index // 2) % 2 == 0 else "elephant80"
            name = f"{family}-{routing}-h{h}-{traffic}-{sizes}"
            rp = p / "requests" / f"{name}.json"
            if rp.exists():
                raise ValueError("duplicate case name")
            base.write(rp, {"version": 1, "case": case, "sampling": SAMPLING})
            requests[rp.name] = {
                "sha256": base.sha(rp),
                "graph": graph,
                "family": family,
                "routing": routing,
                "h": h,
                "traffic": traffic,
                "sizes": sizes,
            }
    if len(requests) != 64:
        raise ValueError("unexpected schedule")
    base.write(
        p / "plan.json",
        {
            "version": 1,
            "source_sha256": identity(),
            "binary_sha256": base.sha(args.binary),
            "selection_sha256": base.sha(p / "selection.json"),
            "origin_sha256": inputs,
            "requests": requests,
            "requested_cases": 64,
            "requested_realizations": 65536,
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


def validate(rows, request):
    header, *samples = rows
    if header["kind"] != "header":
        raise ValueError("missing header")
    c = request["case"]
    if header["offered_raw"] != sum(f["demand"] for f in c["flows"]):
        raise ValueError("offered demand")
    if header["error"] is not None:
        if samples or header["forwarding_digest"] is not None:
            raise ValueError("invented unsupported samples")
        return header, samples
    edges = header["edges"]
    physical = {
        (e["id"], a, b): e["capacity"]
        for e in c["graph"]["edges"]
        for a, b in [(e["a"], e["b"]), (e["b"], e["a"])]
    }
    if {(e["link"], e["from"], e["to"]): e["capacity"] for e in edges} != physical:
        raise ValueError("edge identity or capacity mismatch")
    if any(
        not math.isfinite(e[k]) or e[k] < 0 for e in edges for k in ["mean", "variance"]
    ):
        raise ValueError("invalid analytic moment")
    if len(edges) != 2 * len(c["graph"]["edges"]):
        raise ValueError("missing edge directions")
    if [(e["link"], e["from"], e["to"]) for e in edges] != sorted(
        (e["link"], e["from"], e["to"]) for e in edges
    ):
        raise ValueError("edge order")
    expected = [(s["mode"], seed) for s in request["sampling"] for seed in s["seeds"]]
    if [(s["mode"], s["seed"]) for s in samples] != expected:
        raise ValueError("sample schedule")
    source = Counter()
    sink = Counter()
    for f in c["flows"]:
        source[f["src"]] += f["demand"]
        sink[f["dst"]] += f["demand"]
    for s in samples:
        if (
            len(s["loads"]) != len(edges)
            or s["delivered_raw"] != header["offered_raw"]
            or sum(s["loads"]) != s["hop_work_raw"]
        ):
            raise ValueError("load conservation")
        balance = Counter()
        for e, d in zip(edges, s["loads"]):
            if not isinstance(d, int) or d < 0:
                raise ValueError("invalid raw load")
            balance[e["from"]] += d
            balance[e["to"]] -= d
        if any(
            balance[n["id"]] != source[n["id"]] - sink[n["id"]]
            for n in c["graph"]["nodes"]
        ):
            raise ValueError("node flow conservation")
    return header, samples


def run(args):
    p = args.directory
    plan = read(p / "plan.json")
    if plan["source_sha256"] != identity() or plan["binary_sha256"] != base.sha(
        args.binary
    ):
        raise ValueError("implementation changed")
    if plan["selection_sha256"] != base.sha(p / "selection.json"):
        raise ValueError("selection changed")
    for name, spec in sorted(plan["requests"].items()):
        request = p / "requests" / name
        if base.sha(request) != spec["sha256"]:
            raise ValueError("request changed")
        path = p / "observations" / (request.stem + ".jsonl.gz")
        marker = path.with_suffix(".done.json")
        if marker.exists():
            if read(marker)["sha256"] != base.sha(path):
                raise ValueError("checkpoint changed")
            continue
        if path.exists():
            raise ValueError(f"incomplete checkpoint {path}; preserve and diagnose")
        raw = subprocess.check_output([str(args.binary), "realization", str(request)])
        rows = [json.loads(line) for line in raw.splitlines()]
        header, _ = validate(rows, read(request))
        if header["graph_digest"] != spec["graph"]:
            raise ValueError("physical graph digest mismatch")
        with path.open("xb") as stream:
            stream.write(gzip.compress(raw, mtime=0))
        base.write(
            marker,
            {
                "sha256": base.sha(path),
                "raw_sha256": hashlib.sha256(raw).hexdigest(),
                "rows": len(rows),
            },
        )
        print(f"completed {request.stem}: {len(rows) - 1} realizations", flush=True)


def entropy(weights):
    total = math.fsum(weights)
    return (
        -math.fsum((x / total) * math.log(x / total) for x in weights if x > 0)
        if total
        else 0.0
    )


def shape(edges):
    order = sorted(range(len(edges)), key=lambda i: (-edges[i]["mean"], i))
    peak = edges[order[0]]["mean"]
    if peak <= 0:
        raise ValueError("empty expected profile")
    return {
        "expected_peak": peak,
        "expected_peak_set": [i for i in order if edges[i]["mean"] == peak],
        "expected_peak_set_rel1e12": [
            i
            for i in order
            if math.isclose(edges[i]["mean"], peak, rel_tol=1e-12, abs_tol=0)
        ],
        "order": order,
        "gaps": {
            str(k): (peak - edges[order[k - 1]]["mean"]) / peak
            if k <= len(order)
            else None
            for k in [2, 4, 8]
        },
        "near": [
            {
                "threshold": t,
                "count": len(ws),
                "entropy": entropy(ws),
                "effective_count": math.exp(entropy(ws)),
            }
            for t in [0.99, 0.95, 0.9]
            for ws in [[e["mean"] for e in edges if e["mean"] >= t * peak]]
        ],
    }


def summarize(header, samples, peak_shape):
    edges = header["edges"]
    scale = header["demand_scale"]
    factor = scale["numerator"] / scale["denominator"]
    n = len(samples)
    expected = peak_shape["expected_peak"]
    values = [
        [d * factor / e["capacity"] for d, e in zip(s["loads"], edges)] for s in samples
    ]
    columns = list(zip(*values))
    means = [math.fsum(x) / n for x in columns]
    variances = [
        math.fsum((v - m) ** 2 for v in x) / (n - 1) for x, m in zip(columns, means)
    ]
    peaks = []
    winners = Counter()
    ties = Counter()
    miss = miss_tolerant = 0
    for s, v in zip(samples, values):
        best = 0
        for i in range(1, len(edges)):
            if (
                s["loads"][i] * edges[best]["capacity"]
                > s["loads"][best] * edges[i]["capacity"]
            ):
                best = i
        tied = [
            i
            for i, e in enumerate(edges)
            if s["loads"][i] * edges[best]["capacity"]
            == s["loads"][best] * e["capacity"]
        ]
        winners[min(tied)] += 1
        ties[tuple(tied)] += 1
        miss += not set(tied).intersection(peak_shape["expected_peak_set"])
        miss_tolerant += not set(tied).intersection(
            peak_shape["expected_peak_set_rel1e12"]
        )
        peaks.append(v[best])
    top = peak_shape["order"][:8]
    covariance = [
        [
            math.fsum((v[i] - means[i]) * (v[j] - means[j]) for v in values) / (n - 1)
            for j in top
        ]
        for i in top
    ]
    avg = math.fsum(peaks) / n
    mean_max = max(means)
    sorted_peaks = sorted(peaks)

    def quantile(p):
        return sorted_peaks[math.ceil(p * n) - 1]

    result = {
        "replicates": n,
        "mean_peak": avg,
        "median_peak": quantile(0.5),
        "p95_peak": quantile(0.95),
        "winner_counts": dict(sorted(winners.items())),
        "winner_entropy": entropy(winners.values()),
        "tie_set_counts": [
            {"edges": list(k), "count": v} for k, v in sorted(ties.items())
        ],
        "peak_set_disjoint_fraction": miss / n,
        "peak_set_disjoint_fraction_rel1e12": miss_tolerant / n,
        "decomposition": {
            "total": (avg - expected) / expected,
            "mean_profile_shift": (mean_max - expected) / expected,
            "maximum_taking": (avg - mean_max) / expected,
        },
        "edge_statistics": [
            {
                "mean": m,
                "variance": v,
                "normalized_mean_error": (m - e["mean"]) / expected,
                "variance_ratio": v / e["variance"] if e["variance"] > 0 else None,
                "zero_variance_mismatch": e["variance"] == 0
                and any(x != col[0] for x in col),
            }
            for e, m, v, col in zip(edges, means, variances, columns)
        ],
        "covariance_edges": top,
        "covariance": covariance,
    }
    d = result["decomposition"]
    if (
        not math.isclose(
            d["total"], d["mean_profile_shift"] + d["maximum_taking"], abs_tol=1e-12
        )
        or d["maximum_taking"] < -1e-12
    ):
        raise ValueError("decomposition")
    return result, peaks


def analyze(args):
    p = args.directory
    plan = read(p / "plan.json")
    reports = {}
    paired = {}
    hashes = {}
    for name, spec in sorted(plan["requests"].items()):
        rp = p / "requests" / name
        if base.sha(rp) != spec["sha256"]:
            raise ValueError("changed request")
        path = p / "observations" / (rp.stem + ".jsonl.gz")
        marker = read(path.with_suffix(".done.json"))
        raw = gzip.decompress(path.read_bytes())
        if (
            base.sha(path) != marker["sha256"]
            or hashlib.sha256(raw).hexdigest() != marker["raw_sha256"]
        ):
            raise ValueError("changed observation")
        hashes[path.name] = base.sha(path)
        header, samples = validate([json.loads(l) for l in raw.splitlines()], read(rp))
        if header["graph_digest"] != spec["graph"]:
            raise ValueError("physical graph digest mismatch")
        r = {"case": spec, "header": header, "supported": header["error"] is None}
        if r["supported"]:
            r["shape"] = shape(header["edges"])
            r["modes"] = {}
            peaks = {}
            for mode in ["hash", "independent"]:
                r["modes"][mode], peaks[mode] = summarize(
                    header, [s for s in samples if s["mode"] == mode], r["shape"]
                )
                paired[
                    (
                        spec["family"],
                        spec["routing"],
                        spec["h"],
                        spec["traffic"],
                        spec["sizes"],
                        mode,
                    )
                ] = peaks[mode]
            r["normalized_peak_wasserstein"] = (
                math.fsum(
                    abs(a - b)
                    for a, b in zip(sorted(peaks["hash"]), sorted(peaks["independent"]))
                )
                / len(peaks["hash"])
                / r["shape"]["expected_peak"]
            )
        reports[rp.stem] = r
    comparisons = []
    for (family, routing, h, traffic, sizes, mode), a in sorted(paired.items()):
        if routing != "spraypoint":
            continue
        for baseline in ["spf_ecmp", "spf_single"]:
            b = paired[(family, baseline, 1, traffic, sizes, mode)]
            ratios = [x / y for x, y in zip(a, b)]
            comparisons.append(
                {
                    "family": family,
                    "h": h,
                    "traffic": traffic,
                    "sizes": sizes,
                    "mode": mode,
                    "baseline": baseline,
                    "mean_ratio": math.fsum(ratios) / len(ratios),
                    "win_fraction": sum(
                        x < 1 and not math.isclose(x, 1, rel_tol=1e-12) for x in ratios
                    )
                    / len(ratios),
                    "tie_fraction": sum(
                        math.isclose(x, 1, rel_tol=1e-12) for x in ratios
                    )
                    / len(ratios),
                    "ratios": ratios,
                }
            )
    base.write(
        args.result,
        {
            "version": 1,
            "plan_sha256": base.sha(p / "plan.json"),
            "analysis_sha256": base.sha(Path(__file__)),
            "observation_sha256": hashes,
            "cases": reports,
            "comparisons": comparisons,
        },
    )
    for name, r in reports.items():
        if r["supported"]:
            print(
                name,
                json.dumps(
                    {
                        "distance": r["normalized_peak_wasserstein"],
                        **{
                            mode: r["modes"][mode]["decomposition"]
                            for mode in r["modes"]
                        },
                    }
                ),
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["plan", "run", "analyze"])
    parser.add_argument("directory", type=Path)
    parser.add_argument(
        "--binary",
        type=Path,
        default=base.ROOT / "target/release/spraypoint-experiments",
    )
    parser.add_argument("--result", type=Path)
    args = parser.parse_args()
    args.binary = args.binary.resolve()
    if args.command == "analyze" and args.result is None:
        parser.error("analyze needs --result")
    {"plan": plan, "run": run, "analyze": analyze}[args.command](args)
