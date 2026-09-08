"""Selective coarsening: gate variance reduction to peak-risk states.

[allocation-variance-v1](../docs/sweeps/allocation-variance-v1/README.md) coarsens
every split state by one threshold. That pays expected-load cost at states whose
edges can never set the peak, so its closing note proposed targeting only the
states that feed edges near the expected maximum. This study tests that.

A risk set is the edges scoring within a margin of the top score under the
control's analytic profile, by one of two gates: the expected load alone, or
the one-sigma envelope mean + k*sd with k = 1.5 transferred unchanged from the
variance study's fitted value. A state is coarsened only if one of its
transitions lands on a risk edge; every other state keeps its full support. The
min-max LP is then re-solved on the surviving arcs, as in the `resolve` family,
which dominated pure renormalization below tau = 0.5.

Margin 1.00 admits every edge and must therefore reproduce the uniform study's
override byte-for-byte; that identity is asserted, not assumed. This is a
fixed-panel diagnostic on already inspected fixtures, not a deployable weight
design, a routing-algorithm change, or a throughput measurement.
"""

import argparse
import gzip
import hashlib
import json
import math
import subprocess
from pathlib import Path

import allocation_bound as lp
import allocation_oracle as oracle
import allocation_replication as base
import allocation_variance as uniform
import allocation_weights as weights
import allocation_weights_count as count
import realization_gap as gap

ROOT = weights.ROOT
GAP, BOUND = weights.GAP, weights.BOUND
WEIGHTS = count.WEIGHTS
VARIANCE = Path("docs/sweeps/allocation-variance-v1")
STUDY = "allocation-selective-v1"

GATES = ["mean", "sigma"]
TAUS = [0.10, 0.20, 0.30]
MARGINS = [0.00, 0.05, 0.10, 0.25, 0.50, 1.00]
ENVELOPE_K = 1.5
UNIFORM_MARGIN = 1.00
CONTROL = "minmax"
PROFILE_SAMPLING = [{"mode": "hash", "master_seed": 0, "seeds": [2000000]}]

read, write = oracle.read, oracle.write


def identity():
    return uniform.identity() | {
        "analysis/allocation_selective.py": base.sha(Path(__file__))
    }


def label(gate, margin, tau):
    return f"{gate}-{round(margin * 100):03d}-{round(tau * 100):02d}"


WEIGHTINGS = [CONTROL] + [label(g, m, t) for g in GATES for m in MARGINS for t in TAUS]


def profile(binary, request, directory, tag):
    """Analytic per-edge moments of an installed state.

    The runner's header is independent of the sampling schedule, so one draw is
    enough and the profile is an input to planning rather than a measurement.
    """
    path = directory / f"{tag}.json"
    base.write(path, request | {"sampling": PROFILE_SAMPLING})
    rows = subprocess.check_output([str(binary), "realization", str(path)]).splitlines()
    header = json.loads(rows[0])
    path.unlink()
    if header["error"] is not None:
        raise ValueError(f"{tag}: unsupported case in an intact panel")
    return header["edges"]


def risk_set(edges, gate, margin, k=ENVELOPE_K):
    """Edge indices scoring within `margin` of the top score.

    The mean gate uses expected load only and is therefore independent of flow
    count. The sigma gate adds k standard deviations, so it follows the
    sum of squared flow sizes and tightens as flows get finer.
    """
    if gate == "mean":
        score = [e["mean"] for e in edges]
    elif gate == "sigma":
        score = [e["mean"] + k * math.sqrt(e["variance"]) for e in edges]
    else:
        raise ValueError(f"unknown gate {gate}")
    if not 0.0 <= margin <= 1.0:
        raise ValueError("margin must lie in [0, 1]")
    top = max(score)
    if top <= 0:
        raise ValueError("empty expected profile")
    return {i for i, s in enumerate(score) if s >= (1 - margin) * top}


