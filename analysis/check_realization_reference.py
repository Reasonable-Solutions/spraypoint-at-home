"""Independent exact moments and full-case hash-load replay for fixed cases."""

import argparse
import gzip
import json
import math
import subprocess
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

from check_ensemble_reference import paths

CASES = [
    "grid16-spraypoint-h2-all-pairs-equal",
    "grid16-spf_ecmp-h1-permutation-elephant80",
    "regular16-spraypoint-h1-permutation-equal",
    "regular16-spf_single-h1-all-pairs-elephant80",
]


def main(args):
    count = path_count = replays = 0
    max_error = 0.0
    for name in CASES:
        request = json.loads((args.directory / "requests" / f"{name}.json").read_text())
        raw = gzip.decompress(
            (args.directory / "observations" / f"{name}.jsonl.gz").read_bytes()
        )
        rows = [json.loads(line) for line in raw.splitlines()]
        header = rows[0]
        case = request["case"]
        state = None
        for seed in [2000000, 2000511]:
            case["flow_seed"] = seed
            replay = json.loads(
                subprocess.check_output(
                    [str(args.binary), "replay", "/dev/stdin"],
                    input=json.dumps(case).encode(),
                )
            )
            forwarding = replay["calculation"]["Ok"]["forwarding"]
            if state is not None:
                assert state == forwarding
            state = forwarding
            sample = next(
                r for r in rows[1:] if r["mode"] == "hash" and r["seed"] == seed
            )
            observed = {
                (e["link"], e["from"], e["to"]): e
                for e in replay["measurement"]["directional_load"]
            }
            scale = Fraction(
                case["demand_scale"]["numerator"], case["demand_scale"]["denominator"]
            )
            for e, d in zip(header["edges"], sample["loads"]):
                load = observed[e["link"], e["from"], e["to"]]["demand"]
                assert Fraction(load["numerator"], load["denominator"]) == d * scale
            replays += 1
        pairs = defaultdict(lambda: [Fraction(0), Fraction(0)])
        for f in case["flows"]:
            d = f["demand"] * scale
            pairs[f["src"], f["dst"]][0] += d
            pairs[f["src"], f["dst"]][1] += d * d
        means, variances = defaultdict(Fraction), defaultdict(Fraction)
        for (src, dst), (demand, squares) in pairs.items():
            first, second = defaultdict(Fraction), defaultdict(Fraction)
            mass = Fraction(0)
            for path, p in paths(state, src, "spray", dst):
                mass += p
                path_count += 1
                for e, n in Counter(path).items():
                    first[e] += p * n
                    second[e] += p * n * n
            assert mass == 1
            for e, m in first.items():
                means[e] += demand * m
                variances[e] += squares * (second[e] - m * m)
        for e in header["edges"]:
            edge = (e["link"], e["from"], e["to"])
            cap = e["capacity"]
            for key, value in [
                ("mean", float(means[edge] / cap)),
                ("variance", float(variances[edge] / cap**2)),
            ]:
                max_error = max(max_error, abs(value - e[key]))
                assert math.isclose(value, e[key], rel_tol=1e-9, abs_tol=1e-12), (
                    name,
                    edge,
                    key,
                    value,
                    e[key],
                )
        count += 1
    # One complete two-mode schedule is independently repeated byte-for-byte.
    name = CASES[0]
    replay = subprocess.check_output(
        [
            str(args.binary),
            "realization",
            str(args.directory / "requests" / f"{name}.json"),
        ]
    )
    assert replay == gzip.decompress(
        (args.directory / "observations" / f"{name}.jsonl.gz").read_bytes()
    )
    print(
        json.dumps(
            {
                "cases": count,
                "enumerated_paths": path_count,
                "full_hash_case_replays": replays,
                "maximum_absolute_error": max_error,
                "byte_identical_realization_replay": 1024,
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
