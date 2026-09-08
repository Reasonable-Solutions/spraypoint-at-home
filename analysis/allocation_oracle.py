"""Freeze/solve/check allocation bounds on the archived realization-gap panel.

No traffic regeneration. Models and numerical certificates are compressed,
content-addressed shards. `check` reconstructs models from archived requests and
FIBs, verifies certificates and rederives the report without solving or routing.
"""

import argparse
import gzip
import json
import math
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

import blake3

import allocation_bound as lp
import allocation_replication as base

ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path("docs/sweeps/realization-gap-v1")


def read(path):
    raw = path.read_bytes()
    return json.loads(gzip.decompress(raw) if path.suffix == ".gz" else raw)


def write(path, value):
    raw = lp.encoded(value)
    with path.open("xb") as f:
        f.write(gzip.compress(raw, mtime=0) if path.suffix == ".gz" else raw)


def identity():
    return {
        **base.source_identity(),
        **{
            f"analysis/{name}.py": base.sha(ROOT / "analysis" / f"{name}.py")
            for name in [
                "allocation_bound",
                "allocation_oracle",
                "test_allocation_bound",
            ]
        },
    }


def fib_bytes(fib):
    # Match Rust declaration-order structs / BTreeMap order, retained by json.loads.
    return (json.dumps(fib, separators=(",", ":"), allow_nan=False) + "\n").encode()


def fib_digest(fib):
    return blake3.blake3(b"experiment-fib-v1\0" + fib_bytes(fib)).hexdigest()


def observed(source, name):
    request_path = source / "requests" / f"{name}.json.gz"
    obs_path = source / "observations" / f"{name}.jsonl.gz"
    case_path = source / "cases" / f"{name}.json"
    request, summary = read(request_path), read(case_path)
    header, *samples = [
        json.loads(line) for line in gzip.decompress(obs_path.read_bytes()).splitlines()
    ]
    if header != summary["header"] or header["error"] is not None:
        raise ValueError(f"{name}: unsupported or inconsistent archived result")
    case = request["case"]
    if (
        case["failures"]
        or any(not n["up"] for n in case["graph"]["nodes"])
        or any(not e["up"] for e in case["graph"]["edges"])
    ):
        raise ValueError(
            "v1 panel requires intact cases; never ignore a failure transform"
        )
    if (
        case["demand_scale"] != header["demand_scale"]
        or sum(f["demand"] for f in case["flows"]) != header["offered_raw"]
    ):
        raise ValueError("archived demand mismatch")
    scale = Fraction(
        case["demand_scale"]["numerator"], case["demand_scale"]["denominator"]
    )
    modes = {}
    for mode in ["hash", "independent"]:
        rows = [r for r in samples if r["mode"] == mode]
        expected_seeds = next(
            s["seeds"] for s in request["sampling"] if s["mode"] == mode
        )
        if [r["seed"] for r in rows] != sorted(expected_seeds):
            raise ValueError("sampling schedule mismatch")
        peaks = []
        for r in rows:
            if (
                len(r["loads"]) != len(header["edges"])
                or r["delivered_raw"] != header["offered_raw"]
            ):
                raise ValueError("missing loads or undelivered demand")
            peaks.append(
                max(
                    Fraction(v, e["capacity"])
                    for v, e in zip(r["loads"], header["edges"])
                )
                * scale
            )
        modes[mode] = {
            "samples": len(rows),
            "minimum_peak": float(min(peaks)),
            "mean_peak": float(sum(peaks) / len(peaks)),
            "p95_peak": float(sorted(peaks)[math.ceil(0.95 * len(peaks)) - 1]),
        }
        if not math.isclose(
            modes[mode]["mean_peak"], summary["modes"][mode]["mean_peak"], rel_tol=1e-12
        ):
            raise ValueError("archived mean mismatch")
    return (
        case,
        {
            "metadata": summary["case"],
            "case_digest": header["case_digest"],
            "forwarding_digest": header["forwarding_digest"],
            "expected_peak": max(e["mean"] for e in header["edges"]),
            "modes": modes,
        },
        {
            str(p.relative_to(ROOT)): base.sha(p)
            for p in [request_path, obs_path, case_path]
        },
    )


