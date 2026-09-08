"""Unsplittable-flow oracle over the permitted path set.

For each frozen case, enumerate every complete path the installed FIB permits
for each pair, then solve a MILP that assigns each flow (or each whole pair) to
exactly one permitted path while minimizing the maximum directional
utilization. The optimum D is the best any deterministic per-flow placement
could achieve on that FIB. Compared with the fractional permitted optimum A it
gives the discrete gap D/A; compared with the realized hash mean R it gives the
placement gap R/D. No traffic is simulated, no routing is changed, and the
assignment is an analytical bound, not installable forwarding state.
"""

import argparse
import json
import math
import subprocess
import time
from collections import defaultdict
from fractions import Fraction
from pathlib import Path

import allocation_bound as lp
import allocation_oracle as oracle
import allocation_replication as base
import allocation_weights as weights
import allocation_weights_count as count
import allocation_weights_quadratic as quadratic
import allocation_weights_slack as slack_study
import numpy as np
from check_ensemble_reference import paths as fib_paths
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_matrix

ROOT = weights.ROOT
GAP, BOUND, WEIGHTS, COUNT, SLACK = (
    weights.GAP,
    weights.BOUND,
    count.WEIGHTS,
    slack_study.COUNT,
    quadratic.SLACK,
)
QUADRATIC = Path("docs/sweeps/allocation-weights-quadratic-v1")
STUDY = "unsplittable-oracle-v1"
GRANULARITIES = ["flow", "pair"]
FLOW_COUNTS = [4, 16]
PATH_BUDGET = 500_000
TIME_LIMIT = 60.0
MIP_GAP = 1e-3

read, write = oracle.read, oracle.write


def identity():
    return quadratic.identity() | {
        "analysis/unsplittable_oracle.py": base.sha(Path(__file__)),
        "analysis/check_ensemble_reference.py": base.sha(
            ROOT / "analysis/check_ensemble_reference.py"
        ),
    }


def permitted_paths(fib, pairs, budget=PATH_BUDGET):
    """Every complete permitted path per pair, in canonical order."""
    result, total = {}, 0
    for s, d in sorted(pairs):
        found = sorted({p for p, _ in fib_paths(fib, s, "spray", d)})
        if not found:
            raise ValueError(f"no permitted path for pair {(s, d)}")
        total += len(found)
        if total > budget:
            raise ValueError("permitted path enumeration exceeds budget")
        result[(s, d)] = found
    return result


def demand_classes(case, granularity):
    """Interchangeable flow classes: (pair, demand, count) for 'flow'; whole pairs for 'pair'."""
    groups = defaultdict(int)
    for f in case["flows"]:
        if f["src"] == f["dst"] or f["demand"] <= 0:
            raise ValueError("oracle requires positive remote demand")
        if granularity == "flow":
            groups[(f["src"], f["dst"], f["demand"])] += 1
        elif granularity == "pair":
            groups[(f["src"], f["dst"])] += f["demand"]
        else:
            raise ValueError("unknown granularity")
    if granularity == "flow":
        return [(s, d, demand, k) for (s, d, demand), k in sorted(groups.items())]
    return [(s, d, demand, 1) for (s, d), demand in sorted(groups.items())]


def build(paths, classes, capacities):
    """Variables: integer path counts per class and path, then the raw peak Z."""
    columns, edge_index = [], {}
    for c, (s, d, demand, k) in enumerate(classes):
        for p in paths[(s, d)]:
            columns.append((c, p, demand))
            for e in p:
                edge_index.setdefault(e, len(edge_index))
    n, m = len(columns), len(edge_index)
    er, ec, ev = [], [], []
    for j, (c, p, demand) in enumerate(columns):
        for e in p:
            er.append(edge_index[e])
            ec.append(j)
            ev.append(float(demand))
    for e, i in edge_index.items():
        er.append(i)
        ec.append(n)
        ev.append(-float(capacities[e[0]]))
    edge_matrix = coo_matrix((ev, (er, ec)), shape=(m, n + 1)).tocsr()
    cr, cc = [], []
    for j, (c, _, _) in enumerate(columns):
        cr.append(c)
        cc.append(j)
    class_matrix = coo_matrix(
        (np.ones(len(cr)), (cr, cc)), shape=(len(classes), n + 1)
    ).tocsr()
    counts = np.array([k for _, _, _, k in classes], dtype=float)
    return {
        "columns": columns,
        "edges": sorted(edge_index, key=edge_index.get),
        "edge_matrix": edge_matrix,
        "class_matrix": class_matrix,
        "counts": counts,
    }


