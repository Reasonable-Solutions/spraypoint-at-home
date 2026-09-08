"""Export and verify deterministic, size-bounded realization study artifacts."""

import argparse
import gzip
import hashlib
import json
from pathlib import Path

import allocation_replication as base
import realization_gap as study


def encoded(value):
    return (
        json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n"
    ).encode()


def export(source, output):
    output.mkdir(parents=True, exist_ok=False)
    for folder in ["requests", "observations", "cases", "comparisons"]:
        (output / folder).mkdir()
    for name in ["plan.json", "selection.json"]:
        with (output / name).open("xb") as f:
            f.write((source / name).read_bytes())
    report = study.read(source / "report.json")
    report["case_shards"] = {}
    for name, case in report.pop("cases").items():
        path = f"cases/{name}.json"
        base.write(output / path, case)
        report["case_shards"][name] = path
        with (output / "requests" / f"{name}.json.gz").open("xb") as f:
            f.write(
                gzip.compress(
                    (source / "requests" / f"{name}.json").read_bytes(), mtime=0
                )
            )
        with (output / "observations" / f"{name}.jsonl.gz").open("xb") as f:
            f.write((source / "observations" / f"{name}.jsonl.gz").read_bytes())
    comparisons = report.pop("comparisons")
    report["comparison_shards"] = []
    # Original comparison order is family-first, then routing/h/matrix/sizes/mode.
    for family in sorted({r["family"] for r in comparisons}):
        path = f"comparisons/{family}.json"
        base.write(output / path, [r for r in comparisons if r["family"] == family])
        report["comparison_shards"].append(path)
    base.write(output / "report.json", report)
    verify(source, output)


def verify(source, output):
    plan = study.read(output / "plan.json")
    assert plan["source_sha256"] == study.identity()
    assert plan["binary_sha256"] == base.sha(
        Path("target/release/spraypoint-experiments")
    )
    for name in ["plan.json", "selection.json"]:
        assert (output / name).read_bytes() == (source / name).read_bytes()
    assert base.sha(output / "selection.json") == plan["selection_sha256"]
    report = study.read(output / "report.json")
    report["cases"] = {
        name: study.read(output / path)
        for name, path in report.pop("case_shards").items()
    }
    report["comparisons"] = [
        r for path in report.pop("comparison_shards") for r in study.read(output / path)
    ]
    # Original analysis stores winner indices as integer keys; JSON parsing
    # makes them strings. Restore numeric sorting for exact byte reconstruction.
    for case in report["cases"].values():
        for mode in case.get("modes", {}).values():
            mode["winner_counts"] = {
                int(k): v for k, v in mode["winner_counts"].items()
            }
    assert encoded(report) == (source / "report.json").read_bytes()
    assert (source / "report.json").read_bytes() == (
        source / "replay-report.json"
    ).read_bytes()
    count = 0
    for name, spec in plan["requests"].items():
        stem = Path(name).stem
        raw = gzip.decompress((output / "requests" / (name + ".gz")).read_bytes())
        assert raw == (source / "requests" / name).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == spec["sha256"]
        assert (
            gzip.compress(raw, mtime=0)
            == (output / "requests" / (name + ".gz")).read_bytes()
        )
        path = output / "observations" / (stem + ".jsonl.gz")
        assert path.read_bytes() == (source / "observations" / path.name).read_bytes()
        raw_observation = gzip.decompress(path.read_bytes())
        assert gzip.compress(raw_observation, mtime=0) == path.read_bytes()
        header, samples = study.validate(
            [json.loads(l) for l in raw_observation.splitlines()], json.loads(raw)
        )
        assert header["graph_digest"] == spec["graph"]
        assert report["cases"][stem]["header"] == header
        assert report["observation_sha256"][path.name] == base.sha(path)
        count += len(samples)
    assert count == 65536
    print(
        json.dumps(
            {
                "verified_realizations": count,
                "cases": len(report["cases"]),
                "report_reconstruction": "byte-identical",
                "analysis_replay": "byte-identical",
                "compression": "deterministic",
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["export", "verify"])
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    {"export": export, "verify": verify}[args.command](args.source, args.output)
