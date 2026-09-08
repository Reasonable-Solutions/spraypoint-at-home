"""Hop-work-regularized allocation weights with bounded peak slack.

Stage one is the archived min-max permitted-path optimum. Stage two keeps the
peak within a declared slack of that optimum and minimizes total hop work, then
installs the resulting split ratios as integer weights. Realizations run at four
and sixteen flow IDs per pair on the frozen panel. This tests whether a less
flat allocation keeps the allocation gain while lowering the finite-flow
realization loss. It is not a deployable weight design or a throughput claim.
"""

import argparse
import gzip
import hashlib
import json
import math
import subprocess
from collections import defaultdict
from pathlib import Path

import allocation_bound as lp
import allocation_oracle as oracle
import allocation_replication as base
import allocation_weights as weights
import allocation_weights_count as count
import realization_gap as gap

ROOT = weights.ROOT
GAP, BOUND, WEIGHTS = weights.GAP, weights.BOUND, count.WEIGHTS
COUNT = Path("docs/sweeps/allocation-weights-count-v1")
SLACKS = [0.0, 0.02, 0.05, 0.10]
CAP_TOLERANCE = 1e-9
FLOW_COUNTS = [4, 16]
STUDY = "allocation-weights-slack-v1"

read, write = oracle.read, oracle.write


def label(slack):
    return f"s{round(slack * 100):02d}"


def identity():
    return count.identity() | {
        "analysis/allocation_weights_slack.py": base.sha(Path(__file__))
    }


def archived_case(name, flow_ids):
    if flow_ids == 4:
        path = ROOT / GAP / "requests" / f"{name}.json.gz"
    else:
        path = ROOT / COUNT / "requests" / f"{name}-original.json.gz"
    return path, read(path)


def archived_observation(name, flow_ids, treatment):
    """Archived original or min-max-installed observations at a flow count."""
    if flow_ids == 4:
        source = GAP if treatment == "original" else WEIGHTS
        path = ROOT / source / "observations" / f"{name}.jsonl.gz"
        request = ROOT / source / "requests" / f"{name}.json.gz"
    else:
        path = ROOT / COUNT / "observations" / f"{name}-{treatment}.jsonl.gz"
        request = ROOT / COUNT / "requests" / f"{name}-{treatment}.json.gz"
    return path, request


