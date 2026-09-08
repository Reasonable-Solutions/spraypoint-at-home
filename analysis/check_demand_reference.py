"""Independent skewed-pair expectation, replay, and legacy-format checks."""

import argparse
import json
import math
import subprocess
from collections import defaultdict
from fractions import Fraction
from pathlib import Path

from check_ensemble_reference import paths


def main(args):
    graph = next(
        r["graph_id"]
        for r in json.loads((args.directory / "panel.json").read_text())
        if r["spec"]["family"] == "grid" and r["spec"]["n"] == 16
    )
    request = args.directory / "requests" / f"{graph}.json"
    original = (args.directory / "observations" / f"{graph}.jsonl").read_bytes()
    assert (
        subprocess.check_output([str(args.binary), "weighted-allocation", str(request)])
        == original
    )
    legacy = Path("docs/sweeps/weighted-transfer-v1")
    old_req = json.loads((legacy / "requests.json").read_text())[graph]
    old = subprocess.check_output(
        [str(args.binary), "weighted-allocation", "/dev/stdin"],
        input=json.dumps(old_req).encode(),
    )
    assert old == (legacy / "observations" / f"{graph}.jsonl").read_bytes()
    checks = count = 0
    error = 0.0
    for index, line in enumerate(original.splitlines()):
        row = json.loads(line)
        t = row["treatment"]
        b = t["base"]
        if (
            t.get("pair_seed") != 9001
            or b["flow_ids"] != 16
            or b["flow_seed"] != 271828
            or (b["routing"], b["h"]) not in [("spraypoint", 2), ("spf_ecmp", 1)]
        ):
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
        scale = Fraction(
            case["demand_scale"]["numerator"], case["demand_scale"]["denominator"]
        )
        pairs, loads = defaultdict(Fraction), defaultdict(Fraction)
        for f in case["flows"]:
            pairs[f["src"], f["dst"]] += f["demand"] * scale
        q = max(1, len(pairs) // 5)
        assert sum(sorted(pairs.values(), reverse=True)[:q]) == Fraction(4, 5) * len(
            case["endpoints"]
        )
        state = full["calculation"]["Ok"]["forwarding"]
        for (src, dst), demand in pairs.items():
            mass = Fraction(0)
            for path, probability in paths(state, src, "spray", dst):
                mass += probability
                count += 1
                for edge in path:
                    loads[edge] += demand * probability
            assert mass == 1
        capacities = {e["id"]: e["capacity"] for e in case["graph"]["edges"]}
        values = {
            "total_link_demand": float(sum(loads.values())),
            "peak_expected_utilization": float(
                max(v / capacities[e[0]] for e, v in loads.items())
            ),
        }
        for k, v in values.items():
            error = max(error, abs(v - row["expected"][k]))
            assert math.isclose(v, row["expected"][k], rel_tol=1e-10, abs_tol=1e-12)
        checks += 1
    assert checks == 8
    print(
        json.dumps(
            {
                "graph_id": graph,
                "new_shard_rows": len(original.splitlines()),
                "legacy_shard_rows": len(old.splitlines()),
                "byte_identical_replays": True,
                "full_case_fraction_checks": checks,
                "enumerated_paths": count,
                "maximum_absolute_error": error,
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument(
        "--binary", type=Path, default=Path("target/release/spraypoint-experiments")
    )
    main(p.parse_args())