def solve(paths, classes, capacities, time_limit=TIME_LIMIT, gap=MIP_GAP):
    model = build(paths, classes, capacities)
    n = len(model["columns"])
    objective = np.zeros(n + 1)
    objective[-1] = 1.0
    upper = np.array(
        [classes[c][3] for c, _, _ in model["columns"]] + [np.inf], dtype=float
    )
    started = time.perf_counter()
    result = milp(
        objective,
        constraints=[
            LinearConstraint(model["class_matrix"], model["counts"], model["counts"]),
            LinearConstraint(model["edge_matrix"], -np.inf, 0.0),
        ],
        integrality=np.array([1] * n + [0]),
        bounds=Bounds(np.zeros(n + 1), upper),
        options={"disp": False, "time_limit": time_limit, "mip_rel_gap": gap},
    )
    elapsed = time.perf_counter() - started
    if result.x is None:
        raise ValueError(f"unsplittable solver produced no solution: {result.message}")
    assignment = [round(v) for v in result.x[:-1]]
    if max(abs(v - a) for v, a in zip(result.x[:-1], assignment)) > 1e-6:
        raise ValueError("non-integral incumbent")
    return {
        "status": int(result.status),
        "message": str(result.message),
        "assignment": assignment,
        "columns": [[c, list(p)] for c, p, _ in model["columns"]],
        "raw_peak": float(result.fun),
        "dual_bound": float(result.mip_dual_bound),
        "mip_gap": float(result.mip_gap),
        "seconds": elapsed,
    }


def verify(solution, classes, paths, capacities):
    """Exact recomputation of the incumbent's loads, feasibility and peak."""
    columns = [(c, tuple(tuple(e) for e in p)) for c, p in solution["columns"]]
    if columns != [(c, p) for c, p, _ in build(paths, classes, capacities)["columns"]]:
        raise ValueError("column order mismatch")
    used = defaultdict(int)
    loads = defaultdict(int)
    for (c, p), n in zip(columns, solution["assignment"]):
        if n < 0:
            raise ValueError("negative assignment")
        used[c] += n
        for e in p:
            loads[e] += classes[c][2] * n
    if any(used[c] != k for c, (_, _, _, k) in enumerate(classes)):
        raise ValueError("class counts violated")
    peak = max(Fraction(v, capacities[e[0]]) for e, v in loads.items())
    if not math.isclose(float(peak), solution["raw_peak"], rel_tol=1e-9, abs_tol=1e-12):
        raise ValueError("recorded peak differs from recomputed peak")
    if solution["dual_bound"] > float(peak) * (1 + 1e-9) + 1e-12:
        raise ValueError("dual bound exceeds incumbent")
    return peak, dict(loads)


def case_inputs(name, flow_ids):
    if flow_ids == 4:
        path = ROOT / GAP / "requests" / f"{name}.json.gz"
    else:
        path = ROOT / COUNT / "requests" / f"{name}-original.json.gz"
    return path, read(path)["case"]


def realized(name, flow_ids, weighting, mode="hash"):
    """Archived realized peaks for a weighting: mean, minimum and expected peak."""
    if weighting == "quadratic":
        stem = f"{name}-e00-a0.001-{flow_ids}"
        obs = ROOT / QUADRATIC / "observations" / f"{stem}.jsonl.gz"
        req = ROOT / QUADRATIC / "requests" / f"{stem}.json.gz"
    else:
        obs, req = quadratic.reference_paths(name, flow_ids, weighting)
    header, samples = weights.observations(obs, read(req))
    summary, values, hops = weights.peaks_and_work(header, samples, mode)
    return {
        "expected_peak": max(e["mean"] for e in header["edges"]),
        "mean_peak": summary["mean_peak"],
        "minimum_peak": min(values),
        "p95_peak": summary["p95_peak"],
        "mean_hops": hops,
    }, (obs, req)


