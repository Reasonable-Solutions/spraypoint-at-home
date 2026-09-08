"""Iterated gating: recompute the risk set after every coarsening pass.

[allocation-selective-v1](../docs/sweeps/allocation-selective-v1/README.md) gated
coarsening on the *control's* profile and never beat a uniform threshold. Its
closing note blamed the single pass: coarsening concentrates flow, the peak
moves, and a gate fixed on the starting profile then targets the wrong edges.

Here each pass recomputes the risk set from the allocation the previous pass
produced, thresholds only the currently gated states, and re-solves the min-max
LP on what survives. Support shrinks monotonically, so the sequence reaches a
fixpoint; the planner iterates to a declared maximum and records where it lands.

Pass one is by construction the single-pass study, and its overrides are asserted
equal to that archive. Selection across the grid reuses the analytic surrogate
max_e(mean + k*sd) with k = 1.5 transferred unchanged from allocation-variance-v1,
validated leave-one-case-out, so the headline is not a fitted maximum. This is a
fixed-panel diagnostic on already inspected fixtures, not a deployable weight
design, a routing-algorithm change, or a throughput measurement.
"""

import argparse
import gzip
import hashlib
import json
import math
import subprocess
from collections import Counter
from itertools import pairwise
from pathlib import Path

import allocation_bound as lp
import allocation_oracle as oracle
import allocation_replication as base
import allocation_selective as single
import allocation_variance as uniform
import allocation_weights as weights
import allocation_weights_count as count
import realization_gap as gap

ROOT = weights.ROOT
GAP, BOUND = weights.GAP, weights.BOUND
WEIGHTS = count.WEIGHTS
VARIANCE = Path("docs/sweeps/allocation-variance-v1")
SELECTIVE = Path("docs/sweeps/allocation-selective-v1")
STUDY = "allocation-iterated-v1"

GATES = ["mean", "sigma"]
TAUS = [0.10, 0.20]
MARGINS = [0.05, 0.10, 0.25]
MAX_PASSES = 6
REALIZED_PASSES = [1, 2, 4, 6]
ENVELOPE_K = single.ENVELOPE_K
CONTROL = "minmax"
SURROGATE_K = uniform.SURROGATE_K

read, write = oracle.read, oracle.write


def identity():
    return single.identity() | {
        "analysis/allocation_iterated.py": base.sha(Path(__file__))
    }


def chain_label(gate, margin, tau):
    return f"{gate}-{round(margin * 100):03d}-{round(tau * 100):02d}"


def label(gate, margin, tau, passes):
    return f"{chain_label(gate, margin, tau)}-p{passes}"


CHAINS = [chain_label(g, m, t) for g in GATES for m in MARGINS for t in TAUS]
WEIGHTINGS = [CONTROL] + [
    label(g, m, t, p)
    for g in GATES
    for m in MARGINS
    for t in TAUS
    for p in REALIZED_PASSES
]


def iterated_support(model, x, tau, risk, current):
    """One coarsening pass restricted to the support that survives so far.

    Ungated states keep their *current* support rather than the model's whole
    arc set, so the sequence is monotonically decreasing and must terminate.
    With `current` equal to every transition this is exactly the single-pass
    rule, which the planner asserts against the archived study.
    """
    if not 0.0 < tau <= 0.5:
        raise ValueError("threshold must lie in (0, 0.5]")
    flows = [max(float(v), 0.0) for v in x[: len(model["transitions"])]]
    keep = set()
    for indices in uniform.split_states(model).values():
        live = [i for i in indices if i in current]
        total = math.fsum(flows[i] for i in live)
        if total <= weights.FLOW_TOLERANCE:
            continue
        if not any(model["transitions"][i][5] in risk for i in live):
            keep |= set(live)
            continue
        chosen = {i for i in live if flows[i] / total >= tau}
        keep |= chosen or {max(live, key=lambda i: (flows[i], -i))}
    return keep


