"""Bounded independent Fraction path enumeration and full-Case cross-check."""

import argparse
import json
import math
import subprocess
from collections import defaultdict
from fractions import Fraction
from pathlib import Path

from check_ensemble_reference import paths


def main(args):
    panel = json.loads((args.directory / "panel.json").read_text())
    graph = next(
        r["graph_id"]
        for r in panel
        if r["spec"]["family"] == "grid" and r["spec"]["n"] == 16
    )
    request = args.directory / "requests" / f"{graph}.json"
    original = (args.directory / "observations" / f"{graph}.jsonl").read_bytes()
    replay = subprocess.check_output(
        [str(args.binary), "weighted-allocation", str(request)]
    )
    assert replay == original
    checks, count, error = 0, 0, 0.0
    for index, line in enumerate(original.splitlines()):
        row = json.loads(line)
        t, b = row["treatment"], row["treatment"]["base"]
        if (b["routing"], b["h"]) not in [("spraypoint", 2), ("spf_ecmp", 1)] or (
            b["routing_seed"],
            b["traffic"],
            b["traffic_seed"],
            b["flow_seed"],
            b["flow_ids"],
            t["size_seed"],
        ) != (42, "permutation", 909, 271828, 16, 12345):
            continue
        case = json.loads(
            subprocess.check_output(
                [str(args.binary), "weighted-case", str(request), str(index)]
            )
        )
        full = json.loads(
            subprocess.check_output(
                [str(args.binary), "replay", "/dev/stdin"],
                input=json.dumps(case).encode(),
            )
        )
        assert full["case_digest"] == row["case_digest"]
        assert (
            full["measurement"]["max_utilization"] == row["actual"]["peak_utilization"]
        )
        state = full["calculation"]["Ok"]["forwarding"]
        scale = Fraction(
            case["demand_scale"]["numerator"], case["demand_scale"]["denominator"]
        )
        pairs, loads = defaultdict(Fraction), defaultdict(Fraction)
        for flow in case["flows"]:
            pairs[flow["src"], flow["dst"]] += flow["demand"] * scale
        for (src, dst), demand in pairs.items():
            mass = Fraction(0)
            for path, probability in paths(state, src, "spray", dst):
                mass += probability
                count += 1
                for edge in path:
                    loads[edge] += demand * probability
            assert mass == 1
        capacities = {e["id"]: e["capacity"] for e in case["graph"]["edges"]}
        peak = float(max(load / capacities[edge[0]] for edge, load in loads.items()))
        work = float(sum(loads.values()))
        for name, value in [
            ("peak_expected_utilization", peak),
            ("total_link_demand", work),
        ]:
            error = max(error, abs(value - row["expected"][name]))
            assert math.isclose(
                value, row["expected"][name], rel_tol=1e-10, abs_tol=1e-12
            )
        checks += 1
    assert checks == 4
    print(
        json.dumps(
            {
                "graph_id": graph,
                "byte_identical_shard_rows": len(original.splitlines()),
                "full_case_and_fraction_checks": checks,
                "enumerated_paths": count,
                "maximum_absolute_error": error,
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument(
        "--binary", type=Path, default=Path("target/release/spraypoint-experiments")
    )
    main(parser.parse_args())
