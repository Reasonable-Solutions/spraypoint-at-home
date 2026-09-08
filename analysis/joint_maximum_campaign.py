"""Fixed-panel empirical dependence ablation; no new network realizations."""

import argparse
import gzip
import json
import math
import platform
import shutil
import subprocess
from pathlib import Path

import allocation_replication as base
import joint_maximum as stats
import realization_gap as original

ROOT = base.ROOT
SOURCE = ROOT / "docs/sweeps/realization-gap-v1"


def encoded(value):
    return (
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
    ).encode()


def read(path):
    raw = path.read_bytes()
    return json.loads(gzip.decompress(raw) if path.suffix == ".gz" else raw)


def write(path, value):
    raw = encoded(value)
    with path.open("xb") as f:
        f.write(gzip.compress(raw, mtime=0) if path.suffix == ".gz" else raw)


def identity():
    return {
        f"analysis/{name}.py": base.sha(ROOT / "analysis" / f"{name}.py")
        for name in [
            "joint_maximum",
            "joint_maximum_campaign",
            "test_joint_maximum",
            "realization_gap",
            "allocation_replication",
        ]
    }


def plan(args):
    source_plan = read(SOURCE / "plan.json")
    source_report = read(SOURCE / "report.json")
    cases = sorted(source_report["case_shards"])
    inputs = [SOURCE / "plan.json", SOURCE / "report.json"]
    for name in cases:
        inputs.extend(
            SOURCE / folder / f"{name}{suffix}"
            for folder, suffix in [
                ("requests", ".json.gz"),
                ("observations", ".jsonl.gz"),
                ("cases", ".json"),
            ]
        )
    if len(cases) != 64 or len(source_plan["requests"]) != 64:
        raise ValueError("unexpected origin panel")
    args.directory.mkdir(parents=True, exist_ok=False)
    (args.directory / "cases").mkdir()
    write(
        args.directory / "plan.json",
        {
            "version": 1,
            "study": "joint-maximum-v1",
            "selection": "All 64 archived realization-gap-v1 cases, both modes, all 512 samples per mode. No fit, held-out claim, or selection based on new outcomes.",
            "hypothesis": "Dependence can change the distribution of the maximum in either direction despite exactly fixed empirical edge marginals.",
            "comparison": "Empirical joint maximum CDF versus product of empirical edge CDFs; exact rational arithmetic, no recombination Monte Carlo.",
            "subsets": ["all", "top1", "top2", "top4", "top8", "near95"],
            "subset_selection": "Rank archived ideal expected loads; ties use canonical edge order. near95 uses >= 0.95 times expected peak. No selection by realized peaks.",
            "quantiles": [str(q) for q in stats.QUANTILES],
            "exceedance": "Strictly above the product-law quantile; compare joint and product tails at that same threshold. Discrete tails need not equal 1-q.",
            "inference": "In-sample empirical dependence ablation; not a calibrated predictive model. 512 samples cannot establish extreme tails; product-law vectors need not be physically realizable.",
            "cases": cases,
            "modes": ["hash", "independent"],
            "samples_per_mode": 512,
            "new_network_realizations": 0,
            "source_sha256": identity(),
            "environment": {
                "python": platform.python_version(),
                "sha256": {
                    name: base.sha(ROOT / name) for name in ["flake.nix", "flake.lock"]
                },
            },
            "origin_sha256": {str(p.relative_to(ROOT)): base.sha(p) for p in inputs},
            "revision": subprocess.check_output(
                [
                    "jj",
                    "log",
                    "--no-graph",
                    "-r",
                    "@",
                    "-T",
                    'change_id ++ " " ++ commit_id',
                ],
                text=True,
            ),
        },
    )
    print(
        json.dumps(
            {"cases": len(cases), "comparisons": 128, "new_network_realizations": 0}
        )
    )


def verify_inputs(directory):
    p = read(directory / "plan.json")
    if p["source_sha256"] != identity():
        raise ValueError("implementation changed after freeze")
    for name, sha in p["origin_sha256"].items():
        if base.sha(ROOT / name) != sha:
            raise ValueError(f"archived input changed: {name}")
    return p


