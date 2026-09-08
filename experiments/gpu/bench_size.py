"""Extend the paused benchmark to a new size using the unchanged verified binaries."""

import argparse
import json
import statistics
import subprocess
from pathlib import Path

from bench_paused import environment, sha, write


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--n", type=int, default=512)
    parser.add_argument("--repetitions", type=int, default=11)
    args = parser.parse_args()
    if not 8 <= args.n <= 1024 or args.n % 2 or not 3 <= args.repetitions <= 100:
        parser.error("require even n=8..1024 and repetitions=3..100")
    oracle = Path("target/regime-v1/bin/spraypoint-experiments").resolve()
    binary = Path("target/gpu-probe/release/spraypoint-gpu-probe").resolve()
    plan = json.loads(Path("target/regime-v1/plan.json").read_bytes())
    evidence = json.loads(Path("experiments/gpu/evidence.json").read_bytes())
    if (
        sha(oracle) != plan["implementation"]["binary_sha256"]
        or sha(binary) != evidence["binary_sha256"]
    ):
        raise RuntimeError("verified binaries changed")
    start = environment()
    args.output.mkdir(parents=True, exist_ok=False)
    write(args.output / "start.json", start)

    def invoke(*command, value=None):
        return json.loads(
            subprocess.check_output(
                [str(oracle), *command],
                input=None if value is None else json.dumps(value).encode(),
            )
        )

    def request(n, routing):
        graph = invoke(
            "generate",
            "--family",
            "regular",
            "--n",
            str(n),
            "--degree",
            "6",
            "--seed",
            "11",
        )["graph"]
        allocation = {
            "version": 1,
            "graph": graph,
            "routing_seeds": [11],
            "traffic_seeds": [19],
            "flow_seeds": [23],
            "flow_counts": [4],
            "include_construction": False,
        }
        # Existing allocation schedule: two SprayPoint treatments precede SPF-ECMP;
        # index 8 is its permutation case. Verified against an existing n=256 fixture.
        case = invoke("allocation-case", "/dev/stdin", "8", value=allocation)
        if case["routing"] != "spf_ecmp" or len(case["flows"]) != 4 * n:
            raise RuntimeError("allocation schedule changed")
        case["routing"] = routing
        case["params"] = {"p": 2, "h": 2, "levels": 1, "design_degree": 6}
        sampling = json.loads(
            Path("target/gpu-bench-v3/n256-spraypoint-request.json").read_bytes()
        )["sampling"]
        return {"version": 1, "case": case, "sampling": sampling}

    for routing in ["spf_ecmp", "spraypoint"]:
        label = "ecmp" if routing == "spf_ecmp" else routing
        control = json.loads(
            Path(f"target/gpu-bench-v3/n256-{label}-request.json").read_bytes()
        )
        if request(256, routing) != control:
            raise RuntimeError("fixture generation differs from the n=256 control")
    paths = {}
    for routing in ["spf_ecmp", "spraypoint"]:
        paths[routing] = args.output / f"n{args.n}-{routing}-request.json"
        write(paths[routing], request(args.n, routing))
    rows = []
    for pass_index, order in enumerate(
        [["spf_ecmp", "spraypoint"], ["spraypoint", "spf_ecmp"]]
    ):
        for routing in order:
            before = environment()
            print(
                f"pass {pass_index + 1}: n={args.n} {routing}, {args.repetitions} repetitions",
                flush=True,
            )
            result = json.loads(
                subprocess.check_output(
                    [str(binary), "verify", str(paths[routing]), str(args.repetitions)]
                )
            )
            after = environment()
            if not result["exact_match"] or sha(binary) != evidence["binary_sha256"]:
                raise RuntimeError("equivalence or binary identity failed")
            prior = next((r["result"] for r in rows if r["routing"] == routing), None)
            if prior and any(
                prior[k] != result[k]
                for k in [
                    "sample_digest",
                    "request_digest",
                    "kernel_digest",
                    "device",
                    "driver",
                ]
            ):
                raise RuntimeError("repeated run identity differs")
            row = {
                "routing": routing,
                "pass": pass_index + 1,
                "before": before,
                "after": after,
                "request_sha256": sha(paths[routing]),
                "result": result,
            }
            write(args.output / f"{routing}-pass{pass_index + 1}-result.json", row)
            rows.append(row)
            print(
                json.dumps(
                    {
                        "routing": routing,
                        "pass": pass_index + 1,
                        "flat_ms": statistics.median(result["flat_cpu_seconds"]) * 1000,
                        "gpu_ms": statistics.median(
                            result["gpu_upload_dispatch_readback_seconds"]
                        )
                        * 1000,
                        "tracer_ms": statistics.median(result["tracer_seconds"]) * 1000,
                    }
                ),
                flush=True,
            )
    summary = {}
    for routing in paths:
        selected = [r["result"] for r in rows if r["routing"] == routing]
        flat = [t for r in selected for t in r["flat_cpu_seconds"]]
        gpu = [t for r in selected for t in r["gpu_upload_dispatch_readback_seconds"]]
        tracer = [t for r in selected for t in r["tracer_seconds"]]
        summary[routing] = {
            "flat_cpu_ms": statistics.median(flat) * 1000,
            "gpu_ms": statistics.median(gpu) * 1000,
            "tracer_ms": statistics.median(tracer) * 1000,
            "gpu_over_flat_cpu": statistics.median(gpu) / statistics.median(flat),
            "gpu_faster_pairs": sum(g < c for g, c in zip(gpu, flat)),
            "repetitions": len(flat),
            "flat_range_ms": [min(flat) * 1000, max(flat) * 1000],
            "gpu_range_ms": [min(gpu) * 1000, max(gpu) * 1000],
        }
    report = {
        "version": 1,
        "n": args.n,
        "degree": 6,
        "graph_seed": 11,
        "params": {"p": 2, "h": 2, "levels": 1},
        "fixture_256_control_equal": True,
        "binary_sha256": sha(binary),
        "oracle_sha256": sha(oracle),
        "runner_sha256": sha(Path(__file__)),
        "start": start,
        "end": environment(),
        "rows": rows,
        "summary": summary,
        "scope": "Same bounded GPU dispatch and exact checks as paused-v1/v2. Single-thread CPU; GPU includes upload, readback and CPU reduction. Prepared realization timings, not campaign throughput. Campaign stopped; other apps, clocks and thermals uncontrolled. One graph/traffic fixture, two reversed-order passes.",
    }
    write(args.output / "report.json", report)
    print(json.dumps(summary), flush=True)


if __name__ == "__main__":
    main()
