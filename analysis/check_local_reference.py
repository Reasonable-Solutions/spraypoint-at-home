"""Independent Fraction enumeration of expected per-flow edge contributions."""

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
    old_root = Path("docs/sweeps/demand-cross-v1")
    old_req = json.loads((old_root / "requests.json").read_text())[graph]
    legacy = subprocess.check_output(
        [str(args.binary), "weighted-allocation", "/dev/stdin"],
        input=json.dumps(old_req).encode(),
    )
    assert legacy == (old_root / "observations" / f"{graph}.jsonl").read_bytes()
    checks = count = 0
    max_error = 0.0
    for index, line in enumerate(original.splitlines()):
        row = json.loads(line)
        t = row["treatment"]
        b = t["base"]
        if (
            t.get("pair_seed") != 10001
            or b["flow_ids"] != 16
            or b["flow_seed"] != 271828
            or (b["routing"], b["h"]) not in [("spraypoint", 2), ("spf_ecmp", 1)]
        ):
            continue
        c = json.loads(
            subprocess.check_output(
                [str(args.binary), "weighted-case", str(request), str(index)]
            )
        )
        result = json.loads(
            subprocess.check_output(
                [str(args.binary), "replay", "/dev/stdin"], input=json.dumps(c).encode()
            )
        )
        assert result["case_digest"] == row["case_digest"]
        assert (
            result["measurement"]["max_utilization"]
            == row["actual"]["peak_utilization"]
        )
        state = result["calculation"]["Ok"]["forwarding"]
        scale = Fraction(
            c["demand_scale"]["numerator"], c["demand_scale"]["denominator"]
        )
        pairs = defaultdict(lambda: [Fraction(0), Fraction(0)])
        for f in c["flows"]:
            d = f["demand"] * scale
            p = pairs[f["src"], f["dst"]]
            p[0] += d
            p[1] += d * d
        loads, squares = defaultdict(Fraction), defaultdict(Fraction)
        for (src, dst), (total, squared) in pairs.items():
            occupancy = defaultdict(Fraction)
            mass = Fraction(0)
            for path, probability in paths(state, src, "spray", dst):
                mass += probability
                count += 1
                for edge in path:
                    occupancy[edge] += probability
            assert mass == 1
            for edge, q in occupancy.items():
                loads[edge] += total * q
                squares[edge] += squared * q * q
        caps = {e["id"]: e["capacity"] for e in c["graph"]["edges"]}
        u = {e: v / caps[e[0]] for e, v in loads.items()}
        s = {e: v / caps[e[0]] ** 2 for e, v in squares.items()}
        local = row["edge_local"]
        edge = (local["peak_link"], local["peak_from"], local["peak_to"])
        # FP near-ties may choose a different member of the exact tied peak set.
        assert math.isclose(
            float(u[edge]), float(max(u.values())), rel_tol=1e-10, abs_tol=1e-12
        )
        expected = {
            "peak_expected_utilization": float(u[edge]),
            "peak_flow_contribution_squares": float(s[edge]),
            "peak_effective_flows": float(u[edge] ** 2 / s[edge]),
            "peak_root_hhi": math.sqrt(float(s[edge] / u[edge] ** 2)),
            "load_weighted_root_hhi": math.sqrt(
                float(sum(s.values()) / sum(v * v for v in u.values()))
            ),
        }
        for k, v in expected.items():
            max_error = max(max_error, abs(v - local[k]))
            assert math.isclose(v, local[k], rel_tol=1e-10, abs_tol=1e-12)
        checks += 1
    assert checks == 8
    print(
        json.dumps(
            {
                "graph_id": graph,
                "new_shard_rows": len(original.splitlines()),
                "legacy_shard_rows": len(legacy.splitlines()),
                "byte_identical_replays": True,
                "full_case_fraction_checks": checks,
                "enumerated_paths": count,
                "maximum_absolute_error_across_local_fields": max_error,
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
