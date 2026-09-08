"""Profile completed validation jobs in isolated scratch caches; no live writes.

Compare warm-measurement and fresh-measurement paths using unchanged campaign
code plus its activated flat CPU binary. Both must reproduce archived job bytes.
"""

import argparse
import cProfile
import io
import json
import pstats
import re
import subprocess
import sys
import time
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "analysis"))
import regime_campaign as o


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    source = ROOT / "target/regime-v1"
    config, catalog = o.frozen(source, source / "bin/spraypoint-experiments")
    progress = subprocess.check_output(
        [
            "journalctl",
            "--user",
            "-u",
            "spraypoint-regime-v1.service",
            "-g",
            "validation:",
            "-n",
            "1",
            "-o",
            "cat",
            "--no-pager",
        ],
        text=True,
    )
    completed = int(re.search(r"validation: (\d+)/", progress).group(1))
    tail = deque(maxlen=64)
    for index, job in enumerate(
        o.jobs(config, catalog, "validation", o.read(source / "selection.json"))
    ):
        if index >= completed:
            break
        tail.append(job)
    selected, seen = [], set()
    for job in tail:
        saved = o.get_job(source, job)
        if saved["status"] == "supported" and saved["measurement"] not in seen:
            selected.append((job, saved))
            seen.add(saved["measurement"])
        if len(selected) == 8:
            break
    if not selected:
        raise ValueError("no supported completed jobs in bounded panel")
    args.output.mkdir(parents=True, exist_ok=False)
    write, invoke = o.write, o.invoke
    flat = source / "executors/flat-cpu-v1/spraypoint-flat-cpu"
    activation = o.read(source / "executors/flat-cpu-v1/activation.json")
    if o.base.sha(flat) != activation["binary_sha256"]:
        raise ValueError("activated binary changed")
    report = {"source_jobs": [saved["job"] for _, saved in selected], "variants": {}}
    for kind in ["warm", "fresh"]:
        scratch = args.output.resolve() / kind
        scratch.mkdir()
        for name in ["jobs", "locks"]:
            (scratch / name).mkdir()
        for name in ["graphs", "traffic", "constructions", "measurements"]:
            if name == "measurements" and kind == "fresh":
                (scratch / name).mkdir()
            else:
                (scratch / name).symlink_to(source / name, target_is_directory=True)

        def guarded_write(path, value, scratch=scratch, kind=kind):
            allowed = [scratch / "jobs"] + (
                [scratch / "measurements"] if kind == "fresh" else []
            )
            if path.parent not in allowed:
                raise ValueError(
                    f"refusing diagnostic write outside scratch outputs: {path}"
                )
            write(path, value)

        def flat_invoke(binary, command, value=None, *args, lines=False):
            if command != "realization-batch":
                raise ValueError(f"unexpected calculator request: {command}")
            return invoke(flat, command, value, *args, lines=lines)

        o.write, o.invoke = guarded_write, flat_invoke
        profiler = cProfile.Profile()
        start = time.monotonic()
        try:
            profiler.enable()
            for job, saved in selected:
                result = o.run_job(
                    scratch, source / "bin/spraypoint-experiments", config, catalog, job
                )
                if o.encoded(result) != o.encoded(saved):
                    raise ValueError("scratch replay differs from archived job")
            profiler.disable()
        finally:
            o.write, o.invoke = write, invoke
        elapsed = time.monotonic() - start
        stream = io.StringIO()
        pstats.Stats(profiler, stream=stream).sort_stats("cumulative").print_stats(35)
        result = {
            "jobs": len(selected),
            "elapsed_profiled_seconds": elapsed,
            "exact_job_match": True,
            "profile": stream.getvalue(),
        }
        report["variants"][kind] = result
        print(json.dumps({"kind": kind, **result}), flush=True)
    o.frozen(source, source / "bin/spraypoint-experiments")
    write(args.output / "report.json", report)


if __name__ == "__main__":
    main()
