"""Read-only Linux scheduler sampling of a live campaign; no ptrace or signals.

Operational timings only. Does not modify campaign sources, processes or artifacts.
"""

import argparse
import json
import os
import statistics
import subprocess
import time
from collections import Counter
from pathlib import Path


def fields(path):
    return {
        k: int(v) for k, v in (line.split() for line in path.read_text().splitlines())
    }


def task(path):
    parts = (path / "stat").read_text().rsplit(") ", 1)[1].split()
    return {
        "state": parts[0],
        "cpu_ticks": int(parts[11]) + int(parts[12]),
        "wait": (path / "wchan").read_text().strip(),
        "name": (path / "comm").read_text().strip(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--seconds", type=int, default=45)
    args = parser.parse_args()
    raw = subprocess.check_output(
        [
            "systemctl",
            "--user",
            "show",
            "spraypoint-regime-v1.service",
            "-p",
            "MainPID",
            "-p",
            "ControlGroup",
            "-p",
            "InvocationID",
        ],
        text=True,
    )
    state = dict(line.split("=", 1) for line in raw.splitlines())
    pid = int(state["MainPID"])
    if pid <= 0:
        raise ValueError("campaign is not running")
    proc = Path(f"/proc/{pid}")
    group = Path("/sys/fs/cgroup") / state["ControlGroup"].lstrip("/")
    before = fields(group / "cpu.stat")
    main_before = task(proc)
    start = time.monotonic()
    samples = []
    thread_counts, process_counts = Counter(), Counter()
    errors = 0
    while time.monotonic() - start < args.seconds:
        observed = {"time": time.monotonic() - start, "threads": [], "processes": []}
        for path in (proc / "task").iterdir():
            try:
                row = task(path) | {"tid": int(path.name)}
            except (FileNotFoundError, ProcessLookupError):
                errors += 1
                continue
            observed["threads"].append(row)
            if int(path.name) != pid:
                thread_counts[(row["state"], row["wait"])] += 1
        for child in (group / "cgroup.procs").read_text().split():
            if int(child) == pid:
                continue
            try:
                row = task(Path(f"/proc/{child}")) | {"pid": int(child)}
            except (FileNotFoundError, ProcessLookupError):
                errors += 1
                continue
            observed["processes"].append(row)
            process_counts[(row["name"], row["state"], row["wait"])] += 1
        samples.append(observed)
        time.sleep(0.25)
    elapsed = time.monotonic() - start
    after = fields(group / "cpu.stat")
    main_after = task(proc)
    total_cpu = (after["usage_usec"] - before["usage_usec"]) / 1e6
    main_cpu = (main_after["cpu_ticks"] - main_before["cpu_ticks"]) / os.sysconf(
        "SC_CLK_TCK"
    )
    counts = [len(s["processes"]) for s in samples]
    summary = {
        "elapsed_seconds": elapsed,
        "samples": len(samples),
        "cgroup_cpu_seconds": total_cpu,
        "average_cores": total_cpu / elapsed,
        "python_cpu_seconds": main_cpu,
        "python_average_cores": main_cpu / elapsed,
        "non_coordinator_cpu_seconds": total_cpu - main_cpu,
        "throttled_usec_delta": after["throttled_usec"] - before["throttled_usec"],
        "concurrent_children_mean": statistics.mean(counts),
        "concurrent_children_max": max(counts),
        "worker_observations": [
            {"state": s, "wait": w, "count": n}
            for (s, w), n in thread_counts.most_common()
        ],
        "child_observations": [
            {"name": name, "state": s, "wait": w, "count": n}
            for (name, s, w), n in process_counts.most_common()
        ],
        "exited_during_read": errors,
    }
    args.output.mkdir(parents=True, exist_ok=False)
    with (args.output / "observations.json").open("x") as stream:
        json.dump(
            {"service": state, "summary": summary, "samples": samples},
            stream,
            sort_keys=True,
        )
        stream.write("\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
