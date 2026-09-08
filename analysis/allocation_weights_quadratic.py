"""Plateau-energy (quadratic) allocation weights with bounded peak slack.

Stage one is the archived min-max permitted-path optimum z*. Stage two keeps
the peak within a declared slack of z* and minimizes the sum of squared
normalized edge utilizations plus alpha times hop work, solved as a convex QP
by Clarabel with independently recomputed KKT residuals. The split ratios are
installed as integer weights and realized at four and sixteen flow IDs on the
frozen panel. Per solution and per archived reference, the report records the
near-maximum edge counts and summed ideal variance so the mechanism behind any
realization change is visible. Not a deployable weight design or a throughput
claim.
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
import allocation_weights_slack as slack_study
import realization_gap as gap

ROOT = weights.ROOT
GAP, BOUND, WEIGHTS, COUNT = (
    weights.GAP,
    weights.BOUND,
    count.WEIGHTS,
    slack_study.COUNT,
)
SLACK = Path("docs/sweeps/allocation-weights-slack-v1")
OBJECTIVES = [(0.0, 1e-3), (0.0, 1.0), (0.05, 1e-3), (0.05, 1.0)]
CAP_TOLERANCE = 1e-7
FLOW_COUNTS = [4, 16]
STUDY = "allocation-weights-quadratic-v1"
REFERENCES = ["original", "minmax", "hop_minimal"]

read, write = oracle.read, oracle.write


def label(objective):
    eps, alpha = objective
    return f"e{round(eps * 100):02d}-a{alpha:g}"


def identity():
    return slack_study.identity() | {
        "analysis/allocation_weights_quadratic.py": base.sha(Path(__file__))
    }


def reference_paths(name, flow_ids, reference):
    """Archived observation and request for a reference weighting at a flow count."""
    if reference == "hop_minimal":
        stem = f"{name}-s00-{flow_ids}"
        return (
            ROOT / SLACK / "observations" / f"{stem}.jsonl.gz",
            ROOT / SLACK / "requests" / f"{stem}.json.gz",
        )
    treatment = "original" if reference == "original" else "installed"
    return slack_study.archived_observation(name, flow_ids, treatment)


def profile_stats(header):
    """Near-maximum edge counts and summed ideal variance of an expected profile."""
    means = [e["mean"] for e in header["edges"]]
    peak = max(means)
    return {
        "expected_peak": peak,
        "edges_within_5pct": sum(m >= 0.95 * peak for m in means),
        "edges_within_10pct": sum(m >= 0.90 * peak for m in means),
        "summed_variance": math.fsum(e["variance"] for e in header["edges"]),
        "summed_variance_over_peak_squared": math.fsum(
            e["variance"] for e in header["edges"]
        )
        / peak**2,
    }


def plan(args):
    out = args.directory
    bound = oracle.verify_inputs(ROOT / BOUND)
    bound_report = read(ROOT / BOUND / "report.json")
    installed_plan = read(ROOT / WEIGHTS / "plan.json")
    count.verify_plan(ROOT / COUNT)
    slack_study.verify_plan(ROOT / SLACK)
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
        for objective in OBJECTIVES:
            eps, alpha = objective
            key = f"{row['permitted']}-{label(objective)}"
            path = out / "solutions" / f"{key}.json.gz"
            if key not in solutions:
                z_cap = z_star * (1 + eps) * (1 + CAP_TOLERANCE)
                solution = lp.solve_quadratic(model, z_star, z_cap, alpha)
                write(path, solution)
                solutions[key] = {
                    "sha256": base.sha(path),
                    "model": row["permitted"],
                    "slack": eps,
                    "alpha": alpha,
                    "z_star": z_star,
                    "z_cap": z_cap,
                    "checks": solution["checks"],
                }
            x = read(path)["certificate"]["x"]
            override, stats = weights.reweight(
                fib, model, x, installed_plan["resolution"]
            )
            quantization[label(objective)] = stats
            for flow_ids in FLOW_COUNTS:
                source, archived = slack_study.archived_case(name, flow_ids)
                origins[str(source.relative_to(ROOT))] = base.sha(source)
                if archived.get("forwarding") is not None:
                    raise ValueError(f"{name}: archived case carries an override")
                request = {
                    "version": 1,
                    "case": archived["case"],
                    "sampling": gap.SAMPLING,
                    "forwarding": override,
                }
                rp = out / "requests" / f"{name}-{label(objective)}-{flow_ids}.json"
                base.write(rp, request)
                requests[f"{label(objective)}-{flow_ids}"] = base.sha(rp)
        for flow_ids in FLOW_COUNTS:
            for reference in REFERENCES:
                for path in reference_paths(name, flow_ids, reference):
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
    if len(cases) != 48 or len(solutions) != 24 * len(OBJECTIVES):
        raise ValueError("unexpected panel size")
    for source in [BOUND, WEIGHTS, COUNT, SLACK]:
        for name in ["plan.json", "report.json"]:
            origins[str(source / name)] = base.sha(ROOT / source / name)
    write(
        out / "plan.json",
        {
            "version": 1,
            "study": STUDY,
            "objectives": [{"slack": e, "alpha": a} for e, a in OBJECTIVES],
            "cap_tolerance": CAP_TOLERANCE,
            "flow_counts": FLOW_COUNTS,
            "selection": "The same 48 reweightable cases, archived four- and sixteen-ID flow sets and sampling schedules as allocation-weights-slack-v1. No new graph, seed or parameter.",
            "hypothesis": "Among allocations within the slack of the min-max peak, the one with least plateau energy (sum of squared normalized utilizations) has fewer edges near its maximum and a smaller finite-flow realization factor than the min-max vertex or the hop-minimal solution. Hop work is a secondary term; the larger alpha tests whether fewer paths matter more than balance. No direction is assumed.",
            "semantics": "Convex QP: minimize sum_e (z_e/z*)^2 + alpha * hop_work subject to the state-flow model, x >= 0 and z_e <= (1+slack) z* (1+1e-7). Clarabel interior point, single thread, 1e-10 tolerances; KKT residuals recomputed independently at 1e-6. Weights are the same largest-remainder integers as before.",
            "resolution": installed_plan["resolution"],
            "source_sha256": identity(),
            "binary_sha256": base.sha(args.binary),
            "origin_sha256": origins,
            "solutions": solutions,
            "cases": cases,
            "new_qp_solves": len(solutions),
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
                "qp_solves": len(solutions),
                "max_kkt_residual": max(
                    max(s["checks"]["residuals"].values()) for s in solutions.values()
                ),
            }
        )
    )


def request_path(directory, name, objective, flow_ids):
    return weights.request_path(directory, f"{name}-{label(objective)}-{flow_ids}")


def objectives(p):
    return [(o["slack"], o["alpha"]) for o in p["objectives"]]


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
        for objective in objectives(p):
            for flow_ids in p["flow_counts"]:
                rp = request_path(args.directory, name, objective, flow_ids)
                stem = f"{name}-{label(objective)}-{flow_ids}"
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
    cases, peaks, hashes, cache = {}, {}, {}, {}

    def reference(name, flow_ids, kind, mode):
        key = (name, flow_ids, kind, mode)
        if key not in cache:
            path, request = reference_paths(name, flow_ids, kind)
            header, samples = weights.observations(path, read(request))
            summary, values, hops = weights.peaks_and_work(header, samples, mode)
            cache[key] = {
                "profile": profile_stats(header),
                "mean_peak": summary["mean_peak"],
                "p95_peak": summary["p95_peak"],
                "mean_hops": hops,
                "peaks": values,
            }
        return cache[key]

    for name, row in sorted(p["cases"].items()):
        physical, permitted = row["physical_optimum"], row["permitted_optimum"]
        entry = {
            "metadata": row["metadata"],
            "physical_optimum": physical,
            "permitted_optimum": permitted,
            "objectives": {},
        }
        for objective in objectives(p):
            eps, alpha = objective
            solution = p["solutions"][f"{row['permitted_model']}-{label(objective)}"]
            per_objective = {
                "slack": eps,
                "alpha": alpha,
                "qp": {
                    k: solution["checks"][k]
                    for k in [
                        "plateau_energy",
                        "hop_work",
                        "peak_utilization",
                        "edges_within_5pct",
                        "edges_within_10pct",
                        "active_edges",
                        "active_transitions",
                    ]
                }
                | {
                    "peak_over_permitted": solution["checks"]["peak_utilization"]
                    / permitted
                },
                "quantization": row["quantization"][label(objective)],
                "flow_counts": {},
            }
            for flow_ids in p["flow_counts"]:
                stem = f"{name}-{label(objective)}-{flow_ids}"
                path = directory / "observations" / f"{stem}.jsonl.gz"
                hashes[stem] = base.sha(path)
                header, samples = weights.observations(
                    path, read(request_path(directory, name, objective, flow_ids))
                )
                if header.get("reweighted_from") != row["calculated_forwarding_digest"]:
                    raise ValueError(f"{stem}: provenance mismatch")
                profile = profile_stats(header)
                expected = profile["expected_peak"]
                if expected > permitted * (1 + eps) * (1 + 1e-3):
                    raise ValueError(f"{stem}: expected peak exceeds the slack bound")
                modes = {}
                for mode in ["hash", "independent"]:
                    summary, values, hops = weights.peaks_and_work(
                        header, samples, mode
                    )
                    if permitted > min(values) * (1 + 1e-7):
                        raise ValueError(f"{stem}/{mode}: realized peak escaped bound")
                    peaks[(name, objective, flow_ids, mode)] = values
                    refs = {k: reference(name, flow_ids, k, mode) for k in REFERENCES}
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
                                k: {
                                    "ideal_allocation": r["profile"]["expected_peak"]
                                    / permitted,
                                    "realization": r["mean_peak"]
                                    / r["profile"]["expected_peak"],
                                    "total": r["mean_peak"] / physical,
                                    "mean_hops": r["mean_hops"],
                                    "profile": r["profile"],
                                }
                                for k, r in refs.items()
                            },
                            "excess_over_physical": (summary["mean_peak"] - expected)
                            / physical,
                            "reference_excess_over_physical": {
                                k: (r["mean_peak"] - r["profile"]["expected_peak"])
                                / physical
                                for k, r in refs.items()
                            },
                            "mean_peak_over": {
                                k: summary["mean_peak"] / r["mean_peak"]
                                for k, r in refs.items()
                            },
                            "hop_work_over_original": hops
                            / refs["original"]["mean_hops"],
                        },
                    }
                    f = modes[mode]["factors"]
                    if not math.isclose(
                        f["path_set"] * f["ideal_allocation"] * f["realization"],
                        f["total"],
                        rel_tol=1e-12,
                    ):
                        raise ValueError("decomposition identity")
                per_objective["flow_counts"][str(flow_ids)] = {
                    "profile": profile,
                    "modes": modes,
                }
            entry["objectives"][label(objective)] = per_objective
        cases[name] = entry
    comparisons = []
    for name, row in sorted(p["cases"].items()):
        m = row["metadata"]
        if m["routing"] != "spraypoint":
            continue
        other = f"{m['family']}-spf_ecmp-h1-{m['traffic']}-{m['sizes']}"
        for objective in objectives(p):
            for flow_ids in p["flow_counts"]:
                for mode in ["hash", "independent"]:
                    a = peaks[(name, objective, flow_ids, mode)]
                    entry = {
                        "family": m["family"],
                        "h": m["h"],
                        "traffic": m["traffic"],
                        "sizes": m["sizes"],
                        "objective": label(objective),
                        "flow_ids": flow_ids,
                        "mode": mode,
                    }
                    for key, b in [
                        (
                            "vs_original_ecmp",
                            reference(other, flow_ids, "original", mode)["peaks"],
                        ),
                        (
                            "vs_ecmp_same_objective",
                            peaks[(other, objective, flow_ids, mode)],
                        ),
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
    for c in cases.values():
        m = c["metadata"]
        cohort = "bridge" if m["family"] == "bridge32" else "non_bridge"
        for objective in objectives(p):
            block = c["objectives"][label(objective)]
            for flow_ids in p["flow_counts"]:
                fc = block["flow_counts"][str(flow_ids)]
                for mode in ["hash", "independent"]:
                    strata[
                        (
                            m["routing"],
                            cohort,
                            m["sizes"],
                            label(objective),
                            flow_ids,
                            mode,
                        )
                    ].append((fc["modes"][mode]["factors"], fc["profile"], block["qp"]))

    def geometric_of(rows, key):
        return weights.geometric([key(r) for r in rows])

    def arithmetic_of(rows, key):
        return weights.mean([key(r) for r in rows])

    summaries = []
    for (routing, cohort, sizes, objective, flow_ids, mode), rows in sorted(
        strata.items()
    ):
        means = {
            "ideal_allocation": geometric_of(rows, lambda r: r[0]["ideal_allocation"]),
            "realization": geometric_of(rows, lambda r: r[0]["realization"]),
            "total": geometric_of(rows, lambda r: r[0]["total"]),
            "hop_work_over_original": geometric_of(
                rows, lambda r: r[0]["hop_work_over_original"]
            ),
            "edges_within_5pct": arithmetic_of(
                rows, lambda r: r[1]["edges_within_5pct"]
            ),
            "edges_within_10pct": arithmetic_of(
                rows, lambda r: r[1]["edges_within_10pct"]
            ),
            "summed_variance_over_peak_squared": arithmetic_of(
                rows, lambda r: r[1]["summed_variance_over_peak_squared"]
            ),
            "excess_over_physical": arithmetic_of(
                rows, lambda r: r[0]["excess_over_physical"]
            ),
            "active_transitions": arithmetic_of(
                rows, lambda r: r[2]["active_transitions"]
            ),
        }
        for k in REFERENCES:
            means[f"{k}_realization"] = geometric_of(
                rows, lambda r, k=k: r[0]["reference"][k]["realization"]
            )
            means[f"{k}_total"] = geometric_of(
                rows, lambda r, k=k: r[0]["reference"][k]["total"]
            )
            means[f"mean_peak_over_{k}"] = geometric_of(
                rows, lambda r, k=k: r[0]["mean_peak_over"][k]
            )
            means[f"{k}_edges_within_5pct"] = arithmetic_of(
                rows,
                lambda r, k=k: r[0]["reference"][k]["profile"]["edges_within_5pct"],
            )
            means[f"{k}_summed_variance_over_peak_squared"] = arithmetic_of(
                rows,
                lambda r, k=k: r[0]["reference"][k]["profile"][
                    "summed_variance_over_peak_squared"
                ],
            )
            means[f"{k}_excess_over_physical"] = arithmetic_of(
                rows, lambda r, k=k: r[0]["reference_excess_over_physical"][k]
            )
        summaries.append(
            {
                "routing": routing,
                "cohort": cohort,
                "sizes": sizes,
                "objective": objective,
                "flow_ids": flow_ids,
                "mode": mode,
                "cases": len(rows),
                "means": means,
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
        g = s["means"]
        print(
            f"{s['routing']:10s} {s['sizes']:10s} ids={s['flow_ids']:2d} {s['objective']:10s}: "
            f"E/A {g['ideal_allocation']:.3f} R/E {g['realization']:.3f} "
            f"(orig {g['original_realization']:.3f} minmax {g['minmax_realization']:.3f} hop {g['hop_minimal_realization']:.3f}) "
            f"R/P {g['total']:.3f} (minmax {g['minmax_total']:.3f} hop {g['hop_minimal_total']:.3f}) "
            f"near5 {g['edges_within_5pct']:.1f} (orig {g['original_edges_within_5pct']:.1f} minmax {g['minmax_edges_within_5pct']:.1f}) "
            f"(R-E)/P {g['excess_over_physical']:.3f} (orig {g['original_excess_over_physical']:.3f} minmax {g['minmax_excess_over_physical']:.3f} hop {g['hop_minimal_excess_over_physical']:.3f}) "
            f"var/pk2 {g['summed_variance_over_peak_squared']:.2f} (orig {g['original_summed_variance_over_peak_squared']:.2f} minmax {g['minmax_summed_variance_over_peak_squared']:.2f})"
        )


def check(args):
    p = verify_plan(args.directory)
    bound = oracle.verify_inputs(ROOT / BOUND)
    rebuilt = 0
    for name, row in sorted(p["cases"].items()):
        fib, model, x_star = weights.bound_inputs(name, bound["cases"][name])
        for objective in objectives(p):
            key = f"{row['permitted_model']}-{label(objective)}"
            solution = read(args.directory / "solutions" / f"{key}.json.gz")
            s = p["solutions"][key]
            if (
                solution["model_sha256"] != row["permitted_model"]
                or s["z_star"] != x_star[-1]
                or solution["z_cap"] != s["z_cap"]
                or solution["alpha"] != s["alpha"]
                or lp.quadratic_certificate_checks(
                    model, s["z_star"], s["z_cap"], s["alpha"], solution["certificate"]
                )
                != solution["checks"]
            ):
                raise ValueError(f"{key}: certificate check mismatch")
            override, stats = weights.reweight(
                fib, model, solution["certificate"]["x"], p["resolution"]
            )
            if stats != row["quantization"][label(objective)]:
                raise ValueError(f"{name}/{label(objective)}: quantization mismatch")
            for flow_ids in p["flow_counts"]:
                request = read(request_path(args.directory, name, objective, flow_ids))
                _, source = slack_study.archived_case(name, flow_ids)
                if (
                    request["forwarding"] != override
                    or request["case"] != source["case"]
                    or request["sampling"] != source["sampling"]
                ):
                    raise ValueError(
                        f"{name}/{label(objective)}/{flow_ids}: request mismatch"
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
    {
        "plan": plan,
        "run": run,
        "analyze": analyze,
        "check": check,
        "export": slack_study.export,
    }[args.command](args)
