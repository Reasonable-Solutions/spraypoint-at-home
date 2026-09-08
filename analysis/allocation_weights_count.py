"""Original versus LP-installed weights at sixteen flow IDs per pair.

Rebuilds the frozen realization-gap-v1 cases with sixteen IDs per pair instead
of four. Pair demands, FIBs, LP certificates and installed overrides are those
of allocation-weights-v1 and allocation-bound-v1; only flow granularity changes.
This separates thin-flow realization from the flatness of the optimum. It is
not a flowlet model, a new routing decision, or a throughput measurement.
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
import realization_gap as gap

ROOT = weights.ROOT
GAP, BOUND = weights.GAP, weights.BOUND
WEIGHTS = Path("docs/sweeps/allocation-weights-v1")
FLOW_IDS = 16
STUDY = "allocation-weights-count-v1"
TREATMENTS = ["original", "installed"]

read, write = oracle.read, oracle.write


def identity():
    return weights.identity() | {
        "analysis/allocation_weights_count.py": base.sha(Path(__file__))
    }


def weighted_request(origin, prefix, flow_ids):
    """The realization-gap weighted request, with a different flow count."""
    path = ROOT / "docs/sweeps" / origin / "requests.json"
    source = read(path)
    graph, r = next((g, r) for g, r in source.items() if g.startswith(prefix))
    if "allocation" not in r:
        r = {"version": 1, "allocation": r, "size_seeds": [12345]}
    r.update(
        size_seeds=[12345], pair_seeds=[11001], edge_local=False, routing_variance=False
    )
    r["allocation"].update(
        routing_seeds=[42],
        traffic_seeds=[909],
        flow_seeds=[2000000],
        flow_counts=[flow_ids],
        include_construction=False,
    )
    return graph, r, path


def case_name(family, case, index):
    traffic = (
        "all-pairs"
        if len({(f["src"], f["dst"]) for f in case["flows"]})
        > len(case["graph"]["nodes"])
        else "permutation"
    )
    sizes = "equal" if (index // 2) % 2 == 0 else "elephant80"
    return f"{family}-{case['routing']}-h{case['params']['h']}-{traffic}-{sizes}"


def same_demand_matrix(a, b):
    """Identical graph, endpoints, routing inputs and exact pair demands."""
    keys = [
        "graph",
        "routing",
        "policy",
        "params",
        "routing_seed",
        "endpoints",
        "failures",
    ]
    return all(a[k] == b[k] for k in keys) and lp.encoded(
        lp.pair_demands(a)
    ) == lp.encoded(lp.pair_demands(b))


def plan(args):
    out = args.directory
    bound = oracle.verify_inputs(ROOT / BOUND)
    installed_plan = read(ROOT / WEIGHTS / "plan.json")
    out.mkdir(parents=True, exist_ok=False)
    for name in ["requests", "observations", "weighted"]:
        (out / name).mkdir()
    cases, origins = {}, {}
    for origin, prefix, family in gap.GRAPHS:
        for flow_ids in [4, FLOW_IDS]:
            graph, r, path = weighted_request(origin, prefix, flow_ids)
            origins[str(path.relative_to(ROOT))] = base.sha(path)
            wp = out / "weighted" / f"{family}-{flow_ids}.json"
            base.write(wp, r)
            for index in range(1, 32, 2):
                case = json.loads(
                    subprocess.check_output(
                        [str(args.binary), "weighted-case", str(wp), str(index)]
                    )
                )
                name = case_name(family, case, index)
                archived_path = ROOT / GAP / "requests" / f"{name}.json.gz"
                archived = read(archived_path)
                if flow_ids == 4:
                    # Reconstruction control: the archived four-ID case is reproduced exactly.
                    if case != archived["case"]:
                        raise ValueError(f"{name}: cannot reproduce the archived case")
                    continue
                origins[str(archived_path.relative_to(ROOT))] = base.sha(archived_path)
                if not same_demand_matrix(case, archived["case"]) or any(
                    f["demand"] <= 0 for f in case["flows"]
                ):
                    raise ValueError(f"{name}: flow count changed the demand matrix")
                if len(case["flows"]) != FLOW_IDS * len(
                    {(f["src"], f["dst"]) for f in case["flows"]}
                ):
                    raise ValueError(f"{name}: unexpected flow count")
                row = bound["cases"][name]
                fib, model, x = weights.bound_inputs(name, row)
                override, stats = weights.reweight(
                    fib, model, x, installed_plan["resolution"]
                )
                archived_override = read(
                    ROOT / WEIGHTS / "requests" / f"{name}.json.gz"
                )["forwarding"]
                if override != archived_override:
                    raise ValueError(
                        f"{name}: override differs from allocation-weights-v1"
                    )
                requests = {}
                for treatment in TREATMENTS:
                    request = {"version": 1, "case": case, "sampling": gap.SAMPLING}
                    if treatment == "installed":
                        request["forwarding"] = override
                    rp = out / "requests" / f"{name}-{treatment}.json"
                    base.write(rp, request)
                    requests[treatment] = base.sha(rp)
                cases[name] = {
                    "metadata": row["metadata"],
                    "graph": graph,
                    "calculated_forwarding_digest": row["forwarding_digest"],
                    "physical_optimum": installed_plan["cases"][name][
                        "physical_optimum"
                    ],
                    "permitted_optimum": installed_plan["cases"][name][
                        "permitted_optimum"
                    ],
                    "expected_peak_four_ids": row["expected_peak"],
                    "flow_count": len(case["flows"]),
                    "quantization": stats,
                    "request_sha256": requests,
                }
    if len(cases) != 64:
        raise ValueError("unexpected panel size")
    for label in ["plan.json", "report.json"]:
        origins[str(WEIGHTS / label)] = base.sha(ROOT / WEIGHTS / label)
    write(
        out / "plan.json",
        {
            "version": 1,
            "study": STUDY,
            "flow_ids": FLOW_IDS,
            "selection": "All 64 realization-gap-v1 cases regenerated with sixteen flow IDs per pair; same graphs, pair demands, routing seed, pair/size seeds and sampling schedules. Both original and LP-installed weights.",
            "hypothesis": "More flows per pair shrink the finite-flow realization factor under both weightings; the installed optimum's realization penalty should shrink more if it is a thin-flow effect rather than a flatness effect. No direction is assumed.",
            "semantics": "Expected profiles are independent of flow count and are checked against the four-ID archive. Flow IDs are globally assigned, so sixteen-ID realizations are not nested supersets of four-ID ones.",
            "source_sha256": identity(),
            "binary_sha256": base.sha(args.binary),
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
    print(json.dumps({"planned_cases": len(cases), "requests": 2 * len(cases)}))


def request_path(directory, name, treatment):
    return weights.request_path(directory, f"{name}-{treatment}")


def verify_plan(directory, binary=None):
    p = read(directory / "plan.json")
    if binary is not None and (
        p["source_sha256"] != identity() or p["binary_sha256"] != base.sha(binary)
    ):
        raise ValueError("implementation changed after planning")
    for path, sha in p["origin_sha256"].items():
        if base.sha(ROOT / path) != sha:
            raise ValueError(f"origin input changed: {path}")
    for name, row in p["cases"].items():
        for treatment, sha in row["request_sha256"].items():
            rp = request_path(directory, name, treatment)
            raw = rp.read_bytes()
            if rp.suffix == ".gz":
                raw = gzip.decompress(raw)
            if hashlib.sha256(raw).hexdigest() != sha:
                raise ValueError(f"request changed: {name}-{treatment}")
    return p


def run(args):
    p = verify_plan(args.directory, args.binary)
    for name, row in sorted(p["cases"].items()):
        for treatment in TREATMENTS:
            rp = request_path(args.directory, name, treatment)
            path = args.directory / "observations" / f"{name}-{treatment}.jsonl.gz"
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
            digest = row["calculated_forwarding_digest"]
            if header["error"] is not None or header["flow_count"] != row["flow_count"]:
                raise ValueError(f"{name}-{treatment}: unsupported or wrong flow count")
            if treatment == "original" and (
                header["forwarding_digest"] != digest or "reweighted_from" in header
            ):
                raise ValueError(f"{name}: original FIB differs from the archive")
            if treatment == "installed" and header.get("reweighted_from") != digest:
                raise ValueError(f"{name}: override was not applied")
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
            print(
                f"completed {name}-{treatment}: {len(rows) - 1} realizations",
                flush=True,
            )


def summary(s, hops):
    return {
        k: s[k]
        for k in ["replicates", "mean_peak", "median_peak", "p95_peak", "decomposition"]
    } | {"mean_hops": hops}


def build_report(directory, p):
    four = read(ROOT / WEIGHTS / "report.json")["cases"]
    cases, paired, hashes = {}, {}, {}
    for name, row in sorted(p["cases"].items()):
        physical, permitted = row["physical_optimum"], row["permitted_optimum"]
        headers, samples = {}, {}
        for treatment in TREATMENTS:
            rp = request_path(directory, name, treatment)
            path = directory / "observations" / f"{name}-{treatment}.jsonl.gz"
            hashes[f"{name}-{treatment}"] = base.sha(path)
            headers[treatment], samples[treatment] = weights.observations(
                path, read(rp)
            )
        expected = {t: max(e["mean"] for e in headers[t]["edges"]) for t in TREATMENTS}
        reference = four[name]["expected_peak"]
        for t in TREATMENTS:
            if not math.isclose(expected[t], reference[t], rel_tol=1e-9):
                raise ValueError(f"{name}/{t}: expected profile depends on flow count")
        tolerance = 1e-7 * max(physical, permitted, expected["installed"])
        modes = {}
        for mode in ["hash", "independent"]:
            r, peaks, hops = {}, {}, {}
            for t in TREATMENTS:
                s, peaks[t], hops[t] = weights.peaks_and_work(
                    headers[t], samples[t], mode
                )
                if permitted > min(peaks[t]) + tolerance:
                    raise ValueError(f"{name}/{t}/{mode}: realized peak escaped bound")
                r[t] = summary(s, hops[t])
                paired[(name, t, mode)] = peaks[t]
            archived = four[name]["modes"][mode]["factors"]
            factors = {
                "path_set": permitted / physical,
                "ideal_allocation": {t: expected[t] / permitted for t in TREATMENTS},
                "realization": {t: r[t]["mean_peak"] / expected[t] for t in TREATMENTS},
                "total": {t: r[t]["mean_peak"] / physical for t in TREATMENTS},
                "mean_peak_change": r["installed"]["mean_peak"]
                / r["original"]["mean_peak"],
                "p95_peak_change": r["installed"]["p95_peak"]
                / r["original"]["p95_peak"],
                "hop_work_change": hops["installed"] / hops["original"],
                "four_ids": {
                    "realization": archived["realization"],
                    "total": archived["total"],
                    "mean_peak_change": archived["mean_peak_change"],
                },
                "realization_ratio_16_over_4": {
                    t: r[t]["mean_peak"] / expected[t] / archived["realization"][t]
                    for t in TREATMENTS
                },
            }
            for t in TREATMENTS:
                product = (
                    factors["path_set"]
                    * factors["ideal_allocation"][t]
                    * factors["realization"][t]
                )
                if not math.isclose(product, factors["total"][t], rel_tol=1e-12):
                    raise ValueError("decomposition identity")
            modes[mode] = {**r, "factors": factors}
        cases[name] = {
            "metadata": row["metadata"],
            "flow_count": row["flow_count"],
            "calculated_forwarding_digest": row["calculated_forwarding_digest"],
            "installed_forwarding_digest": headers["installed"]["forwarding_digest"],
            "physical_optimum": physical,
            "permitted_optimum": permitted,
            "expected_peak": expected,
            "modes": modes,
        }
    comparisons = []
    for name, row in sorted(p["cases"].items()):
        m = row["metadata"]
        if m["routing"] != "spraypoint":
            continue
        for mode in ["hash", "independent"]:
            for baseline in ["spf_ecmp", "spf_single"]:
                other = f"{m['family']}-{baseline}-h1-{m['traffic']}-{m['sizes']}"
                entry = {
                    "family": m["family"],
                    "h": m["h"],
                    "traffic": m["traffic"],
                    "sizes": m["sizes"],
                    "mode": mode,
                    "baseline": baseline,
                }
                for label, a, b in [
                    ("original_vs_original", "original", "original"),
                    ("installed_vs_original_baseline", "installed", "original"),
                    ("installed_vs_installed", "installed", "installed"),
                ]:
                    ratios = [
                        x / y
                        for x, y in zip(
                            paired[(name, a, mode)], paired[(other, b, mode)]
                        )
                    ]
                    entry[label] = {
                        "mean_ratio": weights.mean(ratios),
                        "win_fraction": sum(
                            x < 1 and not math.isclose(x, 1, rel_tol=1e-12)
                            for x in ratios
                        )
                        / len(ratios),
                        "tie_fraction": sum(
                            math.isclose(x, 1, rel_tol=1e-12) for x in ratios
                        )
                        / len(ratios),
                    }
                comparisons.append(entry)
    strata = defaultdict(list)
    for c in cases.values():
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
        }
        for mode in ["hash", "independent"]:
            values = defaultdict(list)
            for c in rows:
                f = c["modes"][mode]["factors"]
                for t in TREATMENTS:
                    values[f"realization_{t}"].append(f["realization"][t])
                    values[f"total_{t}"].append(f["total"][t])
                    values[f"four_ids_realization_{t}"].append(
                        f["four_ids"]["realization"][t]
                    )
                    values[f"four_ids_total_{t}"].append(f["four_ids"]["total"][t])
                values["mean_peak_change"].append(f["mean_peak_change"])
                values["hop_work_change"].append(f["hop_work_change"])
            entry[mode] = {
                k: {
                    "arithmetic_mean": weights.mean(v),
                    "geometric_mean": weights.geometric(v),
                }
                for k, v in values.items()
            }
        summaries.append(entry)
    return {
        "version": 1,
        "study": STUDY,
        "flow_ids": FLOW_IDS,
        "plan_sha256": base.sha(directory / "plan.json"),
        "observation_sha256": hashes,
        "realizations": sum(
            c["modes"]["hash"][t]["replicates"]
            + c["modes"]["independent"][t]["replicates"]
            for c in cases.values()
            for t in TREATMENTS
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
            f"R/E orig 4->16 {h['four_ids_realization_original']['arithmetic_mean']:.3f}->"
            f"{h['realization_original']['arithmetic_mean']:.3f}, "
            f"inst 4->16 {h['four_ids_realization_installed']['arithmetic_mean']:.3f}->"
            f"{h['realization_installed']['arithmetic_mean']:.3f}; "
            f"R/P@16 {h['total_original']['arithmetic_mean']:.3f}->"
            f"{h['total_installed']['arithmetic_mean']:.3f}"
        )


def check(args):
    p = verify_plan(args.directory)
    bound = oracle.verify_inputs(ROOT / BOUND)
    installed_plan = read(ROOT / WEIGHTS / "plan.json")
    rebuilt = 0
    for name, row in sorted(p["cases"].items()):
        original = read(request_path(args.directory, name, "original"))
        installed = read(request_path(args.directory, name, "installed"))
        archived = read(ROOT / GAP / "requests" / f"{name}.json.gz")
        if (
            original["sampling"] != archived["sampling"]
            or installed["sampling"] != archived["sampling"]
            or installed["case"] != original["case"]
            or "forwarding" in original
            or not same_demand_matrix(original["case"], archived["case"])
            or len(original["case"]["flows"]) != row["flow_count"]
        ):
            raise ValueError(f"{name}: frozen case, schedule or demand changed")
        fib, model, x = weights.bound_inputs(name, bound["cases"][name])
        override, stats = weights.reweight(fib, model, x, installed_plan["resolution"])
        if override != installed["forwarding"] or stats != row["quantization"]:
            raise ValueError(f"{name}: override reconstruction mismatch")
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
        "export": weights.export,
    }[args.command](args)