def plan(args):
    out = args.directory
    bound = oracle.verify_inputs(ROOT / BOUND)
    bound_report = read(ROOT / BOUND / "report.json")
    installed_plan = read(ROOT / WEIGHTS / "plan.json")
    count.verify_plan(ROOT / COUNT)
    out.mkdir(parents=True, exist_ok=False)
    for name in ["solutions", "requests", "observations"]:
        (out / name).mkdir()
    cases, origins, solutions = {}, {}, {}
    for name, row in sorted(bound["cases"].items()):
        if row["metadata"]["routing"] == "spf_single":
            continue
        fib, model, x_star = weights.bound_inputs(name, row)
        z_star = x_star[-1]
        requests, quantization = {}, {}
        for slack in SLACKS:
            key = f"{row['permitted']}-{label(slack)}"
            path = out / "solutions" / f"{key}.json.gz"
            if key not in solutions:
                z_cap = z_star * (1 + slack) * (1 + CAP_TOLERANCE)
                solution = lp.solve_regularized(model, z_cap)
                write(path, solution)
                solutions[key] = {
                    "sha256": base.sha(path),
                    "model": row["permitted"],
                    "slack": slack,
                    "z_star": z_star,
                    "z_cap": z_cap,
                    "checks": solution["checks"],
                }
            x = read(path)["certificate"]["x"]
            override, stats = weights.reweight(
                fib, model, x, installed_plan["resolution"]
            )
            quantization[label(slack)] = stats
            for flow_ids in FLOW_COUNTS:
                source, archived = archived_case(name, flow_ids)
                origins[str(source.relative_to(ROOT))] = base.sha(source)
                if archived.get("forwarding") is not None:
                    raise ValueError(f"{name}: archived case carries an override")
                if not count.same_demand_matrix(
                    archived["case"],
                    read(ROOT / GAP / "requests" / f"{name}.json.gz")["case"],
                ):
                    raise ValueError(f"{name}: archived cases disagree on demand")
                request = {
                    "version": 1,
                    "case": archived["case"],
                    "sampling": gap.SAMPLING,
                    "forwarding": override,
                }
                rp = out / "requests" / f"{name}-{label(slack)}-{flow_ids}.json"
                base.write(rp, request)
                requests[f"{label(slack)}-{flow_ids}"] = base.sha(rp)
        for flow_ids in FLOW_COUNTS:
            for treatment in ["original", "installed"]:
                for path in archived_observation(name, flow_ids, treatment):
                    origins[str(path.relative_to(ROOT))] = base.sha(path)
        cases[name] = {
            "metadata": row["metadata"],
            "calculated_forwarding_digest": row["forwarding_digest"],
            "permitted_model": row["permitted"],
            "physical_optimum": bound_report["cases"][name]["physical_optimum"],
            "permitted_optimum": bound_report["cases"][name]["permitted_optimum"],
            "quantization": quantization,
            "request_sha256": requests,
        }
    if len(cases) != 48 or len(solutions) != 24 * len(SLACKS):
        raise ValueError("unexpected panel size")
    for source in [BOUND, WEIGHTS, COUNT]:
        for name in ["plan.json", "report.json"]:
            origins[str(source / name)] = base.sha(ROOT / source / name)
    write(
        out / "plan.json",
        {
            "version": 1,
            "study": STUDY,
            "slacks": SLACKS,
            "cap_tolerance": CAP_TOLERANCE,
            "flow_counts": FLOW_COUNTS,
            "selection": "The 48 reweightable realization-gap-v1 cases (SprayPoint h=1/h=2 and SPF-ECMP); SPF-single has nothing to reweight. Same graphs, FIBs, pair demands, archived four- and sixteen-ID flow sets and sampling schedules.",
            "hypothesis": "Minimizing hop work within a peak slack yields a less flat allocation whose finite-flow realization loss is smaller than the min-max vertex's, at a bounded expected-peak cost. No slack level is assumed best.",
            "semantics": "Stage two: minimize the sum of transition flows (demand-weighted mean hops) subject to the state-flow model and peak z <= (1+slack) z*, z* from the archived certificate, with a 1e-9 relative feasibility tolerance. Weights are the same largest-remainder integers as allocation-weights-v1.",
            "resolution": installed_plan["resolution"],
            "source_sha256": identity(),
            "binary_sha256": base.sha(args.binary),
            "origin_sha256": origins,
            "solutions": solutions,
            "cases": cases,
            "new_lp_solves": len(solutions),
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
            {
                "planned_cases": len(cases),
                "requests": sum(len(c["request_sha256"]) for c in cases.values()),
                "lp_solves": len(solutions),
                "max_residual": max(
                    max(s["checks"]["residuals"].values()) for s in solutions.values()
                ),
            }
        )
    )


def request_path(directory, name, slack, flow_ids):
    return weights.request_path(directory, f"{name}-{label(slack)}-{flow_ids}")


def verify_plan(directory, binary=None):
    p = read(directory / "plan.json")
    if binary is not None and (
        p["source_sha256"] != identity() or p["binary_sha256"] != base.sha(binary)
    ):
        raise ValueError("implementation changed after planning")
    for path, sha in p["origin_sha256"].items():
        if base.sha(ROOT / path) != sha:
            raise ValueError(f"origin input changed: {path}")
    for key, s in p["solutions"].items():
        if base.sha(directory / "solutions" / f"{key}.json.gz") != s["sha256"]:
            raise ValueError(f"solution changed: {key}")
    for name, row in p["cases"].items():
        for key, sha in row["request_sha256"].items():
            rp = weights.request_path(directory, f"{name}-{key}")
            raw = rp.read_bytes()
            if rp.suffix == ".gz":
                raw = gzip.decompress(raw)
            if hashlib.sha256(raw).hexdigest() != sha:
                raise ValueError(f"request changed: {name}-{key}")
    return p