def plan(args):
    out, source = args.directory, ROOT / SOURCE
    original = read(source / "plan.json")
    if base.sha(args.binary) != original["binary_sha256"]:
        raise ValueError(
            "use the archived study's calculator binary, not a silently different implementation"
        )
    # Historical flake/analysis changed intentionally; require the same Rust inputs.
    for path, sha in original["source_sha256"].items():
        if path.startswith("crates/") or path in ["Cargo.toml", "Cargo.lock"]:
            if base.sha(ROOT / path) != sha:
                raise ValueError(f"calculator source changed: {path}")
    out.mkdir(parents=True, exist_ok=False)
    for name in ["models", "fibs", "solutions"]:
        (out / name).mkdir()
    cases, artifacts, origins, cache = {}, {}, {}, {}
    panel = read(source / "report.json")["case_shards"]
    for name in sorted(panel):
        case, row, inputs = observed(source, name)
        origins.update(inputs)
        fd = row["forwarding_digest"]
        if fd not in cache:
            empty = case | {
                "flows": [],
                "demand_scale": {"numerator": 0, "denominator": 1},
            }
            replay = json.loads(
                subprocess.check_output(
                    [str(args.binary), "replay", "/dev/stdin"],
                    input=json.dumps(empty).encode(),
                )
            )
            fib = replay["calculation"]["Ok"]["forwarding"]
            if fib_digest(fib) != fd:
                raise ValueError(
                    f"{name}: FIB differs from original realized experiment"
                )
            path = out / "fibs" / f"{fd}.json.gz"
            with path.open("xb") as f:
                f.write(gzip.compress(fib_bytes(fib), mtime=0))
            artifacts[str(path.relative_to(out))] = base.sha(path)
            cache[fd] = fib
        row["pair_demands"] = lp.pair_demands(case)
        for scope, fib in [("physical", None), ("permitted", cache[fd])]:
            model = lp.build_model(case["graph"], row["pair_demands"], fib)
            md = lp.digest(model)
            path = out / "models" / f"{md}.json.gz"
            if not path.exists():
                write(path, model)
            artifacts[str(path.relative_to(out))] = base.sha(path)
            row[scope] = md
        cases[name] = row
    if len(cases) != 64:
        raise ValueError("unexpected frozen panel size")
    write(
        out / "plan.json",
        {
            "version": 1,
            "study": "allocation-bound-v1",
            "selection": "All 64 realization-gap-v1 cases; same graph, FIB, pair demands. No fit or holdout claim.",
            "hypothesis": "Separate path-set restriction from ideal weighted allocation and finite-flow realization; no assumed winner.",
            "semantics": "Fractionally splittable min-max full-duplex directional utilization; destination/context state-flow LP; unrestricted physical LP. No queues, unsplittable or installability claim.",
            "source_sha256": identity(),
            "binary_sha256": base.sha(args.binary),
            "origin_plan_sha256": base.sha(source / "plan.json"),
            "origin_sha256": origins,
            "artifacts": artifacts,
            "cases": cases,
            "models": len(list((out / "models").glob("*.gz"))),
            "calculator_replays": len(cache),
            "new_traffic_realizations": 0,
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
            "solver": {
                "scipy": lp.scipy.__version__,
                "method": "highs-ds",
                "options": lp.OPTIONS,
                "check_tolerance": lp.CHECK_TOL,
            },
        },
    )
    print(
        json.dumps(
            {
                "planned_cases": len(cases),
                "models": len(list((out / "models").glob("*.gz"))),
                "calculator_replays": len(cache),
            }
        )
    )


def verify_inputs(directory, current_source=False):
    p = read(directory / "plan.json")
    if current_source and p["source_sha256"] != identity():
        raise ValueError("source changed after freeze")
    if p["solver"] != {
        "scipy": lp.scipy.__version__,
        "method": "highs-ds",
        "options": lp.OPTIONS,
        "check_tolerance": lp.CHECK_TOL,
    }:
        raise ValueError("solver configuration changed")
    for root, files in [(ROOT, p["origin_sha256"]), (directory, p["artifacts"])]:
        for path, sha in files.items():
            if base.sha(root / path) != sha:
                raise ValueError(f"input changed: {path}")
    if p["origin_plan_sha256"] != base.sha(ROOT / SOURCE / "plan.json"):
        raise ValueError("origin plan changed")
    return p


