"""Install LP-optimal permitted-path split ratios as FIB weights, then realize them.

Reuses the frozen realization-gap-v1 cases and sampling schedules and the
allocation-bound-v1 models, certificates and FIBs. Each optimal state flow
becomes a per-entry nexthop weight; the Rust runner rejects anything but a
pure reweighting of the calculated FIB. This isolates the ideal-allocation
factor from finite-flow realization. It is not a deployable weight design,
a routing algorithm change, or a throughput measurement.
"""

import argparse
import gzip
import hashlib
import json
import math
import subprocess
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path

import allocation_bound as lp
import allocation_oracle as oracle
import allocation_replication as base
import realization_gap as gap

ROOT = Path(__file__).resolve().parents[1]
GAP = Path("docs/sweeps/realization-gap-v1")
BOUND = Path("docs/sweeps/allocation-bound-v1")
RESOLUTION = 65536
FLOW_TOLERANCE = 1e-12
STUDY = "allocation-weights-v1"

read = oracle.read
write = oracle.write


def identity():
    return base.source_identity() | {
        f"analysis/{name}.py": base.sha(ROOT / "analysis" / f"{name}.py")
        for name in [
            "allocation_bound",
            "allocation_oracle",
            "allocation_weights",
            "realization_gap",
        ]
    }


def quantize(fractions, resolution=RESOLUTION):
    """Largest-remainder integer weights, each at least one, summing to resolution."""
    if not fractions or len(fractions) > resolution or any(f < 0 for f in fractions):
        raise ValueError("invalid fractions for quantization")
    ideal = [f * resolution for f in fractions]
    weights = [max(1, math.floor(v)) for v in ideal]
    remaining = resolution - sum(weights)
    # Minimum weights can overshoot; take the excess back from the largest shares.
    for i in sorted(range(len(ideal)), key=lambda i: (-ideal[i], i)):
        if remaining >= 0:
            break
        take = min(-remaining, weights[i] - 1)
        weights[i] -= take
        remaining += take
    if remaining < 0:
        raise ValueError("resolution too small for this group")
    order = sorted(
        range(len(ideal)), key=lambda i: (-(ideal[i] - math.floor(ideal[i])), i)
    )
    for k in range(remaining):
        weights[order[k % len(order)]] += 1
    return weights


def split_ratios(model, x):
    """LP outflow per (destination, router, context) state; None where nothing flows."""
    if len(x) != len(model["transitions"]) + 1:
        raise ValueError("certificate length does not match model transitions")
    flows = defaultdict(dict)
    for value, (d, a, ac, b, _, edge) in zip(x, model["transitions"]):
        flows[(d, a, ac)][(b, edge)] = max(float(value), 0.0)
    return {
        state: (out if sum(out.values()) > FLOW_TOLERANCE else None)
        for state, out in flows.items()
    }


def reweight(fib, model, x, resolution=RESOLUTION):
    """Per-entry groups carrying LP split ratios; original weights where the LP routes nothing.

    Group identities shared between entries are split so each entry owns its
    weights. Nexthop sets, actions and ingress contexts are never changed.
    """
    if model["scope"] != "permitted":
        raise ValueError("reweighting requires the permitted-path model")
    edge_index = {tuple(e[:3]): i for i, e in enumerate(model["edges"])}
    ratios = split_ratios(model, x)
    state = {"routers": {}}
    stats = Counter()
    worst = 0.0
    for router_key, source in fib["routers"].items():
        router = int(router_key)
        groups, tables, claimed = {}, {}, set()
        next_id = max((int(g) for g in source["groups"]), default=-1) + 1
        for context in ["spray", "pointing"]:
            table = {}
            for dst_key, entry in source[context].items():
                entry = deepcopy(entry)
                if entry["action"]["kind"] == "group":
                    gid = entry["action"]["id"]
                    hops = source["groups"][str(gid)]
                    out = ratios.get((int(dst_key), router, context))
                    stats["group_entries"] += 1
                    if len(hops) == 1:
                        weights = [hops[0]["weight"]]
                        stats["single_nexthop"] += 1
                    elif out is None:
                        weights = [h["weight"] for h in hops]
                        stats["kept_original_no_lp_flow"] += 1
                    else:
                        total = sum(out.values())
                        fractions = [
                            out.get(
                                (
                                    h["neighbor"],
                                    edge_index[(h["link"], router, h["neighbor"])],
                                ),
                                0.0,
                            )
                            / total
                            for h in hops
                        ]
                        weights = quantize(fractions, resolution)
                        worst = max(
                            worst,
                            max(
                                abs(w / resolution - f)
                                for w, f in zip(weights, fractions)
                            ),
                        )
                        stats["reweighted"] += 1
                        stats["reweighted_nexthops"] += len(hops)
                        stats["minimum_weight_nexthops"] += sum(
                            f * resolution < 1 for f in fractions
                        )
                    if gid in claimed:
                        new_id = next_id
                        next_id += 1
                        stats["split_shared_groups"] += 1
                    else:
                        new_id = gid
                        claimed.add(gid)
                    groups[new_id] = [h | {"weight": w} for h, w in zip(hops, weights)]
                    entry["action"]["id"] = new_id
                table[dst_key] = entry
            tables[context] = table
        state["routers"][router_key] = {
            "ingress": source["ingress"],
            "groups": {str(k): v for k, v in sorted(groups.items())},
            "spray": tables["spray"],
            "pointing": tables["pointing"],
        }
    return state, {
        "resolution": resolution,
        "max_quantization_error": worst,
        **dict(sorted(stats.items())),
    }


