"""Capture small benchmark/replay receipts and content identities, without copying raw datasets."""

import argparse
import hashlib
import json
import subprocess
from pathlib import Path


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("artifacts", nargs="+", type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    prototype = root / "experiments/gpu"
    plan_path = root / "target/regime-v1/plan.json"
    plan = json.loads(plan_path.read_bytes())
    changed = [
        p
        for p, digest in plan["implementation"]["sources"].items()
        if sha(root / p) != digest
    ]
    if changed:
        raise ValueError(f"campaign source changes detected: {changed}")
    receipts = {}
    for folder in args.artifacts:
        files = (
            sorted(folder.glob("*-result.json"))
            + sorted(folder.glob("verification.json"))
            + sorted(folder.glob("device.json"))
            + sorted(folder.glob("failure.json"))
        )
        for path in files:
            receipts[str(path)] = {
                "sha256": sha(path),
                "data": json.loads(path.read_bytes()),
            }
    files = [
        p
        for p in prototype.rglob("*")
        if p.is_file()
        and p.suffix in [".rs", ".cl", ".toml", ".lock", ".nix", ".py", ".sh"]
    ]
    result = {
        "version": 1,
        "campaign_plan_sha256": sha(plan_path),
        "campaign_sources_unchanged": True,
        "binary_sha256": sha(root / "target/gpu-probe/release/spraypoint-gpu-probe"),
        "prototype_sources_sha256": {
            str(p.relative_to(root)): sha(p) for p in sorted(files)
        },
        "root_lockfiles_sha256": {
            p: sha(root / p) for p in ["Cargo.lock", "flake.lock"]
        },
        "jj_snapshot_at_receipt": subprocess.check_output(
            [
                "jj",
                "--ignore-working-copy",
                "log",
                "-r",
                "@",
                "--no-graph",
                "-T",
                "change_id ++ ' ' ++ commit_id",
            ],
            cwd=root,
            text=True,
        ),
        "receipts": receipts,
        "limitations": "Feasibility measurements with the CPU campaign running concurrently. Three repeats, not a campaign throughput estimate. v1 sequential-per-sample n256 SprayPoint failed with OpenCL -5 and i915 context reset; v1 is incomplete. v2 uses bounded parallel-flow dispatch plus timed CPU reduction; v3 retains buffers across those bounded dispatches.",
    }
    with args.output.open("x") as stream:
        json.dump(result, stream, sort_keys=True, indent=2)
        stream.write("\n")
    print(f"Captured {len(receipts)} receipts; campaign source identity unchanged.")


if __name__ == "__main__":
    main()