def selective_support(model, x, tau, risk):
    """Transitions surviving a threshold applied only to peak-risk states.

    A state is gated when any of its transitions lands on a risk edge. Gated
    states drop shares below tau and always keep their largest; ungated states
    keep their entire support, so the routing stays a feasible flow either way.
    A risk set covering every edge reduces exactly to the uniform threshold.
    """
    if not 0.0 < tau <= 0.5:
        raise ValueError("threshold must lie in (0, 0.5]")
    flows = [max(float(v), 0.0) for v in x[: len(model["transitions"])]]
    keep = set()
    for indices in uniform.split_states(model).values():
        total = math.fsum(flows[i] for i in indices)
        if total <= weights.FLOW_TOLERANCE:
            continue
        if not any(model["transitions"][i][5] in risk for i in indices):
            keep |= set(indices)
            continue
        chosen = {i for i in indices if flows[i] / total >= tau}
        keep |= chosen or {max(indices, key=lambda i: (flows[i], -i))}
    return keep


def weightings(name, row, edges, uniform_overrides):
    """Every installed override for one case at one flow count.

    `edges` is the control's analytic profile at this flow count;
    `uniform_overrides` maps a threshold to the archived uniform `resolve`
    override, which the margin-1.00 entries must reproduce exactly.
    """
    fib, model, x = weights.bound_inputs(name, row)
    archived = read(ROOT / WEIGHTS / "requests" / f"{name}.json.gz")["forwarding"]
    control, stats = weights.reweight(fib, model, x)
    if control != archived:
        raise ValueError(f"{name}: control differs from allocation-weights-v1")
    built = {CONTROL: (control, stats, None, None)}
    for gate in GATES:
        for margin in MARGINS:
            risk = risk_set(edges, gate, margin)
            for tau in TAUS:
                keep = selective_support(model, x, tau, risk)
                sub = uniform.restricted(model, keep)
                solution = lp.solve(sub)
                if max(solution["checks"]["residuals"].values()) > lp.CHECK_TOL:
                    raise ValueError(f"{name}: certificate rejected at {gate}/{tau}")
                override, gated_stats = weights.reweight(
                    fib, model, uniform.lift(model, sub, solution["certificate"]["x"])
                )
                key = label(gate, margin, tau)
                if margin == UNIFORM_MARGIN and override != uniform_overrides[tau]:
                    raise ValueError(
                        f"{name}-{key}: does not reproduce the uniform run"
                    )
                built[key] = (override, gated_stats, solution, len(risk))
    if sorted(built) != sorted(WEIGHTINGS):
        raise ValueError(f"{name}: unexpected weighting set")
    return built