def iterate(binary, directory, case, fib, model, x0, control_edges, gate, margin, tau):
    """Run the coarsening chain to MAX_PASSES, returning one entry per pass.

    Each entry carries the surviving support, its LP certificate, the installed
    override and the analytic profile that the *next* pass gates on.
    """
    current = set(range(len(model["transitions"])))
    x, edges, sizes, passes = list(x0), control_edges, [], []
    fixpoint = None
    for step in range(1, MAX_PASSES + 1):
        risk = single.risk_set(edges, gate, margin)
        nxt = iterated_support(model, x, tau, risk, current)
        if not nxt <= current:
            raise ValueError("support grew; the iteration is not monotone")
        if nxt == current and fixpoint is None and step > 1:
            fixpoint = step - 1
        current = nxt
        sizes.append(len(current))
        sub = uniform.restricted(model, current)
        solution = lp.solve(sub)
        if max(solution["checks"]["residuals"].values()) > lp.CHECK_TOL:
            raise ValueError(f"certificate rejected at {gate}/{margin}/{tau}/{step}")
        x = uniform.lift(model, sub, solution["certificate"]["x"])
        override, stats = weights.reweight(fib, model, x)
        edges = single.profile(
            binary,
            {"version": 1, "case": case, "forwarding": override},
            directory,
            f"profile-{gate}-{margin}-{tau}-{step}",
        )
        passes.append(
            {
                "override": override,
                "stats": stats,
                "solution": solution,
                "edges": edges,
                "support": current,
            }
        )
    if fixpoint is None and len(set(sizes[-2:])) == 1:
        fixpoint = MAX_PASSES
    return passes, sizes, fixpoint