def case_result(name):
    request = read(SOURCE / "requests" / f"{name}.json.gz")
    archived = read(SOURCE / "cases" / f"{name}.json")
    rows = [
        json.loads(line)
        for line in gzip.decompress(
            (SOURCE / "observations" / f"{name}.jsonl.gz").read_bytes()
        ).splitlines()
    ]
    header, samples = original.validate(rows, request)
    if header != archived["header"] or header["error"] is not None:
        raise ValueError("unsupported or inconsistent source case")
    result = {
        "metadata": archived["case"],
        "case_digest": header["case_digest"],
        "forwarding_digest": header["forwarding_digest"],
        "modes": {},
    }
    for mode in ["hash", "independent"]:
        selected = [s for s in samples if s["mode"] == mode]
        expected_seeds = next(
            s["seeds"] for s in request["sampling"] if s["mode"] == mode
        )
        if len(selected) != 512 or [r["seed"] for r in selected] != sorted(
            expected_seeds
        ):
            raise ValueError("sample schedule changed")
        result["modes"][mode] = stats.analyze(header, selected)
        summary = result["modes"][mode]["subsets"]["all"]
        if not math.isclose(
            summary["joint_mean"], archived["modes"][mode]["mean_peak"], rel_tol=1e-12
        ):
            raise ValueError("joint mean differs from archived realization summary")
    return result


def report(directory, p):
    cases = {}
    for name in p["cases"]:
        r = read(directory / "cases" / f"{name}.json.gz")
        cases[name] = {
            "metadata": r["metadata"],
            "case_digest": r["case_digest"],
            "modes": {
                mode: {
                    "samples": values["samples"],
                    "expected_peak": values["expected_peak"],
                    "subsets": {
                        subset: {
                            "edge_count": len(v["edges"]),
                            **{
                                k: x
                                for k, x in v.items()
                                if k != "edges"
                                and (
                                    subset == "all"
                                    or k
                                    in [
                                        "joint_mean_over_expected",
                                        "product_mean_over_expected",
                                        "dependence_mean_over_expected",
                                        "normalized_wasserstein",
                                        "kolmogorov_distance",
                                        "full_maximum_captured_fraction",
                                    ]
                                )
                            },
                        }
                        for subset, v in values["subsets"].items()
                    },
                }
                for mode, values in r["modes"].items()
            },
        }
    return {
        "version": 1,
        "cases": cases,
        "comparisons": len(cases) * 2,
        "new_network_realizations": 0,
    }


def run(args):
    p = verify_inputs(args.directory)
    for name in p["cases"]:
        path = args.directory / "cases" / f"{name}.json.gz"
        if not path.exists():
            write(path, case_result(name))
            print(f"analyzed {name}", flush=True)
    write(args.directory / "report.json", report(args.directory, p))


def check(args):
    p = verify_inputs(args.directory)
    paths = [args.directory / "plan.json", args.directory / "report.json"]
    for name in p["cases"]:
        path = args.directory / "cases" / f"{name}.json.gz"
        recomputed = gzip.compress(encoded(case_result(name)), mtime=0)
        if recomputed != path.read_bytes():
            raise ValueError(f"case replay differs: {name}")
        paths.append(path)
    if (
        encoded(report(args.directory, p))
        != (args.directory / "report.json").read_bytes()
    ):
        raise ValueError("report replay differs")
    proof = {
        "version": 1,
        "replayed_cases": len(p["cases"]),
        "replayed_distributions": len(p["cases"]) * 2 * len(p["subsets"]),
        "byte_identical_compressed_cases_and_report": True,
        "artifacts_sha256": {
            str(path.relative_to(args.directory)): base.sha(path) for path in paths
        },
    }
    path = args.directory / "verification.json"
    if path.exists():
        if read(path) != proof:
            raise ValueError("verification manifest differs")
    else:
        write(path, proof)
    print(
        json.dumps(
            {k: v for k, v in proof.items() if k != "artifacts_sha256"}, sort_keys=True
        )
    )


def export(args):
    verify_inputs(args.directory)
    if args.output is None:
        raise ValueError("export requires --output")
    # Only generated artifacts, never a recursive copy of arbitrary work files.
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / "cases").mkdir()
    p = read(args.directory / "plan.json")
    for path in [
        "plan.json",
        "report.json",
        *[f"cases/{name}.json.gz" for name in p["cases"]],
    ]:
        shutil.copyfile(args.directory / path, args.output / path)
    args.directory = args.output
    check(args)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["plan", "run", "check", "export"])
    parser.add_argument("directory", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    {"plan": plan, "run": run, "check": check, "export": export}[args.command](args)
