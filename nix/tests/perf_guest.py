"""Bounded guest-side iperf jobs; not a dataplane implementation."""

import json
from pathlib import Path
import subprocess
import sys
import time


def snapshot():
    return {
        name: Path(f"/proc/{name}").read_text()
        for name in ["stat", "softirqs", "net/dev"]
    }


def run(job):
    root = Path("/tmp/perf")
    root.mkdir(exist_ok=True)
    (root / "ready").touch()
    deadline = time.monotonic() + 30
    while not Path(job["start_barrier"]).exists():
        if time.monotonic() > deadline:
            raise TimeoutError("traffic start barrier was not released")
        time.sleep(0.01)
    before = snapshot()
    processes = []
    for flow in job["flows"]:
        args = [
            "taskset",
            "-c",
            "0",
            "ip",
            "netns",
            "exec",
            job["namespace"],
            "iperf3",
            "-c",
            flow["address"],
            "-p",
            str(flow["port"]),
            "-J",
            "-P",
            "8",
            "-t",
            "10",
            "-O",
            "2",
        ]
        if job["protocol"] == "udp":
            args += ["-u", "-l", str(job["payload"]), "-b", str(job["rate_per_stream"])]
        output = open(root / f"flow-{flow['dst']}.json", "w")
        error = open(root / f"flow-{flow['dst']}.stderr", "w")
        processes.append(
            (flow, subprocess.Popen(args, stdout=output, stderr=error), output, error)
        )
    started = time.monotonic()
    errors = []
    for flow, process, output, error in processes:
        try:
            code = process.wait(timeout=max(1, 60 - (time.monotonic() - started)))
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            code = -1
        output.close()
        error.close()
        if code:
            errors.append({"dst": flow["dst"], "code": code})
    result = {
        "job": job,
        "before": before,
        "after": snapshot(),
        "elapsed": time.monotonic() - started,
        "errors": errors,
        "flows": [
            {
                "dst": f["dst"],
                "iperf": json.loads((root / f"flow-{f['dst']}.json").read_text()),
            }
            for f in job["flows"]
        ],
    }
    (root / "result.json").write_text(json.dumps(result) + "\n")
    if errors:
        raise RuntimeError(errors)


if __name__ == "__main__":
    run(json.loads(Path(sys.argv[1]).read_text()))