def plan(args):
    out = args.directory
    bound = oracle.verify_inputs(ROOT / BOUND)
    installed = read(ROOT / WEIGHTS / "plan.json")
    variance_report = read(ROOT / VARIANCE / "report.json")
    selective_plan = read(ROOT / SELECTIVE / "plan.json.gz")
    if ENVELOPE_K != variance_report["fitted_k"]:
        raise ValueError("envelope k is not the variance study's fitted value")
    if selective_plan["envelope_k"] != ENVELOPE_K:
        raise ValueError("envelope k disagrees with the single-pass study")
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
            "chains": {},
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
            fib, model, x0 = weights.bound_inputs(name, row)
            control, control_stats = weights.reweight(fib, model, x0)
            if (
                control
                != read(ROOT / WEIGHTS / "requests" / f"{name}.json.gz")["forwarding"]
            ):
                raise ValueError(f"{name}: control differs from allocation-weights-v1")
            control_edges = single.profile(
                args.binary,
                {"version": 1, "case": case, "forwarding": control},
                out,
                f"profile-control-{name}-{flow_ids}",
            )
            if not math.isclose(
                max(e["mean"] for e in control_edges),
                variance_report["cases"][name][f"{CONTROL}-{flow_ids}"][
                    "expected_peak"
                ],
                rel_tol=1e-12,
            ):
                raise ValueError(f"{name}-{flow_ids}: control profile disagrees")
            emit = {CONTROL: (control, control_stats, None)}
            for gate in GATES:
                for margin in MARGINS:
                    for tau in TAUS:
                        passes, sizes, fixpoint = iterate(
                            args.binary,
                            out,
                            case,
                            fib,
                            model,
                            x0,
                            control_edges,
                            gate,
                            margin,
                            tau,
                        )
                        # Pass one must be the single-pass study, exactly: the
                        # same surviving support and the same installed weights.
                        first = single.selective_support(
                            model, x0, tau, single.risk_set(control_edges, gate, margin)
                        )
                        single_override = weights.reweight(
                            fib,
                            model,
                            uniform.lift(
                                model,
                                uniform.restricted(model, first),
                                lp.solve(uniform.restricted(model, first))[
                                    "certificate"
                                ]["x"],
                            ),
                        )[0]
                        if (
                            passes[0]["support"] != first
                            or passes[0]["override"] != single_override
                        ):
                            raise ValueError(f"{name}: pass one is not single-pass")
                        entry["chains"][
                            f"{chain_label(gate, margin, tau)}-{flow_ids}"
                        ] = {"support_sizes": sizes, "fixpoint_pass": fixpoint}
                        for step in REALIZED_PASSES:
                            p = passes[step - 1]
                            emit[label(gate, margin, tau, step)] = (
                                p["override"],
                                p["stats"],
                                p["solution"],
                            )
            if sorted(emit) != sorted(WEIGHTINGS):
                raise ValueError(f"{name}: unexpected weighting set")
            for weighting, (override, stats, solution) in sorted(emit.items()):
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
                        "worst_residual": max(solution["checks"]["residuals"].values()),
                    }
                entry["weightings"][f"{weighting}-{flow_ids}"] = record
        cases[name] = entry
    if len(cases) != 32:
        raise ValueError("unexpected frozen panel size")
    for path in [
        ROOT / BOUND / "plan.json",
        ROOT / BOUND / "report.json",
        ROOT / WEIGHTS / "plan.json",
        ROOT / VARIANCE / "plan.json",
        ROOT / VARIANCE / "report.json",
        ROOT / SELECTIVE / "plan.json.gz",
        ROOT / SELECTIVE / "report.json.gz",
    ]:
        origins[str(path.relative_to(ROOT))] = base.sha(path)
    write(
        out / "plan.json",
        {
            "version": 1,
            "study": STUDY,
            "selection": (
                "The 32 SprayPoint cases of allocation-bound-v1 at four and "
                "sixteen flow IDs per pair, the same panel, FIBs, demands and "
                "sampling schedules as allocation-variance-v1 and "
                "allocation-selective-v1. Only the number of gating passes and "
                "the profile each gate reads change. The 24 non-bridge cases "
                "are the headline stratum; bridge32 is reported separately."
            ),
            "hypothesis": (
                "H1 iteration: recomputing the risk set after each pass lowers "
                "the geometric-mean realized peak relative to pass one at "
                "matched gate, margin and threshold. "
                "H2 dominance: the best iterated weighting beats the best "
                "uniform threshold of allocation-variance-v1, which the "
                "single-pass study could not. "
                "H3 convergence: supports decrease monotonically and reach a "
                "fixpoint within the declared six passes. "
                "H4 selection: choosing one weighting per case by the analytic "
                "surrogate max_e(mean + k*sd), with k = 1.5 transferred "
                "unchanged, retains the advantage under leave-one-case-out."
            ),
            "semantics": (
                "Pass one gates on the control's analytic profile and is "
                "asserted to reproduce the single-pass study's support. Every "
                "later pass gates on the profile of the allocation the previous "
                "pass produced and thresholds only that allocation's own split "
                "shares, restricted to the surviving support, so the sequence "
                "is monotone and terminates. Profiles come from the runner's "
                "header, which is independent of the sampling schedule. Weights "
                "remain largest-remainder integers with a minimum of one, so no "
                "nexthop is removed and every request is a pure reweighting of "
                "the archived FIB. Passes beyond the realized set are computed "
                "for the support trajectory but not measured."
            ),
            "resolution": installed["resolution"],
            "gates": GATES,
            "thresholds": TAUS,
            "margins": MARGINS,
            "max_passes": MAX_PASSES,
            "realized_passes": REALIZED_PASSES,
            "envelope_k": ENVELOPE_K,
            "envelope_k_source": "allocation-variance-v1 fitted k, transferred unchanged",
            "surrogate_k": SURROGATE_K,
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
            "new_lp_solves": MAX_PASSES * len(CHAINS) * len(uniform.FLOW_COUNTS) * 32,
            "archived_solutions": solves,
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
                "chains_per_case_per_count": len(CHAINS),
                "weightings_per_case_per_count": len(WEIGHTINGS),
                "requests": sum(len(c["requests"]) for c in cases.values()),
                "lp_solves": MAX_PASSES * len(CHAINS) * len(uniform.FLOW_COUNTS) * 32,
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
        or p["realized_passes"] != REALIZED_PASSES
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
                    "cases_below_control": sum(
                        a < b - 1e-12 for a, b in zip(rp, control)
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

    convergence = {}
    for flow_ids in uniform.FLOW_COUNTS:
        monotone = fixed = total = 0
        trajectories = Counter()
        for name in sorted(p["cases"]):
            for chain in CHAINS:
                c = p["cases"][name]["chains"][f"{chain}-{flow_ids}"]
                sizes = c["support_sizes"]
                total += 1
                monotone += all(b <= a for a, b in pairwise(sizes))
                fixed += c["fixpoint_pass"] is not None
                trajectories[c["fixpoint_pass"]] += 1
        convergence[str(flow_ids)] = {
            "chains": total,
            "monotone": monotone,
            "reached_fixpoint": fixed,
            # A chain still shrinking at MAX_PASSES has no fixpoint pass; keys
            # are strings so "none" and the pass numbers can share one mapping.
            "fixpoint_pass_counts": {
                ("none" if k is None else str(k)): v
                for k, v in sorted(
                    trajectories.items(), key=lambda kv: (kv[0] is None, kv[0] or 0)
                )
            },
        }

    names = groups["non_bridge"]
    iteration = {}
    for flow_ids in uniform.FLOW_COUNTS:
        t = tables["non_bridge"][str(flow_ids)]
        per_chain = {}
        improved = 0
        for chain in CHAINS:
            series = {
                str(step): t[f"{chain}-p{step}"]["realized_over_physical"]
                for step in REALIZED_PASSES
            }
            best = min(REALIZED_PASSES, key=lambda s: series[str(s)])
            per_chain[chain] = {
                "by_pass": series,
                "best_pass": best,
                "improves_on_pass_one": series[str(best)] < series["1"] - 1e-12,
            }
            improved += per_chain[chain]["improves_on_pass_one"]
        iterated_keys = [w for w in WEIGHTINGS if w != CONTROL]
        best_iterated = min(iterated_keys, key=lambda w: t[w]["realized_over_physical"])
        best_pass_one = min(
            (w for w in iterated_keys if w.endswith("-p1")),
            key=lambda w: t[w]["realized_over_physical"],
        )
        iteration[str(flow_ids)] = {
            "control": t[CONTROL]["realized_over_physical"],
            "by_chain": per_chain,
            "chains_improving_on_pass_one": improved,
            "chains": len(CHAINS),
            "best_pass_one": {
                "weighting": best_pass_one,
                "realized_over_physical": t[best_pass_one]["realized_over_physical"],
            },
            "best_iterated": {
                "weighting": best_iterated,
                "realized_over_physical": t[best_iterated]["realized_over_physical"],
                "ideal_allocation_factor": t[best_iterated]["ideal_allocation_factor"],
                "realization_factor": t[best_iterated]["realization_factor"],
                "cases_below_control": t[best_iterated]["cases_below_control"],
            },
        }

    # Surrogate selection, exactly the allocation-variance-v1 rule and grid of k.
    def select(subset, flow_ids, k):
        order = {w: i for i, w in enumerate(WEIGHTINGS)}
        return {
            n: min(
                WEIGHTINGS,
                key=lambda w: (
                    rows[n][f"{w}-{flow_ids}"]["surrogate"][str(k)],
                    order[w],
                ),
            )
            for n in subset
        }

    def selected_ratio(subset, flow_ids, k):
        chosen = select(subset, flow_ids, k)
        return geometric([ratio(n, f"{chosen[n]}-{flow_ids}") for n in subset])

    def fitted_k(subset, flow_ids):
        return min(SURROGATE_K, key=lambda k: (selected_ratio(subset, flow_ids, k), k))

    surrogate = {}
    for stratum, subset in groups.items():
        surrogate[stratum] = {}
        for flow_ids in uniform.FLOW_COUNTS:
            control = geometric([ratio(n, f"{CONTROL}-{flow_ids}") for n in subset])
            oracle_rp = geometric(
                [min(ratio(n, f"{w}-{flow_ids}") for w in WEIGHTINGS) for n in subset]
            )
            surrogate[stratum][str(flow_ids)] = {
                "control": control,
                "oracle": oracle_rp,
                "by_k": {
                    str(k): {
                        "realized_over_physical": selected_ratio(subset, flow_ids, k),
                        "cases_below_control": sum(
                            ratio(n, f"{w}-{flow_ids}")
                            < ratio(n, f"{CONTROL}-{flow_ids}") - 1e-12
                            for n, w in select(subset, flow_ids, k).items()
                        ),
                    }
                    for k in SURROGATE_K
                },
                "transferred_k": {
                    "k": ENVELOPE_K,
                    "realized_over_physical": selected_ratio(
                        subset, flow_ids, ENVELOPE_K
                    ),
                },
            }

    loo = []
    for held in names:
        others = [n for n in names if n != held]
        k = fitted_k(others, 4)
        chosen = select([held], 4, k)[held]
        loo.append(
            {
                "case": held,
                "k": k,
                "weighting": chosen,
                "realized_over_physical": ratio(held, f"{chosen}-4"),
                "control": ratio(held, f"{CONTROL}-4"),
            }
        )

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
        "convergence": convergence,
        "iteration": iteration,
        "surrogate": surrogate,
        "fitted_k": fitted_k(names, 4),
        "leave_one_out": {
            "cases": loo,
            "realized_over_physical": geometric(
                [r["realized_over_physical"] for r in loo]
            ),
            "control": geometric([r["control"] for r in loo]),
            "cases_below_control": sum(
                r["realized_over_physical"] < r["control"] - 1e-12 for r in loo
            ),
            "distinct_k": dict(sorted(Counter(r["k"] for r in loo).items())),
        },
    }


def analyze(args):
    p = verify_plan(args.directory)
    report = build_report(args.directory, p)
    base.write(args.result or args.directory / "report.json", report)
    print(
        json.dumps(
            {
                "fitted_k": report["fitted_k"],
                "leave_one_out": report["leave_one_out"]["realized_over_physical"],
                "convergence": report["convergence"],
                "iteration": {
                    n: {
                        k: v
                        for k, v in report["iteration"][n].items()
                        if k != "by_chain"
                    }
                    for n in map(str, uniform.FLOW_COUNTS)
                },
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
        if bound["cases"][name]["metadata"] != row["metadata"]:
            raise ValueError(f"{name}: metadata drifted from the frozen panel")
        for key in sorted(row["requests"]):
            weighting, flow_ids = key.rsplit("-", 1)
            request = read(request_path(args.directory, name, weighting, flow_ids))
            if (
                uniform.group_profile(request["forwarding"])
                != row["weightings"][key]["profile"]
            ):
                raise ValueError(f"{name}-{key}: installed profile differs")
            results["requests"] += 1
            sp = args.directory / "solutions" / f"{name}-{key}.json.gz"
            if sp.exists():
                stored = row["weightings"][key]["solution"]
                archived = read(sp)
                if not math.isclose(
                    max(archived["checks"]["residuals"].values()),
                    stored["worst_residual"],
                    rel_tol=1e-12,
                    abs_tol=1e-18,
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
        for chain, record in row["chains"].items():
            sizes = record["support_sizes"]
            if len(sizes) != MAX_PASSES or any(b > a for a, b in pairwise(sizes)):
                raise ValueError(f"{name}-{chain}: support trajectory not monotone")
    replay = build_report(args.directory, p)
    stored = read(args.directory / "report.json")
    results["report_replay"] = lp.encoded(replay) == lp.encoded(stored)
    if not results["report_replay"]:
        raise ValueError("report replay differs")
    base.write(args.directory / "verification.json", results | {"digests": digests})
    print(json.dumps(results, indent=2))


def export(args):
    """Archive the small artifacts gzipped; raw inputs stay in the run directory."""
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
