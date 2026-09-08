"""Independent exact-Fraction full-path enumeration for a fixed 16-node fixture.

This validates expected edge loads from actual FIB actions, not routing logic.
Ordinary Case replay is used with zero flows to obtain the FIB: no new traffic.
"""

import argparse
import json
import math
import subprocess
from collections import defaultdict
from fractions import Fraction
from pathlib import Path


def paths(state, router, context, dst, seen=()):
    if (router, context) in seen:
        raise ValueError("loop in reference traversal")
    fib = state["routers"][str(router)]
    action = fib[context][str(dst)]["action"]
    if action["kind"] == "deliver":
        if action["host"] != dst:
            raise ValueError("wrong destination")
        yield (), Fraction(1)
    elif action["kind"] == "group":
        hops = fib["groups"][str(action["id"])]
        total = sum(h["weight"] for h in hops)
        for h in hops:
            for tail, probability in paths(
                state, h["neighbor"], "pointing", dst, (*seen, (router, context))
            ):
                yield (
                    ((h["link"], router, h["neighbor"]), *tail),
                    Fraction(h["weight"], total) * probability,
                )
    else:
        raise ValueError("reference did not deliver")


def main(args):
    plan = json.loads((args.directory / "plan.json").read_text())
    graph = next(
        s["graph_id"]
        for s in plan["selection"]
        if s["spec"]["family"] == "regular"
        and s["spec"]["n"] == 16
        and s["spec"]["seed"] == 42
    )
    measured = [
        json.loads(l) for l in (args.source / "observations" / f"{graph}.jsonl").open()
    ]
    profiles = [
        json.loads(l) for l in (args.directory / "profiles" / f"{graph}.jsonl").open()
    ]
    checks, path_count, max_error = 0, 0, 0.0
    for r in profiles:
        t = r["treatment"]
        if (
            t["routing_seed"] != 42
            or t["traffic_seed"] != 909
            or t["traffic"] not in ["all-pairs", "permutation"]
        ):
            continue
        index = next(i for i, a in enumerate(measured) if a["treatment"] == t)
        case = json.loads(
            subprocess.check_output(
                [
                    str(args.binary),
                    "allocation-case",
                    str(args.directory / "requests" / f"{graph}.json"),
                    str(index),
                ]
            )
        )
        flows = case["flows"]
        scale = Fraction(
            case["demand_scale"]["numerator"], case["demand_scale"]["denominator"]
        )
        case["flows"] = []
        case["demand_scale"] = {"numerator": 0, "denominator": 1}
        result = json.loads(
            subprocess.check_output(
                [str(args.binary), "replay", "/dev/stdin"],
                input=json.dumps(case).encode(),
            )
        )
        state = result["calculation"]["Ok"]["forwarding"]
        loads = defaultdict(Fraction)
        for flow in flows:
            mass = Fraction(0)
            for path, probability in paths(state, flow["src"], "spray", flow["dst"]):
                mass += probability
                path_count += 1
                for edge in path:
                    loads[edge] += scale * flow["demand"] * probability
            assert mass == 1
        for e in r["profile"]["edges"]:
            expected = float(loads[e["link"], e["from"], e["to"]])
            max_error = max(max_error, abs(expected - e["expected_demand"]))
            assert math.isclose(
                expected, e["expected_demand"], rel_tol=1e-10, abs_tol=1e-12
            )
        checks += 1
    assert checks == 8
    print(
        json.dumps(
            {
                "graph_id": graph,
                "profiles_checked": checks,
                "enumerated_paths": path_count,
                "max_absolute_edge_demand_error": max_error,
                "reference": "exact Fraction full-path enumeration; zero simulated flows",
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument(
        "--source", type=Path, default=Path("target/allocation-scale-v1")
    )
    parser.add_argument(
        "--binary", type=Path, default=Path("target/release/spraypoint-experiments")
    )
    main(parser.parse_args())