def bound_inputs(name, row):
    """Archived FIB, permitted model and certificate for one frozen case."""
    fib = read(ROOT / BOUND / "fibs" / f"{row['forwarding_digest']}.json.gz")
    if oracle.fib_digest(fib) != row["forwarding_digest"]:
        raise ValueError(f"{name}: archived FIB digest mismatch")
    model = read(ROOT / BOUND / "models" / f"{row['permitted']}.json.gz")
    solution = read(ROOT / BOUND / "solutions" / f"{row['permitted']}.json.gz")
    if (
        lp.digest(model) != row["permitted"]
        or solution["model_sha256"] != row["permitted"]
    ):
        raise ValueError(f"{name}: archived model identity mismatch")
    checks = lp.certificate_checks(model, solution["certificate"])
    if checks != solution["checks"]:
        raise ValueError(f"{name}: certificate check mismatch")
    return fib, model, solution["certificate"]["x"]


def plan(args):
    out = args.directory
    bound = oracle.verify_inputs(ROOT / BOUND)
    bound_report = read(ROOT / BOUND / "report.json")
    out.mkdir(parents=True, exist_ok=False)
    for name in ["requests", "observations"]:
        (out / name).mkdir()
    cases, origins = {}, {}
    for name, row in sorted(bound["cases"].items()):
        request_path = ROOT / GAP / "requests" / f"{name}.json.gz"
        observation_path = ROOT / GAP / "observations" / f"{name}.jsonl.gz"
        for path in [request_path, observation_path]:
            origins[str(path.relative_to(ROOT))] = base.sha(path)
        request = read(request_path)
        if request.get("forwarding") is not None:
            raise ValueError("origin request already carries an override")
        fib, model, x = bound_inputs(name, row)
        installed, stats = reweight(fib, model, x)
        request["forwarding"] = installed
        rp = out / "requests" / f"{name}.json"
        base.write(rp, request)
        result = bound_report["cases"][name]
        cases[name] = {
            "metadata": row["metadata"],
            "case_digest": row["case_digest"],
            "calculated_forwarding_digest": row["forwarding_digest"],
            "permitted_model": row["permitted"],
            "physical_model": row["physical"],
            "physical_optimum": result["physical_optimum"],
            "permitted_optimum": result["permitted_optimum"],
            "original_expected_peak": row["expected_peak"],
            "original_modes": row["modes"],
            "quantization": stats,
            "request_sha256": base.sha(rp),
        }
    if len(cases) != 64:
        raise ValueError("unexpected frozen panel size")
    write(
        out / "plan.json",
        {
            "version": 1,
            "study": STUDY,
            "selection": "All 64 realization-gap-v1 cases with their archived sampling schedules; same graphs, demands, flow IDs and seeds. No new graph, seed or parameter.",
            "hypothesis": "Installing the permitted-path LP optimum as split weights drives the ideal-allocation factor to one; the remaining finite-flow realization factor is measured, not assumed.",
            "semantics": "Weights are largest-remainder integers per reweighted group with a minimum of one; states the LP leaves empty keep their calculated weights. Nexthop sets, actions and ingress are unchanged and checked by the runner. Fractional optima are analytical; realized loads are simulator hash or ideal-choice draws.",
            "resolution": RESOLUTION,
            "source_sha256": identity(),
            "binary_sha256": base.sha(args.binary),
            "origin_bound_plan_sha256": base.sha(ROOT / BOUND / "plan.json"),
            "origin_bound_report_sha256": base.sha(ROOT / BOUND / "report.json"),
            "origin_gap_plan_sha256": base.sha(ROOT / GAP / "plan.json"),
            "origin_sha256": origins,
            "cases": cases,
            "new_lp_solves": 0,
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
                "reweighted_groups": sum(
                    c["quantization"].get("reweighted", 0) for c in cases.values()
                ),
                "split_shared_groups": sum(
                    c["quantization"].get("split_shared_groups", 0)
                    for c in cases.values()
                ),
                "max_quantization_error": max(
                    c["quantization"]["max_quantization_error"] for c in cases.values()
                ),
            }
        )
    )