def run(args):
    p = verify_plan(args.directory, args.binary)
    for name, row in sorted(p["cases"].items()):
        for slack in p["slacks"]:
            for flow_ids in p["flow_counts"]:
                rp = request_path(args.directory, name, slack, flow_ids)
                stem = f"{name}-{label(slack)}-{flow_ids}"
                path = args.directory / "observations" / f"{stem}.jsonl.gz"
                marker = path.with_suffix(".done.json")
                if marker.exists():
                    if read(marker)["sha256"] != base.sha(path):
                        raise ValueError("checkpoint changed")
                    continue
                if path.exists():
                    raise ValueError(
                        f"incomplete checkpoint {path}; preserve and diagnose"
                    )
                raw = subprocess.check_output(
                    [str(args.binary), "realization", str(rp)]
                )
                rows = [json.loads(line) for line in raw.splitlines()]
                header, _ = gap.validate(rows, read(rp))
                if (
                    header["error"] is not None
                    or header.get("reweighted_from")
                    != row["calculated_forwarding_digest"]
                ):
                    raise ValueError(f"{stem}: override was not applied")
                with path.open("xb") as stream:
                    stream.write(gzip.compress(raw, mtime=0))
                base.write(
                    marker,
                    {
                        "sha256": base.sha(path),
                        "raw_sha256": hashlib.sha256(raw).hexdigest(),
                        "rows": len(rows),
                    },
                )
                print(f"completed {stem}: {len(rows) - 1} realizations", flush=True)