def plan(args):
    out = args.directory
    bound = oracle.verify_inputs(ROOT / BOUND)
    bound_report = read(ROOT / BOUND / "report.json")
    out.mkdir(parents=True, exist_ok=True)
    (out / "solutions").mkdir(exist_ok=True)
    if (out / "plan.json").exists():
        raise ValueError("plan already complete; use a fresh directory")
    cases, origins = {}, {}
    for name, row in sorted(bound["cases"].items()):
        fib, _, _ = weights.bound_inputs(name, row)
        entry = {
            "metadata": row["metadata"],
            "calculated_forwarding_digest": row["forwarding_digest"],
            "physical_optimum": bound_report["cases"][name]["physical_optimum"],
            "permitted_optimum": bound_report["cases"][name]["permitted_optimum"],
            "solutions": {},
        }
        for flow_ids in FLOW_COUNTS:
            source, case = case_inputs(name, flow_ids)
            origins[str(source.relative_to(ROOT))] = base.sha(source)
            capacities = {e["id"]: e["capacity"] for e in case["graph"]["edges"]}
            pairs = {(f["src"], f["dst"]) for f in case["flows"]}
            paths = permitted_paths(fib, pairs)
            scale = Fraction(
                case["demand_scale"]["numerator"], case["demand_scale"]["denominator"]
            )
            for granularity in GRANULARITIES:
                if granularity == "pair" and flow_ids != FLOW_COUNTS[0]:
                    continue  # pair totals do not depend on flow count
                classes = demand_classes(case, granularity)
                key = f"{granularity}-{flow_ids}"
                path = out / "solutions" / f"{name}-{key}.json.gz"
                if path.exists():
                    # Resume: reuse a completed solve after exact re-verification.
                    solution = read(path)
                    if (
                        solution["case_sha256"] != base.sha(source)
                        or [tuple(c) for c in solution["classes"]] != classes
                    ):
                        raise ValueError(f"{name}-{key}: stale solution")
                else:
                    solution = solve(paths, classes, capacities) | {
                        "case_sha256": base.sha(source),
                        "granularity": granularity,
                        "flow_ids": flow_ids,
                        "classes": classes,
                        "path_counts": {
                            f"{s}-{d}": len(p) for (s, d), p in sorted(paths.items())
                        },
                    }
                    write(path, solution)
                peak, _ = verify(solution, classes, paths, capacities)
                entry["solutions"][key] = {
                    "sha256": base.sha(path),
                    "status": solution["status"],
                    "mip_gap": solution["mip_gap"],
                    "seconds": solution["seconds"],
                    "classes": len(classes),
                    "columns": len(solution["columns"]),
                    "paths": sum(len(p) for p in paths.values()),
                    "optimum_utilization": float(peak * scale),
                    "dual_bound_utilization": solution["dual_bound"] * float(scale),
                }
                print(
                    f"{name} {key}: D={float(peak * scale):.6g} status={solution['status']} "
                    f"gap={solution['mip_gap']:.2e} {solution['seconds']:.1f}s "
                    f"paths={entry['solutions'][key]['paths']}",
                    flush=True,
                )
        cases[name] = entry
    for source in [BOUND, WEIGHTS, COUNT, SLACK, QUADRATIC]:
        for label in ["plan.json", "report.json"]:
            origins[str(source / label)] = base.sha(ROOT / source / label)
    write(
        out / "plan.json",
        {
            "version": 1,
            "study": STUDY,
            "granularities": GRANULARITIES,
            "flow_counts": FLOW_COUNTS,
            "time_limit_seconds": TIME_LIMIT,
            "mip_rel_gap": MIP_GAP,
            "selection": "All 64 realization-gap-v1 cases at four and sixteen flow IDs per pair, on the archived FIBs and pair demands. Pair-level assignment is flow-count independent and solved once.",
            "hypothesis": "The discrete gap D/A between the best unsplittable placement and the fractional permitted optimum is small compared with the placement gap R/D between random hash realization and the best placement; elephant cases carry most of the discrete gap. No direction is assumed.",
            "semantics": "Each flow class (flows of one pair with equal demand, or one whole pair) is assigned integer counts to complete permitted paths; minimize the maximum directional utilization. HiGHS branch-and-bound through SciPy with relative gap 0 and a wall-clock limit; incumbents are recomputed exactly, dual bounds are the solver's and not independently certified.",
            "source_sha256": identity(),
            "origin_sha256": origins,
            "cases": cases,
            "milp_solves": sum(len(c["solutions"]) for c in cases.values()),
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
                "milp_solves": sum(len(c["solutions"]) for c in cases.values()),
            }
        )
    )