def request_path(directory, name):
    plain = directory / "requests" / f"{name}.json"
    return plain if plain.exists() else plain.with_suffix(".json.gz")


def verify_plan(directory, binary=None):
    p = read(directory / "plan.json")
    if binary is not None and (
        p["source_sha256"] != identity() or p["binary_sha256"] != base.sha(binary)
    ):
        raise ValueError("implementation changed after planning")
    for path, sha in p["origin_sha256"].items():
        if base.sha(ROOT / path) != sha:
            raise ValueError(f"origin input changed: {path}")
    for label, path in [
        ("origin_bound_plan_sha256", ROOT / BOUND / "plan.json"),
        ("origin_bound_report_sha256", ROOT / BOUND / "report.json"),
        ("origin_gap_plan_sha256", ROOT / GAP / "plan.json"),
    ]:
        if base.sha(path) != p[label]:
            raise ValueError(f"origin changed: {path}")
    for name, row in p["cases"].items():
        rp = request_path(directory, name)
        raw = rp.read_bytes()
        if rp.suffix == ".gz":
            raw = gzip.decompress(raw)
        if hashlib.sha256(raw).hexdigest() != row["request_sha256"]:
            raise ValueError(f"request changed: {name}")
    return p


def run(args):
    p = verify_plan(args.directory, args.binary)
    for name, row in sorted(p["cases"].items()):
        rp = request_path(args.directory, name)
        path = args.directory / "observations" / f"{name}.jsonl.gz"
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
            or header["case_digest"] != row["case_digest"]
        ):
            raise ValueError(f"{name}: override was not applied to the frozen case")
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
        print(f"completed {name}: {len(rows) - 1} realizations", flush=True)


def observations(path, request):
    raw = gzip.decompress(path.read_bytes())
    rows = [json.loads(line) for line in raw.splitlines()]
    header, samples = gap.validate(rows, request)
    if header["error"] is not None:
        raise ValueError("unsupported case in an intact panel")
    return header, samples


def peaks_and_work(header, samples, mode):
    rows = [s for s in samples if s["mode"] == mode]
    shape = gap.shape(header["edges"])
    summary, peaks = gap.summarize(header, rows, shape)
    hops = [s["hop_work_raw"] / header["offered_raw"] for s in rows]
    return summary, peaks, math.fsum(hops) / len(hops)


def mean(values):
    return math.fsum(values) / len(values)


def geometric(values):
    return math.exp(mean([math.log(v) for v in values]))


