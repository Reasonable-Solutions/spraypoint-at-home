"""Explicit flat-CPU execution amendment; the frozen scientific pipeline is unchanged.

Validate archived batches before activation. Resume intercepts only realization-batch;
all other commands, freeze guards, cache keys and scientific output stay original.
"""

import argparse
import fcntl
import hashlib
import json
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "analysis"))
import regime_campaign as campaign


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sources():
    files = list((ROOT / "experiments/gpu/src").rglob("*.rs"))
    files += [ROOT / f"experiments/gpu/{p}" for p in ["Cargo.toml", "Cargo.lock"]]
    files += sorted((ROOT / "experiments/flat-cpu").glob("*.py"))
    return {str(p.relative_to(ROOT)): sha(p) for p in sorted(files)}


def batch_for(out, job_id):
    job = campaign.read(out / "jobs" / f"{job_id}.json.gz")
    construction = campaign.read(out / job["construction"])
    saved = campaign.read(out / job["measurement"])
    batch = {
        "version": 1,
        "compact": True,
        "requests": [
            {
                "version": 1,
                "case": construction["case"] | w,
                "sampling": saved["sampling"],
            }
            for w in saved["workloads"]
        ],
    }
    return job, saved, batch


def validate(out, build):
    oracle = out / "bin/spraypoint-experiments"
    config, catalog = campaign.frozen(out, oracle)
    identity = sources()
    binary_digest = sha(build)
    # Predetermined archived witnesses, plus first supported discovery examples
    # across size/family/routing. Selection is not based on timing or load outcome.
    selected = [
        "87a52ef77d4373e532fde03fdfd9279ed8a30191d4bce57623473f0165fc85bb",
        "241a0d11b51e00892fec760623c63f87f04475caa5e9f0aa2ce161355cd12328",
        "c91037698cdd3eafd38cd79187f6addfdcc4363909fffedd6ef2408c4b1feeca",
        "477c8feb0ff3e2385943d7777accdf68fb8fda74252c6580d1b8d0005a7c6001",
    ]
    seen = set()
    for job in campaign.jobs(config, catalog, "discovery"):
        row = catalog[job["graph"]]
        key = (row["n"], row["family"], job["routing"])
        if row["n"] not in [8, 64, 256] or key in seen or job["state"] != "intact":
            continue
        path = campaign.job_path(out, job)
        if path.exists() and campaign.read(path)["status"] == "supported":
            seen.add(key)
            selected.append(path.name.removesuffix(".json.gz"))
    selected = list(dict.fromkeys(selected))
    results = []
    for job_id in selected:
        job, saved, batch = batch_for(out, job_id)
        start = time.monotonic()
        actual = campaign.invoke(build, "realization-batch", batch, lines=True)
        elapsed = time.monotonic() - start
        projected = campaign.measurement_artifact(
            job["forwarding_digest"],
            saved["workloads"],
            saved["sampling"],
            actual,
        )
        if projected != saved:
            raise ValueError(f"flat CPU archive mismatch: {job_id}")
        result = {
            "job": job_id,
            "metadata": job["job"],
            "archive_equal": True,
            "batch_digest": campaign.protocol.digest(batch),
            "measurement_sha256": sha(out / job["measurement"]),
            "samples": sum(r["record"]["kind"] == "compact_sample" for r in actual),
            "flat_batch_seconds": elapsed,
        }
        # Full batch timing and full headers/records differential on n=256 witness.
        if job_id == selected[3]:
            start = time.monotonic()
            reference = campaign.invoke(oracle, "realization-batch", batch, lines=True)
            result["original_batch_seconds"] = time.monotonic() - start
            if actual != reference:
                raise ValueError("full original batch differs")
            result["full_reference_equal"] = True
        results.append(result)
        print(json.dumps(result), flush=True)
    campaign.frozen(out, oracle)
    if identity != sources() or sha(build) != binary_digest:
        raise ValueError("executor changed during validation")
    folder = out / "executors/flat-cpu-v1"
    folder.mkdir(parents=True, exist_ok=True)
    binary = folder / "spraypoint-flat-cpu"
    if binary.exists():
        if sha(binary) != binary_digest:
            raise ValueError("refusing to replace a different executor")
    else:
        shutil.copy2(build, binary)
    receipt = {
        "version": 1,
        "executor": "flat-cpu-v1",
        "sources": identity,
        "binary_sha256": binary_digest,
        "plan_sha256": sha(out / "plan.json"),
        "oracle_sha256": sha(oracle),
        "validation": results,
        "scope": "Only realization interpreter changes; original routing, moments, protocol, seeds, cache keys and frozen guards retained. No GPU.",
    }
    campaign.write(folder / "activation.json", receipt)
    print(
        f"Validated {sum(r['samples'] for r in results)} samples in {len(results)} archived batches; activation recorded.",
        flush=True,
    )