def verify_plan(directory):
    p = read(directory / "plan.json")
    for path, sha in p["origin_sha256"].items():
        if base.sha(ROOT / path) != sha:
            raise ValueError(f"origin input changed: {path}")
    for name, row in p["cases"].items():
        for key, s in row["solutions"].items():
            if (
                base.sha(directory / "solutions" / f"{name}-{key}.json.gz")
                != s["sha256"]
            ):
                raise ValueError(f"solution changed: {name}-{key}")
    return p


WEIGHTINGS = ["original", "minmax", "hop_minimal", "quadratic"]


def available_weightings(routing):
    """SPF-single has one path per entry and was never reweighted beyond the archive."""
    return WEIGHTINGS[:2] if routing == "spf_single" else WEIGHTINGS


def build_report(directory, p):
    cases, origins = {}, {}
    for name, row in sorted(p["cases"].items()):
        physical, permitted = row["physical_optimum"], row["permitted_optimum"]
        pair = row["solutions"][f"pair-{p['flow_counts'][0]}"]
        entry = {
            "metadata": row["metadata"],
            "physical_optimum": physical,
            "permitted_optimum": permitted,
            "path_set_factor": permitted / physical,
            "pair_optimum": pair["optimum_utilization"],
            "pair_discrete_gap": pair["optimum_utilization"] / permitted,
            "pair_status": pair["status"],
            "flow_counts": {},
        }
        for flow_ids in p["flow_counts"]:
            s = row["solutions"][f"flow-{flow_ids}"]
            d = s["optimum_utilization"]
            if d < permitted * (1 - 1e-9):
                raise ValueError(
                    f"{name}/{flow_ids}: discrete optimum below fractional bound"
                )
            block = {
                "flow_optimum": d,
                "flow_dual_bound": s["dual_bound_utilization"],
                "status": s["status"],
                "mip_gap": s["mip_gap"],
                "paths": s["paths"],
                "discrete_gap": d / permitted,
                "discrete_gap_lower_bound": max(s["dual_bound_utilization"], permitted)
                / permitted,
                "discrete_over_physical": d / physical,
                "weightings": {},
            }
            for weighting in available_weightings(row["metadata"]["routing"]):
                r, sources = realized(name, flow_ids, weighting)
                for src in sources:
                    origins[str(src.relative_to(ROOT))] = base.sha(src)
                if r["minimum_peak"] < d * (1 - 1e-9):
                    raise ValueError(
                        f"{name}/{flow_ids}/{weighting}: realization below oracle"
                    )
                block["weightings"][weighting] = {
                    **r,
                    "ideal_allocation": r["expected_peak"] / permitted,
                    "realization": r["mean_peak"] / r["expected_peak"],
                    "placement_gap": r["mean_peak"] / d,
                    "best_draw_over_oracle": r["minimum_peak"] / d,
                    "total": r["mean_peak"] / physical,
                }
            entry["flow_counts"][str(flow_ids)] = block
        cases[name] = entry
    strata = defaultdict(list)
    for c in cases.values():
        m = c["metadata"]
        cohort = "bridge" if m["family"] == "bridge32" else "non_bridge"
        for flow_ids in p["flow_counts"]:
            strata[(m["routing"], cohort, m["sizes"], flow_ids)].append(c)
    summaries = []
    for (routing, cohort, sizes, flow_ids), rows in sorted(strata.items()):
        fc = [c["flow_counts"][str(flow_ids)] for c in rows]
        means = {
            "path_set_factor": weights.geometric([c["path_set_factor"] for c in rows]),
            "discrete_gap": weights.geometric([b["discrete_gap"] for b in fc]),
            "discrete_gap_lower_bound": weights.geometric(
                [b["discrete_gap_lower_bound"] for b in fc]
            ),
            "pair_discrete_gap": weights.geometric(
                [c["pair_discrete_gap"] for c in rows]
            ),
            "discrete_over_physical": weights.geometric(
                [b["discrete_over_physical"] for b in fc]
            ),
            "exact": sum(b["mip_gap"] <= 1e-9 and b["status"] == 0 for b in fc),
        }
        for weighting in available_weightings(routing):
            for key in ["ideal_allocation", "realization", "placement_gap", "total"]:
                means[f"{weighting}_{key}"] = weights.geometric(
                    [b["weightings"][weighting][key] for b in fc]
                )
        summaries.append(
            {
                "routing": routing,
                "cohort": cohort,
                "sizes": sizes,
                "flow_ids": flow_ids,
                "cases": len(rows),
                "geometric_means": means,
            }
        )
    return {
        "version": 1,
        "study": STUDY,
        "plan_sha256": base.sha(directory / "plan.json"),
        "origin_sha256": origins,
        "cases": cases,
        "strata": summaries,
    }


