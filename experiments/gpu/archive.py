"""Read-only access to a completed campaign job; write separate GPU replay evidence.

No imports from or edits to the running campaign. Checks actual archived integer
loads' digests, exact peaks, delivery and hop work, not only today's CPU interpreter.
"""

import argparse
import gzip
import hashlib
import json
import subprocess
from fractions import Fraction
from pathlib import Path

import blake3


def read(path):
    raw = path.read_bytes()
    return json.loads(gzip.decompress(raw) if path.suffix == ".gz" else raw)


def encoded(value):
    return (
        json.dumps(value, separators=(",", ":"), ensure_ascii=False) + "\n"
    ).encode()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("campaign", type=Path)
    parser.add_argument("job")
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--binary",
        type=Path,
        default=Path("target/gpu-probe/release/spraypoint-gpu-probe"),
    )
    args = parser.parse_args()
    if len(args.job) != 64 or any(c not in "0123456789abcdef" for c in args.job):
        parser.error("job must be a lowercase SHA256 digest")
    campaign = args.campaign.resolve()

    def child(path):
        target = (campaign / path).resolve()
        if not target.is_relative_to(campaign):
            raise ValueError("archive reference escapes campaign")
        return target

    job = read(child(f"jobs/{args.job}.json.gz"))
    if job["status"] != "supported":
        raise ValueError("a supported, completed job is required")
    construction = read(child(job["construction"]))
    measurement = read(child(job["measurement"]))
    if measurement["forwarding_digest"] != job["forwarding_digest"]:
        raise ValueError("archive FIB reference mismatch")
    args.output.mkdir(parents=True, exist_ok=False)
    counts = []
    for index, workload in enumerate(measurement["workloads"]):
        request = {
            "version": 1,
            "case": construction["case"] | workload,
            "sampling": measurement["sampling"],
        }
        path = args.output / f"request-{index}.json"
        path.write_bytes(encoded(request))
        raw = subprocess.check_output(
            [str(args.binary.resolve()), "samples", str(path)]
        )
        samples = [json.loads(line) for line in raw.splitlines()]
        records = [r["record"] for r in measurement["records"] if r["request"] == index]
        headers = [r for r in records if r["kind"] == "header"]
        if (
            len(headers) != 1
            or headers[0]["forwarding_digest"] != job["forwarding_digest"]
        ):
            raise ValueError("archive header mismatch")
        capacities = [e["capacity"] for e in headers[0]["edges"]]
        expected = [r for r in records if r["kind"] == "compact_sample"]
        if len(samples) != len(expected):
            raise ValueError("sample count differs")
        for actual, saved in zip(samples, expected):
            if len(actual["loads"]) != len(capacities):
                raise ValueError("load vector length differs")
            peak = max(Fraction(n, d) for n, d in zip(actual["loads"], capacities))
            if peak != Fraction(**saved["peak_raw_utilization"]):
                raise ValueError("peak differs")
            if (
                blake3.blake3(encoded(actual["loads"])).hexdigest()
                != saved["loads_digest"]
            ):
                raise ValueError("load vector digest differs")
            for key in ["mode", "seed", "delivered_raw", "hop_work_raw"]:
                if actual[key] != saved[key]:
                    raise ValueError(f"{key} differs")
        (args.output / f"samples-{index}.jsonl").write_bytes(raw)
        counts.append(len(samples))
    report = {
        "version": 1,
        "job": args.job,
        "job_metadata": job["job"],
        "forwarding_digest": job["forwarding_digest"],
        "samples_per_workload": counts,
        "exact_archive_match": True,
        "binary_sha256": hashlib.sha256(args.binary.read_bytes()).hexdigest(),
    }
    (args.output / "verification.json").write_bytes(encoded(report))
    print(json.dumps(report))


if __name__ == "__main__":
    main()
