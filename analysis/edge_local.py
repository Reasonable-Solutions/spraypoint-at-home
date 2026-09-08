"""Fresh-assignment test of expected-edge flow-contribution concentration."""

import argparse
import json
import math
import subprocess
from pathlib import Path

import allocation_replication as base
import demand_cross as demand

TRAIN = [3001, 3002, 3003]
TEST = [10001, 10002, 10003]
FEATURES = {
    "expected": [],
    "intercept": [],
    "effective": [0],
    "effective_concentration": [0, 1, 2],
    "edge_local": [3, 4],
    "global_plus_local": [0, 1, 2, 3, 4],
}


def identity():
    return demand.identity() | {"analysis/edge_local.py": base.sha(Path(__file__))}


def features(a, b):
    return demand.global_features(a, b) + [
        a["edge_local"]["peak_root_hhi"],
        b["edge_local"]["peak_root_hhi"],
    ]


def validate(rows, request, graph):
    result = demand.validate(rows, request, graph)
    if not request.get("edge_local"):
        raise ValueError("missing edge-local instrumentation")
    links = {e["id"]: e for e in request["allocation"]["graph"]["edges"]}
    for row in rows:
        e = row.get("edge_local")
        if row["actual"] is None:
            if e is not None:
                raise ValueError("unsupported has local metrics")
            continue
        if e is None or e["model"] != "expected-flow-contribution-v1":
            raise ValueError("missing local profile")
        edge = links[e["peak_link"]]
        if {edge["a"], edge["b"]} != {e["peak_from"], e["peak_to"]}:
            raise ValueError("invalid peak edge")
        if not math.isclose(
            e["peak_expected_utilization"],
            row["expected"]["peak_expected_utilization"],
            rel_tol=1e-9,
        ):
            raise ValueError("local and ensemble peaks disagree")
        for field in ["peak_root_hhi", "load_weighted_root_hhi"]:
            if not math.isfinite(e[field]) or not 0 < e[field] <= 1 + 1e-10:
                raise ValueError("invalid HHI")
        if not math.isclose(
            e["peak_effective_flows"] * e["peak_root_hhi"] ** 2, 1, rel_tol=1e-10
        ):
            raise ValueError("effective count mismatch")
        if not math.isclose(
            e["peak_flow_contribution_squares"],
            (e["peak_root_hhi"] * e["peak_expected_utilization"]) ** 2,
            rel_tol=1e-10,
        ):
            raise ValueError("contribution squares mismatch")
    return result


def plan(args):
    out = args.output
    out.mkdir(parents=True, exist_ok=False)
    for folder in ["requests", "observations"]:
        (out / folder).mkdir()
    origin = base.ROOT / "docs/sweeps/demand-cross-v1"
    old = json.loads((origin / "selection.json").read_text())
    if set(TRAIN + TEST) & set(old["train_pair_seeds"] + old["test_pair_seeds"]):
        raise ValueError("assignment reuse")
    old.update(
        train_pair_seeds=TRAIN,
        test_pair_seeds=TEST,
        hypotheses=[
            "expected-peak local flow-contribution HHI may improve held-out numeric and decision accuracy over global features"
        ],
        models=FEATURES,
        feature_schema=[
            "inverse sqrt global effective flows",
            "ln expected SprayPoint K",
            "ln expected baseline K",
            "root flow-contribution HHI at expected SprayPoint peak edge",
            "root flow-contribution HHI at expected baseline peak edge",
        ],
        local_semantics="u_fe=d_f * expected_traversal_count_fe / capacity_e; HHI_e=sum_f(u_fe^2)/(sum_f u_fe)^2; NOT routing-choice variance; select peak by expected utilization with stable edge tie break; load-weighted root HHI recorded but not fitted",
        evaluation="all six models frozen before new train/test assignments; same graphs/FIBs/hash seeds; no feature or hyperparameter selection on test results; report natural-log error and win/tie/loss agreement",
    )
    base.write(out / "selection.json", old)
    requests = json.loads((origin / "requests.json").read_text())
    hashes = {}
    for graph, r in sorted(requests.items()):
        r["pair_seeds"] = TRAIN + TEST
        r["edge_local"] = True
        path = out / "requests" / f"{graph}.json"
        base.write(path, r)
        hashes[path.name] = base.sha(path)
    base.write(out / "panel.json", json.loads((origin / "panel.json").read_text()))
    base.write(
        out / "plan.json",
        {
            "version": 1,
            "study": "edge-local-v1",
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