def build_report(directory, p):
    cases, peaks, hashes = {}, {}, {}
    archived_peaks = {}

    def archived(name, flow_ids, treatment, mode):
        key = (name, flow_ids, treatment, mode)
        if key not in archived_peaks:
            path, request = archived_observation(name, flow_ids, treatment)
            header, samples = weights.observations(path, read(request))
            summary, values, hops = weights.peaks_and_work(header, samples, mode)
            archived_peaks[key] = (
                max(e["mean"] for e in header["edges"]),
                summary["mean_peak"],
                summary["p95_peak"],
                hops,
                values,
            )
        return archived_peaks[key]

    for name, row in sorted(p["cases"].items()):
        physical, permitted = row["physical_optimum"], row["permitted_optimum"]
        entry = {
            "metadata": row["metadata"],
            "physical_optimum": physical,
            "permitted_optimum": permitted,
            "slacks": {},
        }
        for slack in p["slacks"]:
            solution = p["solutions"][f"{row['permitted_model']}-{label(slack)}"]
            per_slack = {
                "lp": {
                    "hop_work": solution["checks"]["hop_work"],
                    "peak_utilization": solution["checks"]["peak_utilization"],
                    "peak_over_permitted": solution["checks"]["peak_utilization"]
                    / permitted,
                },
                "quantization": row["quantization"][label(slack)],
                "flow_counts": {},
            }
            for flow_ids in p["flow_counts"]:
                stem = f"{name}-{label(slack)}-{flow_ids}"
                path = directory / "observations" / f"{stem}.jsonl.gz"
                hashes[stem] = base.sha(path)
                header, samples = weights.observations(
                    path, read(request_path(directory, name, slack, flow_ids))
                )
                if header.get("reweighted_from") != row["calculated_forwarding_digest"]:
                    raise ValueError(f"{stem}: provenance mismatch")
                expected = max(e["mean"] for e in header["edges"])
                # Integer quantization with minimum weights moves the expected
                # peak by up to about 2e-4 of the bound (allocation-weights-v1).
                if expected > permitted * (1 + slack) * (1 + 1e-3):
                    raise ValueError(f"{stem}: expected peak exceeds the slack bound")
                modes = {}
                for mode in ["hash", "independent"]:
                    summary, values, hops = weights.peaks_and_work(
                        header, samples, mode
                    )
                    if permitted > min(values) * (1 + 1e-7):
                        raise ValueError(f"{stem}/{mode}: realized peak escaped bound")
                    peaks[(name, slack, flow_ids, mode)] = values
                    reference = {
                        t: archived(name, flow_ids, t, mode)
                        for t in ["original", "installed"]
                    }
                    modes[mode] = {
                        "mean_peak": summary["mean_peak"],
                        "median_peak": summary["median_peak"],
                        "p95_peak": summary["p95_peak"],
                        "decomposition": summary["decomposition"],
                        "mean_hops": hops,
                        "factors": {
                            "path_set": permitted / physical,
                            "ideal_allocation": expected / permitted,
                            "realization": summary["mean_peak"] / expected,
                            "total": summary["mean_peak"] / physical,
                            "reference": {
                                t: {
                                    "ideal_allocation": r[0] / permitted,
                                    "realization": r[1] / r[0],
                                    "total": r[1] / physical,
                                    "mean_hops": r[3],
                                }
                                for t, r in reference.items()
                            },
                            "mean_peak_over_original": summary["mean_peak"]
                            / reference["original"][1],
                            "mean_peak_over_installed": summary["mean_peak"]
                            / reference["installed"][1],
                            "p95_over_original": summary["p95_peak"]
                            / reference["original"][2],
                            "hop_work_over_original": hops / reference["original"][3],
                        },
                    }
                    f = modes[mode]["factors"]
                    if not math.isclose(
                        f["path_set"] * f["ideal_allocation"] * f["realization"],
                        f["total"],
                        rel_tol=1e-12,
                    ):
                        raise ValueError("decomposition identity")
                per_slack["flow_counts"][str(flow_ids)] = {
                    "expected_peak": expected,
                    "modes": modes,
                }
            entry["slacks"][label(slack)] = per_slack
        cases[name] = entry
    comparisons = []
    for name, row in sorted(p["cases"].items()):
        m = row["metadata"]
        if m["routing"] != "spraypoint":
            continue
        other = f"{m['family']}-spf_ecmp-h1-{m['traffic']}-{m['sizes']}"
        for slack in p["slacks"]:
            for flow_ids in p["flow_counts"]:
                for mode in ["hash", "independent"]:
                    a = peaks[(name, slack, flow_ids, mode)]
                    entry = {
                        "family": m["family"],
                        "h": m["h"],
                        "traffic": m["traffic"],
                        "sizes": m["sizes"],
                        "slack": slack,
                        "flow_ids": flow_ids,
                        "mode": mode,
                    }
                    for key, b in [
                        (
                            "vs_original_ecmp",
                            archived(other, flow_ids, "original", mode)[4],
                        ),
                        ("vs_ecmp_same_slack", peaks[(other, slack, flow_ids, mode)]),
                    ]:
                        ratios = [x / y for x, y in zip(a, b)]
                        entry[key] = {
                            "mean_ratio": weights.mean(ratios),
                            "win_fraction": sum(
                                x < 1 and not math.isclose(x, 1, rel_tol=1e-12)
                                for x in ratios
                            )
                            / len(ratios),
                        }
                    comparisons.append(entry)
    strata = defaultdict(list)
    for name, c in cases.items():
        m = c["metadata"]
        cohort = "bridge" if m["family"] == "bridge32" else "non_bridge"
        for slack in p["slacks"]:
            for flow_ids in p["flow_counts"]:
                block = c["slacks"][label(slack)]["flow_counts"][str(flow_ids)]
                for mode in ["hash", "independent"]:
                    f = block["modes"][mode]["factors"]
                    strata[
                        (m["routing"], cohort, m["sizes"], slack, flow_ids, mode)
                    ].append(f)

    def geometric_of(rows, key):
        return weights.geometric([key(f) for f in rows])

    summaries = []
    for (routing, cohort, sizes, slack, flow_ids, mode), rows in sorted(strata.items()):
        summaries.append(
            {
                "routing": routing,
                "cohort": cohort,
                "sizes": sizes,
                "slack": slack,
                "flow_ids": flow_ids,
                "mode": mode,
                "cases": len(rows),
                "geometric_means": {
                    "ideal_allocation": geometric_of(
                        rows, lambda f: f["ideal_allocation"]
                    ),
                    "realization": geometric_of(rows, lambda f: f["realization"]),
                    "total": geometric_of(rows, lambda f: f["total"]),
                    "original_realization": geometric_of(
                        rows, lambda f: f["reference"]["original"]["realization"]
                    ),
                    "original_total": geometric_of(
                        rows, lambda f: f["reference"]["original"]["total"]
                    ),
                    "installed_realization": geometric_of(
                        rows, lambda f: f["reference"]["installed"]["realization"]
                    ),
                    "installed_total": geometric_of(
                        rows, lambda f: f["reference"]["installed"]["total"]
                    ),
                    "mean_peak_over_original": geometric_of(
                        rows, lambda f: f["mean_peak_over_original"]
                    ),
                    "mean_peak_over_installed": geometric_of(
                        rows, lambda f: f["mean_peak_over_installed"]
                    ),
                    "hop_work_over_original": geometric_of(
                        rows, lambda f: f["hop_work_over_original"]
                    ),
                },
            }
        )
    return {
        "version": 1,
        "study": STUDY,
        "plan_sha256": base.sha(directory / "plan.json"),
        "observation_sha256": hashes,
        "realizations": 1024 * len(hashes),
        "cases": cases,
        "comparisons": comparisons,
        "strata": summaries,
    }


