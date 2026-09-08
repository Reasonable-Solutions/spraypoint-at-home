"""Independent pair/flow skew, with calibration and held-out pair assignments."""

import argparse
import json
import math
import subprocess
from collections import defaultdict
from pathlib import Path

import allocation_replication as base
import ensemble_holdout as holdout
import weighted_transfer as weighted

TRAIN = [2001, 2002, 2003]
TEST = [9001, 9002, 9003]
MODELS = {"expected": 0, "intercept": 0, "effective": 1, "effective_concentration": 3}


def identity():
    return weighted.identity() | {"analysis/demand_cross.py": base.sha(Path(__file__))}


def plan(args):
    out = args.output
    out.mkdir(parents=True, exist_ok=False)
    for folder in ["requests", "observations"]:
        (out / folder).mkdir()
    origin = base.ROOT / "docs/sweeps/weighted-transfer-v1"
    base.write(
        out / "selection.json",
        {
            "version": 1,
            "panel": "all eight weighted-transfer-v1 graphs, no support filtering",
            "train_pair_seeds": TRAIN,
            "test_pair_seeds": TEST,
            "controls": "uniform pair totals, excluded from fitting and held-out scoring",
            "flow_counts": [4, 16],
            "routing_seeds": [42],
            "traffic_seeds": [909],
            "flow_seeds": [271828, 271829],
            "size_seeds": [12345],
            "pair_skew": "q=max(1,floor(P/5)) pairs share 80%; remaining pairs share 20%; seeded ranked assignment",
            "hypotheses": [
                "pair placement can change load outcomes with identical global effective counts",
                "effective count and expected concentration may reduce held-out realization error",
            ],
            "model_target": "ln(actual SprayPoint/baseline peak ratio / expected peak ratio)",
            "models": {
                "expected": "zero correction",
                "intercept": "train-mean correction",
                "effective": "intercept + 1/sqrt(global effective flow count)",
                "effective_concentration": "intercept + 1/sqrt(global effective flow count) + ln(K_spray) + ln(K_baseline)",
            },
            "fit": "separate h/baseline models; training-only standardization; graph-balanced mean squared loss + 1e-6 ridge on slopes; intercept unpenalized",
            "evaluation": "held-out pair assignments on the same graphs/FIBs and hash seeds, NOT graph/family holdout; report natural-log absolute error and win/tie/loss agreement; no model selection on test outcomes",
        },
    )
    old = json.loads((origin / "requests.json").read_text())
    hashes = {}
    for graph, request in sorted(old.items()):
        request["pair_seeds"] = TRAIN + TEST
        request["size_seeds"] = [12345]
        request["allocation"].update(
            routing_seeds=[42],
            traffic_seeds=[909],
            flow_seeds=[271828, 271829],
            flow_counts=[4, 16],
        )
        path = out / "requests" / f"{graph}.json"
        base.write(path, request)
        hashes[path.name] = base.sha(path)
    base.write(out / "panel.json", json.loads((origin / "panel.json").read_text()))
    base.write(
        out / "plan.json",
        {
            "version": 1,
            "study": "demand-cross-v1",
            "source_sha256": identity(),
            "binary_sha256": base.sha(args.binary),
            "selection_sha256": base.sha(out / "selection.json"),
            "panel_sha256": base.sha(out / "panel.json"),
            "origin_requests_sha256": base.sha(origin / "requests.json"),
            "request_sha256": hashes,
            "expected_observations": 3584,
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


def key(row):
    return (*weighted.key(row["treatment"]), row["treatment"].get("pair_seed"))


def validate(rows, request, graph):
    parts = defaultdict(list)
    lookup = {}
    fixed = defaultdict(set)
    for row in rows:
        k = key(row)
        if k in lookup:
            raise ValueError("duplicate treatment")
        lookup[k] = row
        parts[k[-1]].append(row)
        t = row["treatment"]["base"]
        n = len(request["allocation"]["graph"]["nodes"])
        pairs = n * (n - 1) if t["traffic"] == "all-pairs" else n
        q = max(1, pairs // 5)
        effective = pairs if k[-1] is None else 1 / (0.64 / q + 0.04 / (pairs - q))
        if not math.isclose(
            row["effective_pairs"], effective, rel_tol=1e-9
        ) or not math.isclose(
            row["effective_flows_total"],
            effective * row["effective_flows_per_pair"],
            rel_tol=1e-9,
        ):
            raise ValueError("global concentration mismatch")
        # Paths and construction do not depend on demands, including pair skew.
        fixed[k[:7]].add(
            (
                row["forwarding_digest"],
                json.dumps(row["error"], sort_keys=True),
                None if row["actual"] is None else row["actual"]["mean_sampled_paths"],
            )
        )
    if set(parts) != {None, *request["pair_seeds"]}:
        raise ValueError("pair assignment coverage mismatch")
    for part in parts.values():
        weighted.validate(part, request, graph)
    if any(len(v) != 1 for v in fixed.values()):
        raise ValueError("demand changed forwarding/path count")
    return lookup


def run(args, source_identity=identity, validator=validate):
    p = weighted.verified(args.output)
    if p["source_sha256"] != source_identity() or p["binary_sha256"] != base.sha(
        args.binary
    ):
        raise ValueError("implementation changed; use fresh directory")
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
        validator(rows, json.loads(request.read_text()), request.stem)
        base.write(marker, {"sha256": base.sha(path), "rows": len(rows)})
        print(f"completed {request.stem[:12]}: {len(rows)} rows", flush=True)


def solve(matrix, rhs):
    """Deterministic pivoted elimination; ridge stabilizes slope columns."""
    a = [list(row) + [v] for row, v in zip(matrix, rhs)]
    for col in range(len(a)):
        pivot = max(range(col, len(a)), key=lambda i: abs(a[i][col]))
        a[col], a[pivot] = a[pivot], a[col]
        if abs(a[col][col]) < 1e-15:
            raise ValueError("singular fit")
        scale = a[col][col]
        a[col] = [v / scale for v in a[col]]
        for i in range(len(a)):
            if i != col:
                factor = a[i][col]
                a[i] = [v - factor * w for v, w in zip(a[i], a[col])]
    return [row[-1] for row in a]


def fit(records, dimension):
    counts = defaultdict(int)
    for r in records:
        counts[r["graph"]] += 1
    if not records:
        raise ValueError("no supported training records")
    weights = [1 / (len(counts) * counts[r["graph"]]) for r in records]
    means = [
        sum(w * r["features"][j] for w, r in zip(weights, records))
        for j in range(dimension)
    ]
    scales = [
        math.sqrt(
            sum(
                w * (r["features"][j] - means[j]) ** 2 for w, r in zip(weights, records)
            )
        )
        or 1
        for j in range(dimension)
    ]
    x = [
        [1] + [(r["features"][j] - means[j]) / scales[j] for j in range(dimension)]
        for r in records
    ]
    matrix = [
        [
            sum(w * v[i] * v[j] for w, v in zip(weights, x))
            + (1e-6 if i == j and i > 0 else 0)
            for j in range(dimension + 1)
        ]
        for i in range(dimension + 1)
    ]
    rhs = [
        sum(w * v[i] * r["target"] for w, v, r in zip(weights, x, records))
        for i in range(dimension + 1)
    ]
    return {
        "means": means,
        "scales": scales,
        "coefficients": solve(matrix, rhs),
        "training_cases": len(records),
        "training_graphs": len(counts),
    }


def predict(model, features):
    return model["coefficients"][0] + sum(
        c * (v - m) / s
        for c, v, m, s in zip(
            model["coefficients"][1:], features, model["means"], model["scales"]
        )
    )


def evaluation(rows):
    graphs = defaultdict(list)
    for r in rows:
        graphs[r["graph"]].append(r)
    return {
        "cases": len(rows),
        "graphs": len(graphs),
        **{
            k: base.mean(base.mean(r[k] for r in rs) for rs in graphs.values())
            for k in ["absolute_log_error", "sign_agreement"]
        },
    }


def global_features(a, b):
    return [
        1 / math.sqrt(a["effective_flows_total"]),
        math.log(a["expected"]["peak_to_mean"]),
        math.log(b["expected"]["peak_to_mean"]),
    ]


def analyze(
    args, feature_builder=global_features, feature_sets=None, validator=validate
):
    p = weighted.verified(args.output)
    selection = json.loads((args.output / "selection.json").read_text())
    train = set(selection["train_pair_seeds"])
    test = set(selection["test_pair_seeds"])
    if train & test:
        raise ValueError("training/test assignment overlap")
    groups, records, hashes = defaultdict(list), defaultdict(list), {}
    total = support = 0
    for item in json.loads((args.output / "panel.json").read_text()):
        graph = item["graph_id"]
        family = item["spec"]["family"]
        path = args.output / "observations" / f"{graph}.jsonl"
        if (
            base.sha(path)
            != json.loads(path.with_suffix(".done.json").read_text())["sha256"]
        ):
            raise ValueError("checkpoint changed")
        hashes[path.name] = base.sha(path)
        req = json.loads((args.output / "requests" / f"{graph}.json").read_text())
        if set(req["pair_seeds"]) != train | test:
            raise ValueError("request assignments do not match declared split")
        rows = validator(base.rows(path), req, graph)
        total += len(rows)
        support += sum(r["actual"] is not None for r in rows.values())
        for k, a in rows.items():
            route, h, _rs, traffic, _ts, _fs, count, sizes, _ss, ps = k
            if route != "spraypoint":
                continue
            fold = "control" if ps is None else "train" if ps in train else "test"
            for baseline in ["spf_ecmp", "spf_single"]:
                b = rows[(baseline, 1, *k[2:])]
                values = weighted.compare(a, b)
                for cohort in ["all", family, graph]:
                    groups[(cohort, h, baseline, traffic, count, sizes, fold)].append(
                        (graph, values)
                    )
                if fold != "control":
                    records[(h, baseline)].append(
                        {
                            "graph": graph,
                            "family": family,
                            "treatment": a["treatment"],
                            "fold": fold,
                            "supported": values is not None,
                            "features": None
                            if values is None
                            else feature_builder(a, b),
                            "target": None
                            if values is None
                            else math.log(
                                values["actual_peak_ratio"]
                                / values["expected_peak_ratio"]
                            ),
                            "actual_ratio": None
                            if values is None
                            else values["actual_peak_ratio"],
                            "expected_ratio": None
                            if values is None
                            else values["expected_peak_ratio"],
                        }
                    )
    if total != p["expected_observations"]:
        raise ValueError("incomplete campaign")
    models, scoring, details = [], [], []
    for (h, baseline), rs in sorted(records.items()):
        training = [r for r in rs if r["fold"] == "train" and r["supported"]]
        held = [r for r in rs if r["fold"] == "test"]
        specifications = feature_sets or {
            name: list(range(dim)) for name, dim in MODELS.items()
        }
        for name, indices in specifications.items():
            selected = [
                {**r, "features": [r["features"][i] for i in indices]} for r in training
            ]
            model = None if name == "expected" else fit(selected, len(indices))
            models.append(
                {
                    "h": h,
                    "baseline": baseline,
                    "model": name,
                    "fit": model,
                    **(
                        {"feature_indices": indices} if feature_sets is not None else {}
                    ),
                }
            )
            tests = []
            for r in held:
                if not r["supported"]:
                    continue
                correction = (
                    0
                    if model is None
                    else predict(model, [r["features"][i] for i in indices])
                )
                ratio = r["expected_ratio"] * math.exp(correction)
                tests.append(
                    {
                        **r,
                        "model": name,
                        "h": h,
                        "baseline": baseline,
                        "predicted_ratio": ratio,
                        "absolute_log_error": abs(math.log(r["actual_ratio"] / ratio)),
                        "sign_agreement": float(
                            holdout.sign(ratio) == holdout.sign(r["actual_ratio"])
                        ),
                    }
                )
            details.extend(tests)
            for cohort in ["all", *sorted({r["family"] for r in held})]:
                subset = [r for r in tests if cohort == "all" or r["family"] == cohort]
                scoring.append(
                    {
                        "h": h,
                        "baseline": baseline,
                        "model": name,
                        "cohort": cohort,
                        "requested_cases": sum(
                            cohort == "all" or r["family"] == cohort for r in held
                        ),
                        **evaluation(subset),
                    }
                )
    report = {
        "version": 1,
        "plan_sha256": base.sha(args.output / "plan.json"),
        "analysis_sha256": base.sha(getattr(args, "analysis_path", Path(__file__))),
        "observations": total,
        "supported_observations": support,
        "observation_sha256": hashes,
        "surfaces": [
            dict(
                zip(
                    ["cohort", "h", "baseline", "traffic", "flow_ids", "sizes", "fold"],
                    k,
                )
            )
            | holdout.summary(v)
            for k, v in sorted(groups.items())
        ],
        "models": models,
        "held_out_scores": scoring,
    }
    base.write(args.result, report)
    with args.result.with_suffix(".predictions.jsonl").open("x") as stream:
        for r in details:
            stream.write(
                json.dumps(r, sort_keys=True, separators=(",", ":"), allow_nan=False)
                + "\n"
            )
    for r in scoring:
        if r["h"] == 2 and r["baseline"] == "spf_ecmp":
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
    parser.add_argument("--result", type=Path)
    args = parser.parse_args()
    args.binary = args.binary.resolve()
    if args.command == "analyze" and args.result is None:
        parser.error("analyze requires --result")
    {"plan": plan, "run": run, "analyze": analyze}[args.command](args)