def plan(args):
    out = args.directory
    bound = oracle.verify_inputs(ROOT / BOUND)
    installed = read(ROOT / WEIGHTS / "plan.json")
    variance_plan = read(ROOT / VARIANCE / "plan.json")
    variance_report = read(ROOT / VARIANCE / "report.json")
    if variance_plan["surrogate_k"][:1] and ENVELOPE_K != variance_report["fitted_k"]:
        raise ValueError("envelope k is not the variance study's fitted value")
    out.mkdir(parents=True, exist_ok=False)
    for name in ["requests", "observations", "solutions"]:
        (out / name).mkdir()
    cases, origins, solves = {}, {}, 0
    regenerated = {}
    for origin, prefix, family in gap.GRAPHS:
        for flow_ids in uniform.FLOW_COUNTS:
            graph, request, path = count.weighted_request(origin, prefix, flow_ids)
            origins[str(path.relative_to(ROOT))] = base.sha(path)
            wp = out / f"weighted-{family}-{flow_ids}.json"
            base.write(wp, request)
            for index in range(1, 32, 2):
                case = json.loads(
                    subprocess.check_output(
                        [str(args.binary), "weighted-case", str(wp), str(index)]
                    )
                )
                regenerated[count.case_name(family, case, index), flow_ids] = (
                    graph,
                    case,
                )
    for name, row in sorted(bound["cases"].items()):
        if row["metadata"]["routing"] != "spraypoint":
            continue
        archived = read(ROOT / GAP / "requests" / f"{name}.json.gz")
        origins[str(GAP / "requests" / f"{name}.json.gz")] = base.sha(
            ROOT / GAP / "requests" / f"{name}.json.gz"
        )
        result = read(ROOT / BOUND / "report.json")["cases"][name]
        entry = {
            "metadata": row["metadata"],
            "case_digest": row["case_digest"],
            "calculated_forwarding_digest": row["forwarding_digest"],
            "permitted_model": row["permitted"],
            "physical_optimum": result["physical_optimum"],
            "permitted_optimum": result["permitted_optimum"],
            "weightings": {},
            "requests": {},
            "flow_counts": {},
            "risk_sizes": {},
            "control_expected_peak": {},
        }
        for flow_ids in uniform.FLOW_COUNTS:
            graph, case = regenerated[name, flow_ids]
            if flow_ids == 4:
                # Reconstruction control: the archived four-ID case, exactly.
                if case != archived["case"]:
                    raise ValueError(f"{name}: cannot reproduce the archived case")
            elif not count.same_demand_matrix(case, archived["case"]):
                raise ValueError(f"{name}: flow count changed the demand matrix")
            entry["graph"] = graph
            entry["flow_counts"][str(flow_ids)] = len(case["flows"])
            fib, model, x = weights.bound_inputs(name, row)
            control, _ = weights.reweight(fib, model, x)
            edges = profile(
                args.binary,
                {"version": 1, "case": case, "forwarding": control},
                out,
                f"profile-{name}-{flow_ids}",
            )
            peak = max(e["mean"] for e in edges)
            archived_peak = variance_report["cases"][name][f"{CONTROL}-{flow_ids}"][
                "expected_peak"
            ]
            if not math.isclose(peak, archived_peak, rel_tol=1e-12):
                raise ValueError(f"{name}-{flow_ids}: control profile disagrees")
            entry["control_expected_peak"][str(flow_ids)] = peak
            # Rebuild the uniform resolve overrides with the variance study's
            # own helpers, and cross-check each certificate against its archive.
            uniform_overrides = {}
            for tau in TAUS:
                sub = uniform.restricted(model, uniform.support(model, x, tau))
                solution = lp.solve(sub)
                archived_solution = read(
                    ROOT
                    / VARIANCE
                    / "solutions"
                    / f"{name}-{uniform.label('resolve', tau)}.json.gz"
                )
                if archived_solution["checks"] != solution["checks"]:
                    raise ValueError(
                        f"{name}: uniform certificate differs from allocation-variance-v1"
                    )
                uniform_overrides[tau] = weights.reweight(
                    fib, model, uniform.lift(model, sub, solution["certificate"]["x"])
                )[0]
            built = weightings(name, row, edges, uniform_overrides)
            for weighting, (override, stats, solution, size) in sorted(built.items()):
                request = {
                    "version": 1,
                    "case": case,
                    "forwarding": override,
                    "sampling": gap.SAMPLING,
                }
                rp = out / "requests" / f"{name}-{weighting}-{flow_ids}.json"
                base.write(rp, request)
                entry["requests"][f"{weighting}-{flow_ids}"] = base.sha(rp)
                record = {
                    "quantization": stats,
                    "profile": uniform.group_profile(override),
                }
                if solution is not None:
                    sp = out / "solutions" / f"{name}-{weighting}-{flow_ids}.json.gz"
                    write(sp, solution)
                    solves += 1
                    record["solution"] = {
                        "sha256": base.sha(sp),
                        "restricted_transitions": len(solution["certificate"]["x"]) - 1,
                        "restricted_optimum": solution["certificate"]["x"][-1],
                        "checks": solution["checks"],
                    }
                    entry["risk_sizes"][f"{weighting}-{flow_ids}"] = size
                entry["weightings"][f"{weighting}-{flow_ids}"] = record
        # The mean gate reads only expected loads, which do not depend on flow
        # count, so its overrides must coincide across counts.
        for gate, margin, tau in [
            (g, m, t) for g in ["mean"] for m in MARGINS for t in TAUS
        ]:
            key = label(gate, margin, tau)
            a, b = (
                entry["weightings"][f"{key}-{n}"]["solution"]["restricted_optimum"]
                for n in uniform.FLOW_COUNTS
            )
            if not math.isclose(a, b, rel_tol=1e-9):
                raise ValueError(f"{name}-{key}: mean gate changed with flow count")
        cases[name] = entry
    if len(cases) != 32:
        raise ValueError("unexpected frozen panel size")
    for path in [
        ROOT / BOUND / "plan.json",
        ROOT / BOUND / "report.json",
        ROOT / WEIGHTS / "plan.json",
        ROOT / VARIANCE / "plan.json",
        ROOT / VARIANCE / "report.json",
    ]:
        origins[str(path.relative_to(ROOT))] = base.sha(path)
    write(
        out / "plan.json",
        {
            "version": 1,
            "study": STUDY,
            "selection": (
                "The 32 SprayPoint cases of allocation-bound-v1 at four and "
                "sixteen flow IDs per pair, exactly the allocation-variance-v1 "
                "panel, FIBs, demands and sampling schedules. Only the choice "
                "of which split states are coarsened changes. The 24 non-bridge "
                "cases are the headline stratum; bridge32 is reported separately."
            ),
            "hypothesis": (
                "H1 dominance, as proposed by allocation-variance-v1: gating "
                "coarsening to peak-risk states attains a lower geometric-mean "
                "realized peak than the best uniform threshold, because it "
                "avoids expected-load cost at states that cannot set the peak. "
                "H2 gate: the one-sigma envelope gate beats the expected-load "
                "gate at comparable risk-set size, since realized maxima "
                "frequently land outside the near-tied expected-peak edges. "
                "H3 mechanism: gating lowers the ideal-allocation factor more "
                "than it gives back in realization factor. "
                "H4 flow count: gating helps more at four IDs than at sixteen, "
                "where less variance is available to target."
            ),
            "semantics": (
                "Risk sets come from the control's analytic profile at the same "
                "flow count, obtained from the runner's header, which is "
                "independent of the sampling schedule. A state is coarsened "
                "when any of its transitions lands on a risk edge; ungated "
                "states keep their full support. Margin 1.00 admits every edge "
                "and reproduces the allocation-variance-v1 resolve override "
                "byte-for-byte, which the planner asserts. The mean gate is "
                "flow-count independent and its overrides are asserted equal "
                "across counts. Weights remain largest-remainder integers with "
                "a minimum of one, so no nexthop is removed and every request "
                "is a pure reweighting of the archived FIB."
            ),
            "resolution": installed["resolution"],
            "gates": GATES,
            "thresholds": TAUS,
            "margins": MARGINS,
            "envelope_k": ENVELOPE_K,
            "envelope_k_source": "allocation-variance-v1 fitted k, transferred unchanged",
            "weightings": WEIGHTINGS,
            "flow_counts": uniform.FLOW_COUNTS,
            "source_sha256": identity(),
            "binary_sha256": base.sha(args.binary),
            "solver": {
                "scipy": lp.scipy.__version__,
                "method": "highs-ds",
                "options": lp.OPTIONS,
                "check_tolerance": lp.CHECK_TOL,
            },
            "origin_sha256": origins,
            "cases": cases,
            "new_lp_solves": solves,
            "requests": sum(len(c["requests"]) for c in cases.values()),
            "revision": subprocess.check_output(
                ["jj", "log", "--no-graph", "-r", "@", "-T", "change_id"],
                text=True,
            ).strip(),
        },
    )
    print(
        json.dumps(
            {
                "planned_cases": len(cases),
                "weightings_per_case_per_count": len(WEIGHTINGS),
                "requests": sum(len(c["requests"]) for c in cases.values()),
                "restricted_lp_solves": solves,
                "realizations": sum(len(c["requests"]) for c in cases.values())
                * sum(len(s["seeds"]) for s in gap.SAMPLING),
            }
        )
    )


