"""Exact full-path second moments, campaign shard replay, and legacy compatibility."""

import argparse
import json
import math
import subprocess
from collections import Counter, defaultdict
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
    raw = (args.directory / "observations" / f"{graph}.jsonl").read_bytes()
    assert (
        subprocess.check_output([str(args.binary), "weighted-allocation", str(request)])
        == raw
    )
    old = Path("docs/sweeps/edge-local-v1")
    old_req = json.loads((old / "requests.json").read_text())[graph]
    legacy = subprocess.check_output(
        [str(args.binary), "weighted-allocation", "/dev/stdin"],
        input=json.dumps(old_req).encode(),
    )
    assert legacy == (old / "observations" / f"{graph}.jsonl").read_bytes()
    checks = enumerated = 0
    max_error = 0.0
    for index, line in enumerate(raw.splitlines()):
        row = json.loads(line)
        t = row["treatment"]
        b = t["base"]
        if (
            t.get("pair_seed") != 11001
            or b["flow_ids"] != 16
            or b["flow_seed"] != 271828
            or (b["routing"], b["h"])
            not in [("spraypoint", 2), ("spf_ecmp", 1), ("spf_single", 1)]
        ):
            continue
        case = json.loads(
            subprocess.check_output(
                [str(args.binary), "weighted-case", str(request), str(index)]
            )
        )
        replay = json.loads(
            subprocess.check_output(
                [str(args.binary), "replay", "/dev/stdin"],
                input=json.dumps(case).encode(),
            )
        )
        assert replay["case_digest"] == row["case_digest"]
        assert (
            replay["measurement"]["max_utilization"]
            == row["actual"]["peak_utilization"]
        )
        state = replay["calculation"]["Ok"]["forwarding"]
        scale = Fraction(
            case["demand_scale"]["numerator"], case["demand_scale"]["denominator"]
        )
        pairs = defaultdict(lambda: [Fraction(0), Fraction(0)])
        for f in case["flows"]:
            d = f["demand"] * scale
            pairs[f["src"], f["dst"]][0] += d
            pairs[f["src"], f["dst"]][1] += d * d
        loads, variances = defaultdict(Fraction), defaultdict(Fraction)
        for (src, dst), (total, squared) in pairs.items():
            mean, second = defaultdict(Fraction), defaultdict(Fraction)
            mass = Fraction(0)
            for path, probability in paths(state, src, "spray", dst):
                mass += probability
                enumerated += 1
                for edge, count in Counter(path).items():
                    mean[edge] += probability * count
                    second[edge] += probability * count**2
            assert mass == 1
            for e, mu in mean.items():
                loads[e] += total * mu
                variances[e] += squared * (second[e] - mu**2)
        capacities = {e["id"]: e["capacity"] for e in case["graph"]["edges"]}
        u = {e: v / capacities[e[0]] for e, v in loads.items()}
        v = {e: x / capacities[e[0]] ** 2 for e, x in variances.items()}
        p = row["routing_variance"]
        peak = (p["peak_link"], p["peak_from"], p["peak_to"])
        assert math.isclose(float(u[peak]), float(max(u.values())), rel_tol=1e-10)
        score = sum(
            x / (x + (u[peak] - u[e]) ** 2) for e, x in v.items() if e != peak and x > 0
        )
        expected = {
            "peak_expected_utilization": float(u[peak]),
            "peak_variance": float(v[peak]),
            "peak_cv": math.sqrt(float(v[peak])) / float(u[peak]),
            "sum_edge_variances": float(sum(v.values())),
            "competition_score": float(score),
            "one_sigma_envelope_uplift": max(
                float(u[e]) + math.sqrt(float(v[e])) for e in u
            )
            / float(u[peak])
            - 1,
        }
        exact_near = sum(mu >= Fraction(9, 10) * u[peak] for mu in u.values())
        assert p["near_peak_90_edges"] == exact_near
        for k, x in expected.items():
            max_error = max(max_error, abs(x - p[k]))
            assert math.isclose(x, p[k], rel_tol=1e-9, abs_tol=1e-12), (k, x, p[k])
        checks += 1
    assert checks == 12
    print(
        json.dumps(
            {
                "cases": checks,
                "enumerated_paths": enumerated,
                "maximum_absolute_error": max_error,
                "new_shard_rows": len(raw.splitlines()),
                "legacy_shard_rows": len(legacy.splitlines()),
                "byte_identical_shard_replays": True,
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