def report(directory, plan):
    solutions, max_residual = {}, 0.0
    for path in sorted((directory / "models").glob("*.json.gz")):
        model = read(path)
        md = lp.digest(model)
        if path.name != f"{md}.json.gz":
            raise ValueError("model identity mismatch")
        solution = read(directory / "solutions" / path.name)
        if solution["model_sha256"] != md:
            raise ValueError("solution identity mismatch")
        checks = lp.certificate_checks(model, solution["certificate"])
        if checks != solution["checks"]:
            raise ValueError("stored certificate checks mismatch")
        max_residual = max(max_residual, max(checks["residuals"].values()))
        solutions[md] = checks["primal_utilization"]
    cases = {}
    for name, row in sorted(plan["cases"].items()):
        physical, permitted, expected = (
            solutions[row["physical"]],
            solutions[row["permitted"]],
            row["expected_peak"],
        )
        tolerance = 1e-7 * max(physical, permitted, expected)
        if physical > permitted + tolerance or permitted > expected + tolerance:
            raise ValueError(f"{name}: bound ordering violation")
        modes = {}
        for mode, observed_mode in row["modes"].items():
            if permitted > observed_mode["minimum_peak"] + tolerance:
                raise ValueError(
                    f"{name}/{mode}: realized path escaped permitted bound"
                )
            modes[mode] = observed_mode | {
                "mean_over_expected": observed_mode["mean_peak"] / expected,
                "mean_over_permitted": observed_mode["mean_peak"] / permitted,
                "mean_over_physical": observed_mode["mean_peak"] / physical,
            }
            product = (
                (permitted / physical)
                * (expected / permitted)
                * modes[mode]["mean_over_expected"]
            )
            if not math.isclose(
                product, modes[mode]["mean_over_physical"], rel_tol=1e-12
            ):
                raise ValueError("decomposition identity")
        cases[name] = {
            "physical_optimum": physical,
            "permitted_optimum": permitted,
            "expected_peak": expected,
            "path_set_factor": permitted / physical,
            "ideal_allocation_factor": expected / permitted,
            "modes": modes,
            "physical_model": row["physical"],
            "permitted_model": row["permitted"],
            "metadata": row["metadata"],
        }
    return {
        "version": 1,
        "cases": cases,
        "solved_models": len(solutions),
        "maximum_certificate_residual": max_residual,
        "new_traffic_realizations": 0,
    }


def run(args):
    p = verify_inputs(args.directory, current_source=True)
    for path in sorted((args.directory / "models").glob("*.json.gz")):
        output = args.directory / "solutions" / path.name
        if not output.exists():
            write(output, lp.solve(read(path)))
            print(f"solved {path.stem}", file=sys.stderr, flush=True)
    write(args.directory / "report.json", report(args.directory, p))


def check(args):
    p = verify_inputs(args.directory)
    rebuilt = 0
    for name, row in sorted(p["cases"].items()):
        case, observation, _ = observed(ROOT / SOURCE, name)
        for key in observation:
            if observation[key] != row[key]:
                raise ValueError(f"archived observation mismatch: {name}/{key}")
        if lp.encoded(lp.pair_demands(case)) != lp.encoded(row["pair_demands"]):
            raise ValueError("pair demand mismatch")
        fd = row["forwarding_digest"]
        fib = read(args.directory / "fibs" / f"{fd}.json.gz")
        if fib_digest(fib) != fd:
            raise ValueError("FIB identity mismatch")
        for scope, state in [("physical", None), ("permitted", fib)]:
            model = lp.build_model(case["graph"], row["pair_demands"], state)
            if lp.digest(model) != row[scope]:
                raise ValueError("model reconstruction mismatch")
            rebuilt += 1
    calculated = lp.encoded(report(args.directory, p))
    if calculated != (args.directory / "report.json").read_bytes():
        raise ValueError("report replay differs")
    artifacts = {
        str(path.relative_to(args.directory)): base.sha(path)
        for path in sorted(args.directory.rglob("*"))
        if path.is_file() and path.name != "verification.json"
    }
    proof = {
        "version": 1,
        "reconstructed_models": rebuilt,
        "checked_certificates": p["models"],
        "checked_realizations": 65536,
        "byte_identical_report_replay": True,
        "artifacts_sha256": artifacts,
    }
    path = args.directory / "verification.json"
    if path.exists():
        if read(path) != proof:
            raise ValueError("verification manifest changed")
    else:
        write(path, proof)
    print(
        json.dumps(
            {k: v for k, v in proof.items() if k != "artifacts_sha256"}, sort_keys=True
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["plan", "run", "check"])
    parser.add_argument("directory", type=Path)
    parser.add_argument(
        "--binary", type=Path, default=ROOT / "target/release/spraypoint-experiments"
    )
    args = parser.parse_args()
    {"plan": plan, "run": run, "check": check}[args.command](args)