def request_path(directory, name, weighting, flow_ids):
    return weights.request_path(directory, f"{name}-{weighting}-{flow_ids}")


def verify_plan(directory, binary=None):
    p = read(directory / "plan.json")
    if binary is not None and (
        p["source_sha256"] != identity() or p["binary_sha256"] != base.sha(binary)
    ):
        raise ValueError("implementation changed after planning")
    if (
        p["weightings"] != WEIGHTINGS
        or p["flow_counts"] != uniform.FLOW_COUNTS
        or p["envelope_k"] != ENVELOPE_K
    ):
        raise ValueError("weighting grid changed after planning")
    for path, sha in p["origin_sha256"].items():
        if base.sha(ROOT / path) != sha:
            raise ValueError(f"origin input changed: {path}")
    for name, row in p["cases"].items():
        for key, sha in row["requests"].items():
            weighting, flow_ids = key.rsplit("-", 1)
            rp = request_path(directory, name, weighting, flow_ids)
            raw = rp.read_bytes()
            if rp.suffix == ".gz":
                raw = gzip.decompress(raw)
            if hashlib.sha256(raw).hexdigest() != sha:
                raise ValueError(f"request changed: {name}-{key}")
    return p


def run(args):
    p = verify_plan(args.directory, args.binary)
    for name, row in sorted(p["cases"].items()):
        for key in sorted(row["requests"]):
            weighting, flow_ids = key.rsplit("-", 1)
            rp = request_path(args.directory, name, weighting, flow_ids)
            path = args.directory / "observations" / f"{name}-{key}.jsonl.gz"
            marker = path.with_suffix(".done.json")
            if marker.exists():
                if read(marker)["sha256"] != base.sha(path):
                    raise ValueError("checkpoint changed")
                continue
            if path.exists():
                raise ValueError(f"incomplete checkpoint {path}; preserve and diagnose")
            raw = subprocess.check_output([str(args.binary), "realization", str(rp)])
            rows = [json.loads(line) for line in raw.splitlines()]
            header, _ = gap.validate(rows, read(rp))
            if (
                header["error"] is not None
                or header.get("reweighted_from") != row["calculated_forwarding_digest"]
                or header["flow_count"] != row["flow_counts"][flow_ids]
            ):
                raise ValueError(f"{name}-{key}: override was not applied")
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
            print(f"completed {name}-{key}", flush=True)


