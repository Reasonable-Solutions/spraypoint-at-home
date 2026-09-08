"""Fresh-assignment comparison of flow-choice variance and near-peak competition."""

import argparse
import json
import math
import subprocess
from pathlib import Path

import allocation_replication as base
import demand_cross as demand
import edge_local as local

TRAIN = [4001, 4002, 4003]
TEST = [11001, 11002, 11003]
FEATURES = local.FEATURES | {
    "variance": [5, 6],
    "variance_competition": [5, 6, 7, 8],
    "global_local_variance": list(range(9)),
}


def identity():
    return local.identity() | {"analysis/routing_variance.py": base.sha(Path(__file__))}


def features(a, b):
    return local.features(a, b) + [
        a["routing_variance"]["peak_cv"],
        b["routing_variance"]["peak_cv"],
        math.log1p(a["routing_variance"]["competition_score"]),
        math.log1p(b["routing_variance"]["competition_score"]),
    ]


def validate(rows, request, graph):
    result = local.validate(rows, request, graph)
    if not request.get("routing_variance"):
        raise ValueError("missing variance instrumentation")
    links = {e["id"]: e for e in request["allocation"]["graph"]["edges"]}
    for r in result.values():
        p = r.get("routing_variance")
        if r["actual"] is None:
            if p is not None:
                raise ValueError("unsupported variance")
            continue
        if p is None or p["model"] != "independent-flow-traversal-variance-v1":
            raise ValueError("missing variance")
        edge = links[p["peak_link"]]
        if {edge["a"], edge["b"]} != {p["peak_from"], p["peak_to"]}:
            raise ValueError("invalid peak edge")
        for k in [
            "peak_variance",
            "peak_cv",
            "sum_edge_variances",
            "competition_score",
            "one_sigma_envelope_uplift",
        ]:
            if not math.isfinite(p[k]) or p[k] < 0:
                raise ValueError("invalid variance statistic")
        if not math.isclose(
            p["peak_expected_utilization"],
            r["expected"]["peak_expected_utilization"],
            rel_tol=1e-9,
        ):
            raise ValueError("moment means disagree")
        if not math.isclose(
            p["peak_cv"] ** 2 * p["peak_expected_utilization"] ** 2,
            p["peak_variance"],
            rel_tol=1e-9,
            abs_tol=1e-15,
        ):
            raise ValueError("CV mismatch")
        if not 1 <= p["near_peak_90_edges"] <= 2 * len(links):
            raise ValueError("invalid near-peak count")
        if (
            p["competition_score"] > 2 * len(links) - 1
            or p["peak_variance"] > p["sum_edge_variances"] + 1e-15
        ):
            raise ValueError("invalid variance bounds")
        if r["treatment"]["base"]["routing"] == "spf_single" and any(
            p[k] != 0
            for k in [
                "peak_variance",
                "sum_edge_variances",
                "competition_score",
                "one_sigma_envelope_uplift",
            ]
        ):
            raise ValueError("deterministic SPF has variance")
    return result


def plan(args):
    out = args.output
    out.mkdir(parents=True, exist_ok=False)
    for folder in ["requests", "observations"]:
        (out / folder).mkdir()
    origin = base.ROOT / "docs/sweeps/edge-local-v1"
    selection = json.loads((origin / "selection.json").read_text())
    used = set(local.TRAIN + local.TEST + demand.TRAIN + demand.TEST)
    if set(TRAIN + TEST) & used:
        raise ValueError("assignment reuse")
    selection.update(
        train_pair_seeds=TRAIN,
        test_pair_seeds=TEST,
        models=FEATURES,
        hypotheses=[
            "routing-choice variance and competing expected near-peaks may improve held-out ratio error and winner agreement over concentration alone"
        ],
        feature_schema=selection["feature_schema"]
        + [
            "SprayPoint CV at expected peak edge",
            "baseline CV at expected peak edge",
            "ln(1 + SprayPoint competition score)",
            "ln(1 + baseline competition score)",
        ],
        variance_semantics="independent weighted hop choices and independent flows; N counts traversals; V_e=sum_f (d_f/C_e)^2*(E[N_fe^2]-E[N_fe]^2); peak CV=sqrt(V_peak)/U_peak",
        competition_semantics="sum over nonpeak edges with V>0 of V/(V+(U_peak-U_e)^2); expected peak chosen before outcomes; marginal score, not probability peak switches; covariance between edges not modeled",
        descriptive_only=[
            "near_peak_90_edges",
            "one_sigma_envelope_uplift",
            "sum_edge_variances",
        ],
        evaluation="all nine models and ridge strength frozen before fresh assignments; same graphs/FIBs/hash seeds, NOT graph/family holdout; no model selection on test results; report natural-log error and win/tie/loss agreement",
    )
    base.write(out / "selection.json", selection)
    requests = json.loads((origin / "requests.json").read_text())
    hashes = {}
    for graph, r in sorted(requests.items()):
        r.update(pair_seeds=TRAIN + TEST, routing_variance=True)
        path = out / "requests" / f"{graph}.json"
        base.write(path, r)
        hashes[path.name] = base.sha(path)
    base.write(out / "panel.json", json.loads((origin / "panel.json").read_text()))
    base.write(
        out / "plan.json",
        {
            "version": 1,
            "study": "routing-variance-v1",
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


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=["plan", "run", "analyze"])
    p.add_argument("output", type=Path)
    p.add_argument(
        "--binary",
        type=Path,
        default=base.ROOT / "target/release/spraypoint-experiments",
    )
    p.add_argument("--result", type=Path)
    args = p.parse_args()
    args.binary = args.binary.resolve()
    args.analysis_path = Path(__file__)
    if args.command == "plan":
        plan(args)
    elif args.command == "run":
        demand.run(args, identity, validate)
    else:
        if args.result is None:
            p.error("analyze requires --result")
        demand.analyze(args, features, FEATURES, validate)