def analyze(args):
    p = verify_plan(args.directory)
    report = build_report(args.directory, p)
    write(args.result, report)
    for s in report["strata"]:
        if s["cohort"] != "non_bridge":
            continue
        g = s["geometric_means"]
        line = (
            f"{s['routing']:10s} {s['sizes']:10s} ids={s['flow_ids']:2d}: "
            f"D/A {g['discrete_gap_lower_bound']:.3f}-{g['discrete_gap']:.3f} "
            f"(pair {g['pair_discrete_gap']:.3f}) exact {g['exact']}/{s['cases']} | "
            f"R/D orig {g['original_placement_gap']:.3f} minmax {g['minmax_placement_gap']:.3f} "
        )
        if s["routing"] != "spf_single":
            line += (
                f"hop {g['hop_minimal_placement_gap']:.3f} "
                f"quad {g['quadratic_placement_gap']:.3f} "
            )
        print(
            line
            + f"| D/P {g['discrete_over_physical']:.3f} R/P orig {g['original_total']:.3f} "
            f"minmax {g['minmax_total']:.3f}"
        )


def check(args):
    p = verify_plan(args.directory)
    bound = oracle.verify_inputs(ROOT / BOUND)
    verified = 0
    for name, row in sorted(p["cases"].items()):
        fib, _, _ = weights.bound_inputs(name, bound["cases"][name])
        for key in row["solutions"]:
            solution = read(args.directory / "solutions" / f"{name}-{key}.json.gz")
            source, case = case_inputs(name, solution["flow_ids"])
            if base.sha(source) != solution["case_sha256"]:
                raise ValueError(f"{name}-{key}: case changed")
            capacities = {e["id"]: e["capacity"] for e in case["graph"]["edges"]}
            pairs = {(f["src"], f["dst"]) for f in case["flows"]}
            paths = permitted_paths(fib, pairs)
            classes = [tuple(c) for c in solution["classes"]]
            if classes != demand_classes(case, solution["granularity"]):
                raise ValueError(f"{name}-{key}: classes changed")
            peak, _ = verify(solution, classes, paths, capacities)
            scale = Fraction(
                case["demand_scale"]["numerator"], case["demand_scale"]["denominator"]
            )
            if not math.isclose(
                float(peak * scale),
                row["solutions"][key]["optimum_utilization"],
                rel_tol=1e-12,
            ):
                raise ValueError(f"{name}-{key}: optimum mismatch")
            verified += 1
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
        "verified_incumbents": verified,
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
    out = args.directory if args.output is None else args.output
    out.mkdir(parents=True, exist_ok=False)
    (out / "solutions").mkdir()
    for path in sorted((args.directory / "solutions").glob("*.json.gz")):
        (out / "solutions" / path.name).write_bytes(path.read_bytes())
    for name in ["plan.json", "report.json"]:
        (out / name).write_bytes((args.directory / name).read_bytes())
    print(f"exported to {out}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["plan", "analyze", "check", "export"])
    parser.add_argument("directory", type=Path)
    parser.add_argument("--result", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.command == "analyze" and args.result is None:
        parser.error("analyze needs --result")
    if args.command == "export" and args.output is None:
        parser.error("export needs --output")
    {"plan": plan, "analyze": analyze, "check": check, "export": export}[args.command](
        args
    )