def geometric(values):
    return math.exp(math.fsum(math.log(v) for v in values) / len(values))


def build_report(directory, p):
    rows = {}
    for name, row in sorted(p["cases"].items()):
        rows[name] = {}
        for key in sorted(row["requests"]):
            weighting, flow_ids = key.rsplit("-", 1)
            request = read(request_path(directory, name, weighting, flow_ids))
            rows[name][key] = uniform.measure(directory, name, key, request)
    groups = uniform.strata(p["cases"])

    def ratio(name, key):
        return (
            rows[name][key]["modes"]["hash"]["mean_peak"]
            / p["cases"][name]["physical_optimum"]
        )

    tables = {}
    for stratum, names in groups.items():
        tables[stratum] = {}
        for flow_ids in uniform.FLOW_COUNTS:
            control = [ratio(n, f"{CONTROL}-{flow_ids}") for n in names]
            table = {}
            for weighting in WEIGHTINGS:
                key = f"{weighting}-{flow_ids}"
                rp = [ratio(n, key) for n in names]
                table[weighting] = {
                    "realized_over_physical": geometric(rp),
                    "ideal_allocation_factor": geometric(
                        [
                            rows[n][key]["expected_peak"]
                            / p["cases"][n]["permitted_optimum"]
                            for n in names
                        ]
                    ),
                    "realization_factor": geometric(
                        [
                            rows[n][key]["modes"]["hash"]["realization_factor"]
                            for n in names
                        ]
                    ),
                    "summed_variance_ratio": geometric(
                        [
                            max(rows[n][key]["summed_variance"], 1e-300)
                            / max(
                                rows[n][f"{CONTROL}-{flow_ids}"]["summed_variance"],
                                1e-300,
                            )
                            for n in names
                        ]
                    ),
                    "cases_below_control": sum(
                        a < b - 1e-12 for a, b in zip(rp, control)
                    ),
                    "mean_risk_edges": (
                        math.fsum(p["cases"][n]["risk_sizes"][key] for n in names)
                        / len(names)
                        if weighting != CONTROL
                        else None
                    ),
                }
            table["per_case_oracle"] = {
                "realized_over_physical": geometric(
                    [
                        min(ratio(n, f"{w}-{flow_ids}") for w in WEIGHTINGS)
                        for n in names
                    ]
                )
            }
            tables[stratum][str(flow_ids)] = table

    uniform_keys = [label(g, UNIFORM_MARGIN, t) for g in GATES for t in TAUS]
    selective_keys = [
        label(g, m, t)
        for g in GATES
        for m in MARGINS
        if m != UNIFORM_MARGIN
        for t in TAUS
    ]
    verdicts = {}
    for flow_ids in uniform.FLOW_COUNTS:
        names = groups["non_bridge"]
        t = tables["non_bridge"][str(flow_ids)]
        best_uniform = min(uniform_keys, key=lambda w: t[w]["realized_over_physical"])
        best_selective = min(
            selective_keys, key=lambda w: t[w]["realized_over_physical"]
        )
        per_tau = {}
        for tau in TAUS:
            u = min(
                (label(g, UNIFORM_MARGIN, tau) for g in GATES),
                key=lambda w: t[w]["realized_over_physical"],
            )
            s = min(
                (
                    label(g, m, tau)
                    for g in GATES
                    for m in MARGINS
                    if m != UNIFORM_MARGIN
                ),
                key=lambda w: t[w]["realized_over_physical"],
            )
            per_tau[str(tau)] = {
                "uniform": u,
                "uniform_realized": t[u]["realized_over_physical"],
                "selective": s,
                "selective_realized": t[s]["realized_over_physical"],
                "selective_wins": t[s]["realized_over_physical"]
                < t[u]["realized_over_physical"] - 1e-12,
            }
        gate_contrast = {}
        for margin in MARGINS:
            for tau in TAUS:
                a, b = (t[label(g, margin, tau)] for g in GATES)
                gate_contrast[f"{round(margin * 100):03d}-{round(tau * 100):02d}"] = {
                    "mean_gate": a["realized_over_physical"],
                    "sigma_gate": b["realized_over_physical"],
                    "mean_risk_edges": [a["mean_risk_edges"], b["mean_risk_edges"]],
                    "sigma_better": b["realized_over_physical"]
                    < a["realized_over_physical"] - 1e-12,
                }
        verdicts[str(flow_ids)] = {
            "control": t[CONTROL]["realized_over_physical"],
            "best_uniform": {
                "weighting": best_uniform,
                "realized_over_physical": t[best_uniform]["realized_over_physical"],
            },
            "best_selective": {
                "weighting": best_selective,
                "realized_over_physical": t[best_selective]["realized_over_physical"],
            },
            "selective_dominates": t[best_selective]["realized_over_physical"]
            < t[best_uniform]["realized_over_physical"] - 1e-12,
            "by_threshold": per_tau,
            "gate_contrast": gate_contrast,
            "sigma_better_cells": sum(
                v["sigma_better"] for v in gate_contrast.values()
            ),
            "gate_cells": len(gate_contrast),
        }

    # Gating reads the control's profile from the plan, so the per-weighting
    # surrogate grid inherited from `uniform.measure` is unused here and is
    # dropped rather than archived; a replay recomputes it from observations.
    compact = {
        name: {
            key: {k: v for k, v in row.items() if k != "surrogate"}
            for key, row in keyed.items()
        }
        for name, keyed in rows.items()
    }
    return {
        "version": 1,
        "study": STUDY,
        "cases": compact,
        "strata": {k: len(v) for k, v in groups.items()},
        "fixed_weighting": tables,
        "verdicts": verdicts,
    }