def install(out):
    folder = out / "executors/flat-cpu-v1"
    receipt_path = folder / "activation.json"
    receipt = campaign.read(receipt_path)
    binary = folder / "spraypoint-flat-cpu"
    oracle = out / "bin/spraypoint-experiments"
    campaign.frozen(out, oracle)
    if (
        receipt["sources"] != sources()
        or receipt["binary_sha256"] != sha(binary)
        or receipt["plan_sha256"] != sha(out / "plan.json")
        or receipt["oracle_sha256"] != sha(oracle)
    ):
        raise ValueError(
            "flat CPU activation identity changed; explicit revalidation required"
        )
    if not receipt["validation"] or not all(
        r["archive_equal"] for r in receipt["validation"]
    ):
        raise ValueError("missing successful validation")

    def binary_stamp():
        s = binary.stat()
        return s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns

    stat = binary_stamp()
    original = campaign.invoke
    receipt_digest = sha(receipt_path)

    def invoke(calculator, command, value=None, *args, lines=False):
        if command != "realization-batch":
            return original(calculator, command, value, *args, lines=lines)
        if args or not lines or value is None or binary_stamp() != stat:
            raise ValueError("unexpected invocation or executor binary changed")
        start = time.monotonic()
        records = original(binary, command, value, lines=True)
        key = campaign.protocol.digest(value)
        # Immutable per-batch provenance, separate from scientific measurements.
        campaign.write(
            folder / "batches" / f"{key}.json.gz",
            {
                "activation_sha256": receipt_digest,
                "batch_digest": key,
                "records_digest": campaign.protocol.digest(records),
            },
        )
        print(
            json.dumps(
                {
                    "executor": "flat-cpu-v1",
                    "batch": key,
                    "seconds": time.monotonic() - start,
                }
            ),
            flush=True,
        )
        return records

    campaign.invoke = invoke
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    campaign.write(
        folder / "runs" / f"{stamp}.json",
        {
            "activation_sha256": receipt_digest,
            "argv": sys.argv,
            "existing_job_checkpoints": sum(
                1 for _ in (out / "jobs").glob("*.json.gz")
            ),
        },
    )


def main():
    if len(sys.argv) < 3:
        raise SystemExit(
            "usage: campaign.py validate|all|discovery|... DIRECTORY [campaign options]"
        )
    out = Path(sys.argv[2]).resolve()
    # Serializes this amended coordinator and validation. The original runner
    # must not be launched concurrently, just as before this amendment.
    with (out / "locks/flat-cpu-coordinator").open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if sys.argv[1] == "validate":
            parser = argparse.ArgumentParser()
            parser.add_argument("command")
            parser.add_argument("directory")
            parser.add_argument(
                "--build",
                type=Path,
                default=ROOT / "target/flat-cpu-v1/release/spraypoint-flat-cpu",
            )
            args = parser.parse_args()
            validate(out, args.build.resolve())
        else:
            install(out)
            campaign.main()


if __name__ == "__main__":
    main()