def analyze(args):
    p = verify_plan(args.directory)
    report = build_report(args.directory, p)
    write(args.result, report)
    for s in report["strata"]:
        if s["mode"] != "hash" or s["cohort"] != "non_bridge":
            continue
        g = s["geometric_means"]
        print(
            f"{s['routing']:10s} {s['sizes']:10s} ids={s['flow_ids']:2d} slack={s['slack']:.2f}: "
            f"E/A {g['ideal_allocation']:.3f} R/E {g['realization']:.3f} "
            f"(orig {g['original_realization']:.3f}, minmax {g['installed_realization']:.3f}) "
            f"R/P {g['total']:.3f} (orig {g['original_total']:.3f}, minmax {g['installed_total']:.3f}) "
            f"hops x{g['hop_work_over_original']:.3f}"
        )


def check(args):
    p = verify_plan(args.directory)
    bound = oracle.verify_inputs(ROOT / BOUND)
    rebuilt = 0
    for name, row in sorted(p["cases"].items()):
        fib, model, x_star = weights.bound_inputs(name, bound["cases"][name])
        for slack in p["slacks"]:
            key = f"{row['permitted_model']}-{label(slack)}"
            solution = read(args.directory / "solutions" / f"{key}.json.gz")
            s = p["solutions"][key]
            if (
                solution["model_sha256"] != row["permitted_model"]
                or not math.isclose(s["z_star"], x_star[-1], rel_tol=0, abs_tol=0)
                or solution["z_cap"] != s["z_cap"]
                or lp.regularized_certificate_checks(
                    model, solution["z_cap"], solution["certificate"]
                )
                != solution["checks"]
            ):
                raise ValueError(f"{key}: certificate check mismatch")
            override, stats = weights.reweight(
                fib, model, solution["certificate"]["x"], p["resolution"]
            )
            if stats != row["quantization"][label(slack)]:
                raise ValueError(f"{name}/{label(slack)}: quantization mismatch")
            for flow_ids in p["flow_counts"]:
                request = read(request_path(args.directory, name, slack, flow_ids))
                _, source = archived_case(name, flow_ids)
                if (
                    request["forwarding"] != override
                    or request["case"] != source["case"]
                    or request["sampling"] != source["sampling"]
                ):
                    raise ValueError(
                        f"{name}/{label(slack)}/{flow_ids}: request mismatch"
                    )
                rebuilt += 1
    calculated = lp.encoded(build_report(args.directory, p))
    stored = (args.directory / "report.json").read_bytes()
    if calculated != stored:
        raise ValueError("report replay differs")
    artifacts = {
        str(path.relative_to(args.directory)): base.sha(path)
        for path in sorted(args.directory.rglob("*"))
        if path.is_file() and path.name != "verification.json" and path.suffix != ".md"
    }
    proof = {
        "version": 1,
        "reconstructed_overrides": rebuilt,
        "checked_certificates": len(p["solutions"]),
        "checked_realizations": json.loads(stored)["realizations"],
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


def export(args):
    weights.export(args)
    (args.output / "solutions").mkdir()
    for path in sorted((args.directory / "solutions").glob("*.json.gz")):
        (args.output / "solutions" / path.name).write_bytes(path.read_bytes())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command", choices=["plan", "run", "analyze", "check", "export"]
    )
    parser.add_argument("directory", type=Path)
    parser.add_argument(
        "--binary", type=Path, default=ROOT / "target/release/spraypoint-experiments"
    )
    parser.add_argument("--result", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    args.binary = args.binary.resolve()
    if args.command == "analyze" and args.result is None:
        parser.error("analyze needs --result")
    if args.command == "export" and args.output is None:
        parser.error("export needs --output")
    {"plan": plan, "run": run, "analyze": analyze, "check": check, "export": export}[
        args.command
    ](args)