def analyze(args):
    p = verify_plan(args.directory)
    report = build_report(args.directory, p)
    base.write(args.result or args.directory / "report.json", report)
    print(
        json.dumps(
            {
                str(n): {
                    k: v
                    for k, v in report["verdicts"][str(n)].items()
                    if k
                    in [
                        "control",
                        "best_uniform",
                        "best_selective",
                        "selective_dominates",
                        "sigma_better_cells",
                        "gate_cells",
                    ]
                }
                for n in uniform.FLOW_COUNTS
            },
            indent=2,
        )
    )


def check(args):
    p = verify_plan(args.directory)
    bound = oracle.verify_inputs(ROOT / BOUND)
    results = {"requests": 0, "solutions": 0, "observations": 0}
    digests = {}
    for name, row in sorted(p["cases"].items()):
        for key in sorted(row["requests"]):
            weighting, flow_ids = key.rsplit("-", 1)
            rp = request_path(args.directory, name, weighting, flow_ids)
            request = read(rp)
            if (
                uniform.group_profile(request["forwarding"])
                != row["weightings"][key]["profile"]
            ):
                raise ValueError(f"{name}-{key}: installed profile differs")
            results["requests"] += 1
            sp = args.directory / "solutions" / f"{name}-{key}.json.gz"
            if sp.exists():
                if (
                    read(sp)["checks"]["residuals"]
                    != row["weightings"][key]["solution"]["checks"]["residuals"]
                ):
                    raise ValueError(f"{name}-{key}: certificate mismatch")
                results["solutions"] += 1
            uniform.measure(args.directory, name, key, request)
            path = args.directory / "observations" / f"{name}-{key}.jsonl.gz"
            marker = read(path.with_suffix(".done.json"))
            if marker["sha256"] != base.sha(path):
                raise ValueError(f"{name}-{key}: observation changed after the run")
            digests[f"{name}-{key}"] = marker
            results["observations"] += 1
        if bound["cases"][name]["metadata"] != row["metadata"]:
            raise ValueError(f"{name}: metadata drifted from the frozen panel")
    replay = build_report(args.directory, p)
    stored = read(args.directory / "report.json")
    results["report_replay"] = lp.encoded(replay) == lp.encoded(stored)
    if not results["report_replay"]:
        raise ValueError("report replay differs")
    base.write(args.directory / "verification.json", results | {"digests": digests})
    print(json.dumps(results, indent=2))


