"""Variance-aware allocation: trading expected-load optimality for split coarseness.

Every allocation objective installed so far (min-max, hop-minimal within slack,
plateau energy) sees only expected edge loads, and all of them leave the excess
of realized over expected peak essentially unchanged. For a loop-free permitted
DAG each flow of a pair traverses an edge independently with probability q, so
the edge's load variance carries a factor q(1-q), which is maximized at q=1/2:
a flat fractional optimum sits at the variance-maximizing point of the
allocation polytope. This study coarsens the archived min-max split ratios by a
per-state share threshold, with and without re-solving the min-max LP on the
surviving support, and measures where on that frontier the realized peak is
lowest. It also tests whether the analytic surrogate max_e(mean_e + k*sd_e)
selects the right coarseness without observing any realization.

Weights are installed exactly as in allocation-weights-v1: largest-remainder
integers per reweighted group, nexthop sets and actions unchanged. This is a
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
import allocation_weights as weights
import allocation_weights_count as count
import realization_gap as gap

ROOT = weights.ROOT
GAP, BOUND = weights.GAP, weights.BOUND
WEIGHTS = count.WEIGHTS
COUNT = Path("docs/sweeps/allocation-weights-count-v1")
STUDY = "allocation-variance-v1"

TAUS = [0.10, 0.15, 0.20, 0.25, 0.30, 0.40, 0.50]
FAMILIES = ["keep", "resolve"]
FLOW_COUNTS = [4, 16]
CONTROL = "minmax"
SURROGATE_K = [round(0.25 * i, 2) for i in range(1, 13)]

read, write = oracle.read, oracle.write


def identity():
    return count.identity() | {
        "analysis/allocation_variance.py": base.sha(Path(__file__))
    }


def label(family, tau):
    return f"{family}-{round(tau * 100):02d}"


WEIGHTINGS = [CONTROL] + [label(f, t) for t in TAUS for f in FAMILIES]


def split_states(model):
    """Transition indices grouped by (destination, router, context)."""
    grouped = {}
    for i, t in enumerate(model["transitions"]):
        grouped.setdefault((t[0], t[1], t[2]), []).append(i)
    return grouped


def support(model, x, tau):
    """Transitions surviving a per-state share threshold.

    Within each state carrying flow, shares strictly below tau are dropped. The
    largest share is always retained, so every state that routed keeps an
    outflow and the coarsened routing stays a feasible flow on the restricted
    arc set. States the LP leaves empty contribute nothing and are untouched.
    """
    if not 0.0 < tau <= 0.5:
        raise ValueError("threshold must lie in (0, 0.5]")
    flows = [max(float(v), 0.0) for v in x[: len(model["transitions"])]]
    keep = set()
    for indices in split_states(model).values():
        total = math.fsum(flows[i] for i in indices)
        if total <= weights.FLOW_TOLERANCE:
            continue
        chosen = {i for i in indices if flows[i] / total >= tau}
        keep |= chosen or {max(indices, key=lambda i: (flows[i], -i))}
    return keep


def coarsened(model, x, keep):
    """The archived certificate with dropped transitions zeroed; not conserved.

    reweight() normalizes within each state, so a non-conserved vector is the
    correct input for pure threshold-and-renormalize weights. Expected loads are
    never read from it; they come from the runner's analytic walk.
    """
    return [
        max(float(x[i]), 0.0) if i in keep else 0.0
        for i in range(len(model["transitions"]))
    ] + [float(x[-1])]


def restricted(model, keep):
    return model | {
        "transitions": [t for i, t in enumerate(model["transitions"]) if i in keep]
    }


def lift(model, sub, certificate):
    """Place a restricted certificate back into full-model transition order."""
    position = {tuple(t): i for i, t in enumerate(sub["transitions"])}
    return [
        float(certificate[position[tuple(t)]]) if tuple(t) in position else 0.0
        for t in model["transitions"]
    ] + [float(certificate[-1])]


def group_profile(override):
    """Coarseness of the installed weights, independent of any measurement."""
    effective, split, groups = [], 0, 0
    for router in override["routers"].values():
        for hops in router["groups"].values():
            if len(hops) < 2:
                continue
            groups += 1
            total = sum(h["weight"] for h in hops)
            shares = [h["weight"] / total for h in hops]
            value = math.exp(-math.fsum(s * math.log(s) for s in shares if s > 0))
            effective.append(value)
            split += value > 1.01
    return {
        "multi_nexthop_groups": groups,
        "effectively_split_groups": split,
        "mean_effective_nexthops": (
            math.fsum(effective) / len(effective) if effective else 0.0
        ),
    }


def weightings(name, row):
    """Every installed override for one case, with LP certificates for resolves."""
    fib, model, x = weights.bound_inputs(name, row)
    archived = read(ROOT / WEIGHTS / "requests" / f"{name}.json.gz")["forwarding"]
    control, stats = weights.reweight(fib, model, x)
    if control != archived:
        raise ValueError(f"{name}: control differs from allocation-weights-v1")
    built = {CONTROL: (control, stats, None)}
    for tau in TAUS:
        keep = support(model, x, tau)
        built[label("keep", tau)] = (
            *weights.reweight(fib, model, coarsened(model, x, keep)),
            None,
        )
        sub = restricted(model, keep)
        solution = lp.solve(sub)
        # certificate_checks already raises above tolerance; re-assert explicitly.
        if max(solution["checks"]["residuals"].values()) > lp.CHECK_TOL:
            raise ValueError(f"{name}: restricted certificate rejected at tau={tau}")
        override, resolve_stats = weights.reweight(
            fib, model, lift(model, sub, solution["certificate"]["x"])
        )
        built[label("resolve", tau)] = (override, resolve_stats, solution)
    if sorted(built) != sorted(WEIGHTINGS):
        raise ValueError(f"{name}: unexpected weighting set")
    return built


def plan(args):
    out = args.directory
    bound = oracle.verify_inputs(ROOT / BOUND)
    installed = read(ROOT / WEIGHTS / "plan.json")
    out.mkdir(parents=True, exist_ok=False)
    for name in ["requests", "observations", "solutions"]:
        (out / name).mkdir()
    cases, origins, solves = {}, {}, 0
    regenerated = {}
    for origin, prefix, family in gap.GRAPHS:
        for flow_ids in FLOW_COUNTS:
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
        built = weightings(name, row)
        result = read(ROOT / BOUND / "report.json")["cases"][name]
        entry = {
            "metadata": row["metadata"],
            "case_digest": row["case_digest"],
            "calculated_forwarding_digest": row["forwarding_digest"],
            "permitted_model": row["permitted"],
            "physical_optimum": result["physical_optimum"],
            "permitted_optimum": result["permitted_optimum"],
            "original_modes": row["modes"],
            "weightings": {},
            "requests": {},
            "flow_counts": {},
        }
        for flow_ids in FLOW_COUNTS:
            graph, case = regenerated[name, flow_ids]
            if flow_ids == 4:
                # Reconstruction control: the archived four-ID case, exactly.
                if case != archived["case"]:
                    raise ValueError(f"{name}: cannot reproduce the archived case")
            elif not count.same_demand_matrix(case, archived["case"]):
                raise ValueError(f"{name}: flow count changed the demand matrix")
            if len(case["flows"]) != flow_ids * len(
                {(f["src"], f["dst"]) for f in case["flows"]}
            ):
                raise ValueError(f"{name}: unexpected flow count")
            entry["graph"] = graph
            entry["flow_counts"][str(flow_ids)] = len(case["flows"])
            for weighting, (override, stats, solution) in sorted(built.items()):
                request = {
                    "version": 1,
                    "case": case,
                    "forwarding": override,
                    "sampling": gap.SAMPLING,
                }
                rp = out / "requests" / f"{name}-{weighting}-{flow_ids}.json"
                base.write(rp, request)
                entry["requests"][f"{weighting}-{flow_ids}"] = base.sha(rp)
        for weighting, (override, stats, solution) in sorted(built.items()):
            record = {"quantization": stats, "profile": group_profile(override)}
            if solution is not None:
                sp = out / "solutions" / f"{name}-{weighting}.json.gz"
                write(sp, solution)
                solves += 1
                record["solution"] = {
                    "sha256": base.sha(sp),
                    "restricted_transitions": len(solution["certificate"]["x"]) - 1,
                    "restricted_optimum": solution["certificate"]["x"][-1],
                    "checks": solution["checks"],
                }
            entry["weightings"][weighting] = record
        cases[name] = entry
    if len(cases) != 32:
        raise ValueError("unexpected frozen panel size")
    for label_key, path in [
        ("origin_bound_plan_sha256", ROOT / BOUND / "plan.json"),
        ("origin_bound_report_sha256", ROOT / BOUND / "report.json"),
        ("origin_weights_plan_sha256", ROOT / WEIGHTS / "plan.json"),
        ("origin_count_plan_sha256", ROOT / COUNT / "plan.json"),
    ]:
        origins[str(path.relative_to(ROOT))] = base.sha(path)
    write(
        out / "plan.json",
        {
            "version": 1,
            "study": STUDY,
            "selection": (
                "The 32 SprayPoint cases of allocation-bound-v1, at four and "
                "sixteen flow IDs per pair. Same graphs, pair demands, routing "
                "seed, FIBs and sampling schedules as allocation-weights-v1 and "
                "allocation-weights-count-v1. No new graph, seed or parameter. "
                "The 24 non-bridge cases are the headline stratum, matching the "
                "earlier weighting studies; bridge32 is reported separately."
            ),
            "hypothesis": (
                "H1 mechanism: summed ideal variance falls and the expected peak "
                "rises monotonically in the threshold, in both families. "
                "H2 interior optimum: the geometric-mean realized peak over the "
                "non-bridge stratum at four IDs is minimized at a threshold "
                "strictly between the flat min-max optimum and full coarsening. "
                "H3 surrogate: selecting one weighting per case by argmin of "
                "max_e(mean_e + k*sd_e), with a single panel-wide k, recovers "
                "most of the per-case oracle gain. "
                "H4 flow count: because per-pair variance carries a factor "
                "sum_f d_f^2, the surrogate selects flatter weightings at "
                "sixteen IDs than at four, and k fitted at four IDs transfers "
                "to sixteen without refitting. No direction is assumed for the "
                "size treatments."
            ),
            "semantics": (
                "Thresholds act on per-state split shares of the archived "
                "min-max certificate. 'keep' renormalizes the survivors; "
                "'resolve' re-solves the min-max LP on the surviving arc set. "
                "Quantization keeps a minimum weight of one, so no nexthop is "
                "ever removed and the FIB structure, nexthop sets, actions and "
                "ingress are unchanged; full coarsening is near-deterministic, "
                "not deterministic. Expected profiles and variances are the "
                "runner's analytic independent-choice model; realized peaks are "
                "simulator hash or ideal-choice draws. The surrogate is a "
                "ranking heuristic, not a bound or a confidence statement."
            ),
            "resolution": installed["resolution"],
            "thresholds": TAUS,
            "families": FAMILIES,
            "weightings": WEIGHTINGS,
            "flow_counts": FLOW_COUNTS,
            "surrogate_k": SURROGATE_K,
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
                "weightings_per_case": len(WEIGHTINGS),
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
    if p["weightings"] != WEIGHTINGS or p["flow_counts"] != FLOW_COUNTS:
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
            if flow_ids == "4" and header["case_digest"] != row["case_digest"]:
                raise ValueError(f"{name}-{key}: four-ID case digest changed")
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


def surrogate(header, k):
    return max(e["mean"] + k * math.sqrt(e["variance"]) for e in header["edges"])


def measure(directory, name, key, request):
    path = directory / "observations" / f"{name}-{key}.jsonl.gz"
    rows = [
        json.loads(line) for line in gzip.decompress(path.read_bytes()).splitlines()
    ]
    header, samples = gap.validate(rows, request)
    if header["error"] is not None:
        raise ValueError(f"{name}-{key}: unsupported case in an intact panel")
    shape = gap.shape(header["edges"])
    means = [e["mean"] for e in header["edges"]]
    peak = max(means)
    record = {
        "expected_peak": peak,
        "summed_variance": math.fsum(e["variance"] for e in header["edges"]),
        "edges_within_5pct": sum(m >= 0.95 * peak for m in means),
        "edges_within_10pct": sum(m >= 0.90 * peak for m in means),
        "surrogate": {str(k): surrogate(header, k) for k in SURROGATE_K},
        "modes": {},
    }
    for mode in ["hash", "independent"]:
        summary, _ = gap.summarize(
            header, [s for s in samples if s["mode"] == mode], shape
        )
        record["modes"][mode] = {
            "mean_peak": summary["mean_peak"],
            "median_peak": summary["median_peak"],
            "p95_peak": summary["p95_peak"],
            "replicates": summary["replicates"],
            "realization_factor": summary["mean_peak"] / peak,
        }
    return record


def geometric(values):
    return math.exp(math.fsum(math.log(v) for v in values) / len(values))


def strata(plan_cases):
    non_bridge = sorted(
        n for n, c in plan_cases.items() if c["metadata"]["family"] != "bridge32"
    )
    bridge = sorted(
        n for n, c in plan_cases.items() if c["metadata"]["family"] == "bridge32"
    )
    return {"non_bridge": non_bridge, "bridge": bridge}


def select(rows, names, flow_ids, k):
    """One weighting per case: argmin of the analytic surrogate at this count.

    Ties resolve toward the front of WEIGHTINGS, so the flat control is only
    displaced by a strictly lower surrogate.
    """
    order = {w: i for i, w in enumerate(WEIGHTINGS)}
    return {
        name: min(
            WEIGHTINGS,
            key=lambda w: (
                rows[name][f"{w}-{flow_ids}"]["surrogate"][str(k)],
                order[w],
            ),
        )
        for name in names
    }


def build_report(directory, p):
    rows, ratios = {}, {}
    for name, row in sorted(p["cases"].items()):
        rows[name], ratios[name] = {}, {}
        for key in sorted(row["requests"]):
            weighting, flow_ids = key.rsplit("-", 1)
            request = read(request_path(directory, name, weighting, flow_ids))
            record = measure(directory, name, key, request)
            rows[name][key] = record
            ratios[name][key] = {
                "ideal_allocation_factor": record["expected_peak"]
                / row["permitted_optimum"],
                "realized_over_physical": {
                    mode: m["mean_peak"] / row["physical_optimum"]
                    for mode, m in record["modes"].items()
                },
            }
    groups = strata(p["cases"])

    monotone = {}
    for family in FAMILIES:
        order = [CONTROL] + [label(family, t) for t in TAUS]
        variance_ok = expected_ok = 0
        total = 0
        for name in sorted(p["cases"]):
            for flow_ids in FLOW_COUNTS:
                series = [rows[name][f"{w}-{flow_ids}"] for w in order]
                total += 1
                variance_ok += all(
                    b["summed_variance"] <= a["summed_variance"] * (1 + 1e-9)
                    for a, b in pairwise(series)
                )
                expected_ok += all(
                    b["expected_peak"] >= a["expected_peak"] * (1 - 1e-9)
                    for a, b in pairwise(series)
                )
        monotone[family] = {
            "series": total,
            "variance_nonincreasing": variance_ok,
            "expected_peak_nondecreasing": expected_ok,
        }

    fixed = {}
    for stratum, names in groups.items():
        fixed[stratum] = {}
        for flow_ids in FLOW_COUNTS:
            control = [
                ratios[n][f"{CONTROL}-{flow_ids}"]["realized_over_physical"]["hash"]
                for n in names
            ]
            table = {}
            for weighting in WEIGHTINGS:
                key = f"{weighting}-{flow_ids}"
                control_key = f"{CONTROL}-{flow_ids}"
                rp = [ratios[n][key]["realized_over_physical"]["hash"] for n in names]
                table[weighting] = {
                    "realized_over_physical": geometric(rp),
                    "ideal_allocation_factor": geometric(
                        [ratios[n][key]["ideal_allocation_factor"] for n in names]
                    ),
                    "realization_factor": geometric(
                        [
                            rows[n][key]["modes"]["hash"]["realization_factor"]
                            for n in names
                        ]
                    ),
                    "realization_factor_independent": geometric(
                        [
                            rows[n][key]["modes"]["independent"]["realization_factor"]
                            for n in names
                        ]
                    ),
                    # Near-deterministic weights drive variance to ~1e-10, not
                    # exactly zero; the floor only guards log of a true zero.
                    "summed_variance_ratio": geometric(
                        [
                            max(rows[n][key]["summed_variance"], 1e-300)
                            / max(rows[n][control_key]["summed_variance"], 1e-300)
                            for n in names
                        ]
                    ),
                    "cases_below_control": sum(
                        a < b - 1e-12 for a, b in zip(rp, control)
                    ),
                }
            oracle_rp = [
                min(
                    ratios[n][f"{w}-{flow_ids}"]["realized_over_physical"]["hash"]
                    for w in WEIGHTINGS
                )
                for n in names
            ]
            table["per_case_oracle"] = {
                "realized_over_physical": geometric(oracle_rp),
                "cases_below_control": sum(
                    a < b - 1e-12 for a, b in zip(oracle_rp, control)
                ),
            }
            table["calculated"] = {
                "realized_over_physical": geometric(
                    [
                        p["cases"][n]["original_modes"]["hash"]["mean_peak"]
                        / p["cases"][n]["physical_optimum"]
                        for n in names
                    ]
                )
                if flow_ids == 4
                else None
            }
            fixed[stratum][str(flow_ids)] = table

    fit_names = groups["non_bridge"]
    surrogate_table = {}
    for stratum, names in groups.items():
        surrogate_table[stratum] = {}
        for flow_ids in FLOW_COUNTS:
            control = [
                ratios[n][f"{CONTROL}-{flow_ids}"]["realized_over_physical"]["hash"]
                for n in names
            ]
            oracle_rp = geometric(
                [
                    min(
                        ratios[n][f"{w}-{flow_ids}"]["realized_over_physical"]["hash"]
                        for w in WEIGHTINGS
                    )
                    for n in names
                ]
            )
            per_k = {}
            for k in SURROGATE_K:
                chosen = select(rows, names, flow_ids, k)
                rp = [
                    ratios[n][f"{chosen[n]}-{flow_ids}"]["realized_over_physical"][
                        "hash"
                    ]
                    for n in names
                ]
                per_k[str(k)] = {
                    "realized_over_physical": geometric(rp),
                    "cases_below_control": sum(
                        a < b - 1e-12 for a, b in zip(rp, control)
                    ),
                    "fraction_of_oracle_gain": (
                        (geometric(control) - geometric(rp))
                        / (geometric(control) - oracle_rp)
                        if geometric(control) > oracle_rp
                        else None
                    ),
                }
            surrogate_table[stratum][str(flow_ids)] = {
                "control": geometric(control),
                "oracle": oracle_rp,
                "by_k": per_k,
            }

    def fitted_k(flow_ids, names):
        return min(
            SURROGATE_K,
            key=lambda k: (
                geometric(
                    [
                        ratios[n][f"{select(rows, names, flow_ids, k)[n]}-{flow_ids}"][
                            "realized_over_physical"
                        ]["hash"]
                        for n in names
                    ]
                ),
                k,
            ),
        )

    k_star = fitted_k(4, fit_names)
    loo = []
    for held in fit_names:
        others = [n for n in fit_names if n != held]
        k = fitted_k(4, others)
        chosen = select(rows, [held], 4, k)[held]
        loo.append(
            {
                "case": held,
                "k": k,
                "weighting": chosen,
                "realized_over_physical": ratios[held][f"{chosen}-4"][
                    "realized_over_physical"
                ]["hash"],
                "control": ratios[held][f"{CONTROL}-4"]["realized_over_physical"][
                    "hash"
                ],
            }
        )

    coarseness = {}
    for flow_ids in FLOW_COUNTS:
        chosen = select(rows, fit_names, flow_ids, k_star)
        coarseness[str(flow_ids)] = {
            "k": k_star,
            "selected": chosen,
            "counts": dict(sorted(Counter(chosen.values()).items())),
            "control_selected": sum(w == CONTROL for w in chosen.values()),
            "mean_threshold": math.fsum(
                0.0 if w == CONTROL else int(w.rsplit("-", 1)[1]) / 100
                for w in chosen.values()
            )
            / len(chosen),
            "mean_effective_nexthops": math.fsum(
                p["cases"][n]["weightings"][w]["profile"]["mean_effective_nexthops"]
                for n, w in chosen.items()
            )
            / len(chosen),
        }

    # The surrogate grid and the per-case ratios are intermediates: the
    # aggregates below carry their results, the ratios are recoverable from
    # `cases` and the plan's optima, and a replay recomputes both from the
    # observations rather than from this report.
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
        "monotonicity": monotone,
        "fixed_weighting": fixed,
        "surrogate": surrogate_table,
        "fitted_k": k_star,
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
        "selected_coarseness": coarseness,
    }


def analyze(args):
    p = verify_plan(args.directory)
    report = build_report(args.directory, p)
    target = args.result or args.directory / "report.json"
    base.write(target, report)
    nb = report["fixed_weighting"]["non_bridge"]["4"]
    print(
        json.dumps(
            {
                "fitted_k": report["fitted_k"],
                "control_R_over_P": nb[CONTROL]["realized_over_physical"],
                "oracle_R_over_P": nb["per_case_oracle"]["realized_over_physical"],
                "surrogate_R_over_P": report["surrogate"]["non_bridge"]["4"]["by_k"][
                    str(report["fitted_k"])
                ]["realized_over_physical"],
                "leave_one_out_R_over_P": report["leave_one_out"][
                    "realized_over_physical"
                ],
                "monotonicity": report["monotonicity"],
            },
            indent=2,
        )
    )


def check(args):
    p = verify_plan(args.directory)
    bound = oracle.verify_inputs(ROOT / BOUND)
    results = {"requests": 0, "solutions": 0, "observations": 0}
    # Raw requests and observations are large and stay in the run directory;
    # their digests travel with the study so a rerun is checkable byte-for-byte.
    digests = {}
    for name, row in sorted(p["cases"].items()):
        built = weightings(name, bound["cases"][name])
        for weighting, (override, stats, solution) in sorted(built.items()):
            record = row["weightings"][weighting]
            if record["quantization"] != stats or record["profile"] != group_profile(
                override
            ):
                raise ValueError(f"{name}-{weighting}: override not reproduced")
            if solution is not None:
                archived = read(
                    args.directory / "solutions" / f"{name}-{weighting}.json.gz"
                )
                if archived["checks"] != solution["checks"]:
                    raise ValueError(f"{name}-{weighting}: certificate mismatch")
                results["solutions"] += 1
            for flow_ids in FLOW_COUNTS:
                rp = request_path(args.directory, name, weighting, flow_ids)
                if read(rp)["forwarding"] != override:
                    raise ValueError(f"{name}-{weighting}-{flow_ids}: request override")
                results["requests"] += 1
        for key in sorted(row["requests"]):
            weighting, flow_ids = key.rsplit("-", 1)
            measure(
                args.directory,
                name,
                key,
                read(request_path(args.directory, name, weighting, flow_ids)),
            )
            path = args.directory / "observations" / f"{name}-{key}.jsonl.gz"
            marker = read(path.with_suffix(".done.json"))
            if marker["sha256"] != base.sha(path):
                raise ValueError(f"{name}-{key}: observation changed after the run")
            digests[f"{name}-{key}"] = marker
            results["observations"] += 1
    replay = build_report(args.directory, p)
    stored = read(args.directory / "report.json")
    results["report_replay"] = lp.encoded(replay) == lp.encoded(stored)
    if not results["report_replay"]:
        raise ValueError("report replay differs")
    base.write(args.directory / "verification.json", results | {"digests": digests})
    print(json.dumps(results, indent=2))


def export(args):
    """Archive the small artifacts of a completed run.

    Requests and observations are ~750 MiB uncompressed for this grid and stay
    in the run directory; verification.json carries their digests, and `check`
    rebuilds every request from the frozen origins, so a rerun is still
    verifiable byte-for-byte without shipping the raw bytes.
    """
    source, out = args.directory, args.output
    out.mkdir(parents=True, exist_ok=False)
    (out / "solutions").mkdir()
    for path in sorted((source / "solutions").glob("*.json.gz")):
        (out / "solutions" / path.name).write_bytes(path.read_bytes())
    for name in ["plan.json", "report.json", "verification.json"]:
        (out / name).write_bytes((source / name).read_bytes())
    print(
        json.dumps(
            {
                "exported_to": str(out),
                "solutions": len(list((out / "solutions").iterdir())),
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
        p = sub.add_parser(name)
        p.add_argument("directory", type=Path)
        p.add_argument(
            "--binary", type=Path, default=Path("target/release/spraypoint-experiments")
        )
        if name == "analyze":
            p.add_argument("--result", type=Path)
        if name == "export":
            p.add_argument("--output", type=Path, required=True)
        p.set_defaults(handler=handler)
    args = parser.parse_args()
    args.handler(args)


if __name__ == "__main__":
    main()