def build_report(directory, p):
    cases, paired, hashes = {}, {}, {}
    for name, row in sorted(p["cases"].items()):
        rp = request_path(directory, name)
        request = read(rp)
        path = directory / "observations" / f"{name}.jsonl.gz"
        hashes[name] = base.sha(path)
        header, samples = observations(path, request)
        if header.get("reweighted_from") != row["calculated_forwarding_digest"]:
            raise ValueError(f"{name}: reweighting provenance mismatch")
        origin_request = read(ROOT / GAP / "requests" / f"{name}.json.gz")
        origin_header, origin_samples = observations(
            ROOT / GAP / "observations" / f"{name}.jsonl.gz", origin_request
        )
        if origin_header["forwarding_digest"] != row["calculated_forwarding_digest"]:
            raise ValueError(f"{name}: origin FIB mismatch")
        physical, permitted = row["physical_optimum"], row["permitted_optimum"]
        expected = {
            "original": max(e["mean"] for e in origin_header["edges"]),
            "installed": max(e["mean"] for e in header["edges"]),
        }
        if not math.isclose(
            expected["original"], row["original_expected_peak"], rel_tol=1e-12
        ):
            raise ValueError(f"{name}: archived expected peak mismatch")
        tolerance = 1e-7 * max(physical, permitted, expected["installed"])
        if permitted > expected["installed"] + tolerance:
            raise ValueError(f"{name}: installed expectation below the permitted bound")
        modes = {}
        for mode in ["hash", "independent"]:
            installed_summary, installed_peaks, installed_hops = peaks_and_work(
                header, samples, mode
            )
            original_summary, original_peaks, original_hops = peaks_and_work(
                origin_header, origin_samples, mode
            )
            if not math.isclose(
                original_summary["mean_peak"],
                row["original_modes"][mode]["mean_peak"],
                rel_tol=1e-12,
            ):
                raise ValueError(f"{name}/{mode}: archived original mean mismatch")
            if permitted > min(installed_peaks) + tolerance:
                raise ValueError(
                    f"{name}/{mode}: realized peak escaped permitted bound"
                )
            paired[(name, mode)] = (installed_peaks, original_peaks)
            r = {
                "original": original_summary["mean_peak"],
                "installed": installed_summary["mean_peak"],
            }
            modes[mode] = {
                "installed": {
                    k: installed_summary[k]
                    for k in [
                        "replicates",
                        "mean_peak",
                        "median_peak",
                        "p95_peak",
                        "decomposition",
                    ]
                }
                | {"mean_hops": installed_hops},
                "original": {
                    k: original_summary[k]
                    for k in [
                        "replicates",
                        "mean_peak",
                        "median_peak",
                        "p95_peak",
                        "decomposition",
                    ]
                }
                | {"mean_hops": original_hops},
                "factors": {
                    "path_set": permitted / physical,
                    "ideal_allocation": {
                        "original": expected["original"] / permitted,
                        "installed": expected["installed"] / permitted,
                    },
                    "realization": {
                        "original": r["original"] / expected["original"],
                        "installed": r["installed"] / expected["installed"],
                    },
                    "total": {
                        "original": r["original"] / physical,
                        "installed": r["installed"] / physical,
                    },
                    "mean_peak_change": r["installed"] / r["original"],
                    "p95_peak_change": installed_summary["p95_peak"]
                    / original_summary["p95_peak"],
                    "hop_work_change": installed_hops / original_hops,
                },
            }
            f = modes[mode]["factors"]
            for label in ["original", "installed"]:
                product = (
                    f["path_set"]
                    * f["ideal_allocation"][label]
                    * f["realization"][label]
                )
                if not math.isclose(product, f["total"][label], rel_tol=1e-12):
                    raise ValueError("decomposition identity")
        cases[name] = {
            "metadata": row["metadata"],
            "calculated_forwarding_digest": row["calculated_forwarding_digest"],
            "installed_forwarding_digest": header["forwarding_digest"],
            "physical_optimum": physical,
            "permitted_optimum": permitted,
            "expected_peak": expected,
            "quantization": row["quantization"],
            "modes": modes,
        }
    comparisons = []
    for (name, mode), (installed, original) in sorted(paired.items()):
        m = p["cases"][name]["metadata"]
        if m["routing"] != "spraypoint":
            continue
        for baseline in ["spf_ecmp", "spf_single"]:
            other = f"{m['family']}-{baseline}-h1-{m['traffic']}-{m['sizes']}"
            b_installed, b_original = paired[(other, mode)]
            entry = {
                "family": m["family"],
                "h": m["h"],
                "traffic": m["traffic"],
                "sizes": m["sizes"],
                "mode": mode,
                "baseline": baseline,
            }
            for label, a, b in [
                ("original_vs_original", original, b_original),
                ("installed_vs_original_baseline", installed, b_original),
                ("installed_vs_installed", installed, b_installed),
            ]:
                ratios = [x / y for x, y in zip(a, b)]
                entry[label] = {
                    "mean_ratio": mean(ratios),
                    "win_fraction": sum(
                        x < 1 and not math.isclose(x, 1, rel_tol=1e-12) for x in ratios
                    )
                    / len(ratios),
                    "tie_fraction": sum(
                        math.isclose(x, 1, rel_tol=1e-12) for x in ratios
                    )
                    / len(ratios),
                }
            comparisons.append(entry)
    strata = defaultdict(list)
    for name, c in cases.items():
        m = c["metadata"]
        strata[(m["routing"], m["h"], m["traffic"], m["sizes"])].append(c)
    summaries = []
    for (routing, h, traffic, sizes), rows in sorted(strata.items()):
        entry = {
            "routing": routing,
            "h": h,
            "traffic": traffic,
            "sizes": sizes,
            "cases": len(rows),
            "families": sorted(c["metadata"]["family"] for c in rows),
        }
        for mode in ["hash", "independent"]:
            values = defaultdict(list)
            for c in rows:
                f = c["modes"][mode]["factors"]
                values["path_set"].append(f["path_set"])
                for label in ["original", "installed"]:
                    values[f"ideal_allocation_{label}"].append(
                        f["ideal_allocation"][label]
                    )
                    values[f"realization_{label}"].append(f["realization"][label])
                    values[f"total_{label}"].append(f["total"][label])
                values["mean_peak_change"].append(f["mean_peak_change"])
                values["p95_peak_change"].append(f["p95_peak_change"])
                values["hop_work_change"].append(f["hop_work_change"])
            entry[mode] = {
                k: {"arithmetic_mean": mean(v), "geometric_mean": geometric(v)}
                for k, v in values.items()
            }
        summaries.append(entry)
    return {
        "version": 1,
        "study": STUDY,
        "plan_sha256": base.sha(directory / "plan.json"),
        "observation_sha256": hashes,
        "realizations": sum(
            m["installed"]["replicates"]
            for c in cases.values()
            for m in c["modes"].values()
        ),
        "cases": cases,
        "comparisons": comparisons,
        "strata": summaries,
    }