def export(args):
    """Archive the small artifacts; raw requests and observations stay local.

    This grid is 74 weightings per case, so the plan and report are several
    megabytes of plain JSON and are archived gzipped. `oracle.read` decompresses
    them transparently, and `gunzip -c` prints them.
    """
    source, out = args.directory, args.output
    out.mkdir(parents=True, exist_ok=False)
    (out / "solutions").mkdir()
    for path in sorted((source / "solutions").glob("*.json.gz")):
        (out / "solutions" / path.name).write_bytes(path.read_bytes())
    sizes = {}
    for name in ["plan.json", "report.json", "verification.json"]:
        raw = (source / name).read_bytes()
        (out / f"{name}.gz").write_bytes(gzip.compress(raw, mtime=0))
        sizes[name] = [len(raw), (out / f"{name}.gz").stat().st_size]
    print(
        json.dumps(
            {
                "exported_to": str(out),
                "solutions": len(list((out / "solutions").iterdir())),
                "bytes_plain_then_gzip": sizes,
                "raw_inputs_retained_in": str(source),
            }
        )
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(required=True)
    for name, handler in [
        ("plan", plan),
        ("run", run),
        ("analyze", analyze),
        ("check", check),
        ("export", export),
    ]:
        q = sub.add_parser(name)
        q.add_argument("directory", type=Path)
        q.add_argument(
            "--binary", type=Path, default=Path("target/release/spraypoint-experiments")
        )
        if name == "analyze":
            q.add_argument("--result", type=Path)
        if name == "export":
            q.add_argument("--output", type=Path, required=True)
        q.set_defaults(handler=handler)
    args = parser.parse_args()
    args.handler(args)


if __name__ == "__main__":
    main()
