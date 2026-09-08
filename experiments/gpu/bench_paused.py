"""Repeat the existing GPU/flat-CPU benchmark without the background campaign.

Runs the unchanged, previously verified binary and requests serially. Captures
environment and content hashes; does not stop unrelated applications or change
CPU affinity, power policy, the running campaign's sources, or its checkpoints.
"""

import argparse
import hashlib
import json
import os
import statistics
import subprocess
from datetime import datetime, timezone
from pathlib import Path


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, value):
    with path.open("x") as stream:
        json.dump(value, stream, indent=2, sort_keys=True)
        stream.write("\n")


def environment():
    state = subprocess.check_output(
        [
            "systemctl",
            "--user",
            "show",
            "spraypoint-regime-v1.service",
            "-p",
            "ActiveState",
            "-p",
            "MainPID",
        ],
        text=True,
    ).strip()
    if "ActiveState=inactive" not in state or "MainPID=0" not in state:
        raise RuntimeError(f"campaign is not stopped: {state}")
    return {
        "utc": datetime.now(timezone.utc).isoformat(),
        "campaign": state,
        "load_average": list(os.getloadavg()),
        "power": {
            str(p): p.read_text().strip()
            for pattern in [
                "/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor",
                "/sys/firmware/acpi/platform_profile",
                "/sys/class/power_supply/*/online",
            ]
            for p in Path("/").glob(pattern.lstrip("/"))
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--repetitions", type=int, default=11)
    parser.add_argument("--reverse", action="store_true", help="reverse size and strategy order")
    args = parser.parse_args()
    if not 3 <= args.repetitions <= 100:
        parser.error("repetitions must be 3..100")
    binary = Path("target/gpu-probe/release/spraypoint-gpu-probe").resolve()
    previous = Path("target/gpu-bench-v3")
    baseline_receipt = json.loads(Path("experiments/gpu/evidence.json").read_bytes())
    binary_digest = sha(binary)
    if binary_digest != baseline_receipt["binary_sha256"]:
        raise RuntimeError("binary differs from the verified v3 benchmark")
    start = environment()
    args.output.mkdir(parents=True, exist_ok=False)
    write(args.output / "start.json", start | {"binary_sha256": binary_digest})
    rows = []
    for n in [256, 64, 16, 8] if args.reverse else [8, 16, 64, 256]:
        for routing in ["spraypoint", "ecmp"] if args.reverse else ["ecmp", "spraypoint"]:
            label = f"n{n}-{routing}"
            request = previous / f"{label}-request.json"
            original = json.loads((previous / f"{label}-result.json").read_bytes())
            before = environment()
            print(f"{label}: {args.repetitions} repetitions", flush=True)
            result = json.loads(
                subprocess.check_output(
                    [str(binary), "verify", str(request), str(args.repetitions)]
                )
            )
            after = environment()
            for key in [
                "request_digest",
                "sample_digest",
                "kernel_digest",
                "gpu_layout",
                "device",
                "driver",
            ]:
                if result[key] != original[key]:
                    raise RuntimeError(f"{label}: {key} changed")
            if not result["exact_match"] or sha(binary) != binary_digest:
                raise RuntimeError("equivalence or binary identity changed")
            times = {
                "flat_cpu": result["flat_cpu_seconds"],
                "gpu": result["gpu_upload_dispatch_readback_seconds"],
                "tracer": result["tracer_seconds"],
            }
            summary = {
                k: {
                    "median_ms": statistics.median(v) * 1000,
                    "minimum_ms": min(v) * 1000,
                    "maximum_ms": max(v) * 1000,
                }
                for k, v in times.items()
            }
            row = {
                "case": label,
                "n": n,
                "routing": routing,
                "times": summary,
                "gpu_over_flat_cpu": statistics.median(times["gpu"])
                / statistics.median(times["flat_cpu"]),
                "prior_gpu_over_flat_cpu": 1 / original["median_flat_cpu_over_gpu"],
                "request_file": str(request),
                "request_sha256": sha(request),
                "before": before,
                "after": after,
                "result": result,
            }
            write(args.output / f"{label}-result.json", row)
            rows.append(row)
            print(
                json.dumps(
                    {
                        "case": label,
                        "times": summary,
                        "gpu_over_flat_cpu": row["gpu_over_flat_cpu"],
                    }
                ),
                flush=True,
            )
    report = {
        "version": 1,
        "repetitions": args.repetitions,
        "reverse": args.reverse,
        "binary_sha256": binary_digest,
        "runner_sha256": sha(Path(__file__)),
        "start": start,
        "end": environment(),
        "cases": rows,
        "conditions": "Campaign stopped at every case boundary. Other desktop activity, CPU/GPU clocks and thermal state uncontrolled. Same verified binary, kernels, requests, and exact sample digests as v3. GPU timing includes upload, dispatch, readback and CPU reduction; CPUs are single-threaded. Raw binary's hardcoded scope text mentions campaign contention, but the recorded service state supersedes that historical label. This measures prepared realization batches, not total campaign throughput.",
    }
    write(args.output / "report.json", report)
    print("Benchmark complete; campaign remains stopped.", flush=True)


if __name__ == "__main__":
    main()