def analyze(args):
    p = verify_plan(args.directory)
    report = build_report(args.directory, p)
    write(args.result, report)
    for s in report["strata"]:
        h = s["hash"]
        print(
            f"{s['routing']} h={s['h']} {s['traffic']} {s['sizes']}: "
            f"E/A {h['ideal_allocation_original']['arithmetic_mean']:.3f}->"
            f"{h['ideal_allocation_installed']['arithmetic_mean']:.3f} "
            f"R/E {h['realization_original']['arithmetic_mean']:.3f}->"
            f"{h['realization_installed']['arithmetic_mean']:.3f} "
            f"R/P {h['total_original']['arithmetic_mean']:.3f}->"
            f"{h['total_installed']['arithmetic_mean']:.3f} "
            f"hops x{h['hop_work_change']['arithmetic_mean']:.3f}"
        )


def check(args):
    p = verify_plan(args.directory)
    bound = oracle.verify_inputs(ROOT / BOUND)
    rebuilt = 0
    for name, row in sorted(p["cases"].items()):
        request = read(request_path(args.directory, name))
        fib, model, x = bound_inputs(name, bound["cases"][name])
        installed, stats = reweight(fib, model, x, p["resolution"])
        if installed != request["forwarding"] or stats != row["quantization"]:
            raise ValueError(f"{name}: override reconstruction mismatch")
        origin = read(ROOT / GAP / "requests" / f"{name}.json.gz")
        if {k: v for k, v in request.items() if k != "forwarding"} != origin:
            raise ValueError(f"{name}: frozen case or schedule changed")
        rebuilt += 1
    calculated = lp.encoded(build_report(args.directory, p))
    stored = (args.directory / "report.json").read_bytes()
    if calculated != stored:
        raise ValueError("report replay differs")
    artifacts = {
        str(path.relative_to(args.directory)): base.sha(path)
        for path in sorted(args.directory.rglob("*"))
        if path.is_file()
        and path.name not in ["verification.json", "README.md"]
        and path.suffix != ".md"
    }
    proof = {
        "version": 1,
        "reconstructed_overrides": rebuilt,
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
    """Archive a completed local study: compressed requests, observations, plan, report."""
    source, out = args.directory, args.output
    out.mkdir(parents=True, exist_ok=False)
    for name in ["requests", "observations"]:
        (out / name).mkdir()
    for path in sorted((source / "requests").glob("*.json")):
        with (out / "requests" / (path.name + ".gz")).open("xb") as stream:
            stream.write(gzip.compress(path.read_bytes(), mtime=0))
    for path in sorted((source / "observations").glob("*.jsonl.gz")):
        (out / "observations" / path.name).write_bytes(path.read_bytes())
    for name in ["plan.json", "report.json"]:
        (out / name).write_bytes((source / name).read_bytes())
    print(f"exported {len(list((out / 'requests').iterdir()))} cases to {out}")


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
