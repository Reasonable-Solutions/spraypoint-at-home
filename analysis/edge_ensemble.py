"""Expected capacity-cost/concentration vs saved finite-flow measurements.

No new traffic campaign: the Rust command interprets FIBs; measured outcomes are
hash-verified inputs from allocation-scale-v1. Independent-choice expectations
are not asserted to equal averages over the deterministic hash's seed space.
"""

import argparse
import json
import math
import statistics
import subprocess
from collections import defaultdict
from pathlib import Path

import allocation_replication as base


def identity():
    return base.source_identity() | {
        "analysis/edge_ensemble.py": base.sha(Path(__file__))
    }


def selected(spec):
    return spec["family"] == "bridged-regular" or (
        spec["family"] == "regular" and spec["degree"] == 6
    )


def key(t):
    return tuple(
        t[k] for k in ["routing", "h", "routing_seed", "traffic", "traffic_seed"]
    )


def run(args):
    directory = args.output
    source = args.source
    if not directory.exists():
        old_plan = json.loads((source / "plan.json").read_text())
        if base.sha(source / "panel.json") != old_plan["panel_sha256"]:
            raise ValueError("source panel changed")
        old_report = json.loads((source / "report.json").read_text())
        archived_verification = json.loads(
            (
                base.ROOT / "docs/sweeps/allocation-scale-v1/verification.json"
            ).read_text()
        )
        if (
            base.sha(source / "report.json")
            != archived_verification["sha256"]["report.json"]
        ):
            raise ValueError("source report changed")
        panel = [
            r
            for r in json.loads((source / "panel.json").read_text())
            if selected(r["spec"])
        ]
        if len(panel) != 9:
            raise ValueError("expected six degree-6 graphs and three bridged controls")
        directory.mkdir(parents=True)
        (directory / "requests").mkdir()
        (directory / "profiles").mkdir()
        requests, measured = {}, {}
        for row in panel:
            graph = row["id"]
            request_path = source / "requests" / f"{graph}.json"
            if base.sha(request_path) != old_plan["request_sha256"][request_path.name]:
                raise ValueError("source request changed")
            base.write(
                directory / "requests" / request_path.name,
                json.loads(request_path.read_text()),
            )
            requests[request_path.name] = base.sha(
                directory / "requests" / request_path.name
            )
            measured[f"{graph}.jsonl"] = old_report["observation_sha256"][
                f"{graph}.jsonl"
            ]
        base.write(
            directory / "plan.json",
            {
                "version": 1,
                "model": "independent-weighted-nexthop-v1",
                "source_sha256": identity(),
                "binary_sha256": base.sha(args.binary),
                "source_plan_sha256": base.sha(source / "plan.json"),
                "measured_sha256": measured,
                "request_sha256": requests,
                "selection": [{"graph_id": r["id"], "spec": r["spec"]} for r in panel],
                "expected_profiles": 1296,
                "new_flow_simulations": 0,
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
                    cwd=base.ROOT,
                ),
            },
        )
    plan = json.loads((directory / "plan.json").read_text())
    if plan["source_sha256"] != identity() or plan["binary_sha256"] != base.sha(
        args.binary
    ):
        raise ValueError("implementation changed; use a fresh directory")
    for name, digest in sorted(plan["request_sha256"].items()):
        request = directory / "requests" / name
        if base.sha(request) != digest:
            raise ValueError("request changed")
        path = directory / "profiles" / f"{request.stem}.jsonl"
        marker = path.with_suffix(".done.json")
        if marker.exists():
            if base.sha(path) != json.loads(marker.read_text())["sha256"]:
                raise ValueError("profile checkpoint changed")
            continue
        with path.open("xb") as stream:
            subprocess.run(
                [str(args.binary), "edge-ensemble", str(request)],
                stdout=stream,
                check=True,
            )
        data = base.rows(path)
        if len(data) != 144 or len({key(r["treatment"]) for r in data}) != 144:
            raise ValueError("profile coverage mismatch")
        base.write(marker, {"sha256": base.sha(path), "profiles": len(data)})
        print(f"completed {request.stem[:12]}: 144 expected profiles", flush=True)


def decomposition(spray, baseline, actual_spray, actual_baseline):
    """Per-case identity, before averaging. Realization includes model mismatch."""
    cost = spray["total_link_demand"] / baseline["total_link_demand"]
    concentration = spray["peak_to_mean"] / baseline["peak_to_mean"]
    expected = (
        spray["peak_expected_utilization"] / baseline["peak_expected_utilization"]
    )
    actual = actual_spray / actual_baseline
    realization = actual / expected
    if not math.isclose(cost * concentration, expected, rel_tol=1e-10):
        raise ValueError("cost/concentration identity failed")
    if not math.isclose(cost * concentration * realization, actual, rel_tol=1e-10):
        raise ValueError("three-factor identity failed")
    return {
        "capacity_cost_ratio": cost,
        "concentration_ratio": concentration,
        "expected_peak_ratio": expected,
        "actual_peak_ratio": actual,
        "realization_factor": realization,
        "spray_actual_over_expected_peak": actual_spray
        / spray["peak_expected_utilization"],
        "baseline_actual_over_expected_peak": actual_baseline
        / baseline["peak_expected_utilization"],
    }


def summarize(records):
    graphs = defaultdict(list)
    for graph, value in records:
        graphs[graph].append(value)
    good = {g: [v for v in vs if v is not None] for g, vs in graphs.items()}
    names = [
        "capacity_cost_ratio",
        "concentration_ratio",
        "expected_peak_ratio",
        "actual_peak_ratio",
        "realization_factor",
        "spray_actual_over_expected_peak",
        "baseline_actual_over_expected_peak",
    ]
    result = {
        "requested_graphs": len(graphs),
        "supported_graphs": sum(bool(v) for v in good.values()),
        "requested_cases": sum(map(len, graphs.values())),
        "supported_cases": sum(map(len, good.values())),
    }
    for name in names:
        values = [statistics.fmean(v[name] for v in vs) for vs in good.values() if vs]
        logs = [
            statistics.fmean(math.log(v[name]) for v in vs)
            for vs in good.values()
            if vs
        ]
        result[name] = base.mean(values)
        result[f"geometric_{name}"] = math.exp(statistics.fmean(logs)) if logs else None
    return result


def validate_profile(profile, n):
    if not math.isclose(profile["offered_demand"], n, rel_tol=1e-10):
        raise ValueError("wrong offered demand")
    edges = profile["edges"]
    total = sum(e["expected_demand"] for e in edges)
    if not math.isclose(total, profile["total_link_demand"], rel_tol=1e-10):
        raise ValueError("edge load accounting mismatch")
    for e in edges:
        if not math.isclose(
            e["utilization"] ** 2,
            e["pair_utilization_squares"] + 2 * e["cross_pair_products"],
            rel_tol=1e-9,
            abs_tol=1e-18,
        ):
            raise ValueError("pair overlap accounting mismatch")
    if not math.isclose(
        max(e["utilization"] for e in edges),
        profile["peak_expected_utilization"],
        rel_tol=1e-10,
    ):
        raise ValueError("wrong peak")


def analyze(args):
    directory, source = args.output, args.source
    plan = json.loads((directory / "plan.json").read_text())
    if base.sha(source / "plan.json") != plan["source_plan_sha256"]:
        raise ValueError("source plan changed")
    groups, artifacts, hotspots = defaultdict(list), {}, []
    total_profiles, supported_profiles, matched = 0, 0, 0
    for selected_graph in plan["selection"]:
        graph = selected_graph["graph_id"]
        spec = selected_graph["spec"]
        request_path = directory / "requests" / f"{graph}.json"
        if base.sha(request_path) != plan["request_sha256"][request_path.name]:
            raise ValueError("request changed")
        request = json.loads(request_path.read_text())
        actual_path = source / "observations" / f"{graph}.jsonl"
        if base.sha(actual_path) != plan["measured_sha256"][actual_path.name]:
            raise ValueError("measured input changed")
        measured = base.validate(base.rows(actual_path), request, graph)
        path = directory / "profiles" / f"{graph}.jsonl"
        if (
            base.sha(path)
            != json.loads(path.with_suffix(".done.json").read_text())["sha256"]
        ):
            raise ValueError("expected profile checkpoint changed")
        artifacts[path.name] = base.sha(path)
        profiles = base.rows(path)
        lookup = {key(r["treatment"]): r for r in profiles}
        expected_keys = {k[:5] for k in base.expected_keys(request)}
        if len(profiles) != len(lookup) or set(lookup) != expected_keys:
            raise ValueError("incomplete profile schedule")
        total_profiles += len(profiles)
        for r in profiles:
            t = r["treatment"]
            original = measured[
                (
                    t["routing"],
                    t["h"],
                    t["routing_seed"],
                    t["traffic"],
                    t["traffic_seed"],
                    t["flow_seed"],
                    t["flow_ids"],
                )
            ]
            if (
                r["graph_digest"] != graph
                or r["forwarding_digest"] != original["forwarding_digest"]
                or r["matrix_digest"] != original["matrix_digest"]
                or r["error"] != original["error"]
            ):
                raise ValueError(
                    "new expected model does not match saved graph/FIB/matrix/outcome"
                )
            if (r["profile"] is None) != (original["metrics"] is None):
                raise ValueError("changed support")
            if r["profile"]:
                supported_profiles += 1
                validate_profile(r["profile"], spec["n"])
                hot = sorted(
                    r["profile"]["edges"],
                    key=lambda e: (-e["utilization"], e["link"], e["from"], e["to"]),
                )[:3]
                hotspots.append({"graph_id": graph, "treatment": t, "peak_edges": hot})
        for k, a in measured.items():
            route, h, seed, traffic, ts, fs, count = k
            if route != "spraypoint":
                continue
            expected_s = lookup[(route, h, seed, traffic, ts)]
            if expected_s["forwarding_digest"] != a["forwarding_digest"]:
                raise ValueError("FIB changed across measured seed/count cells")
            for baseline in ["spf_ecmp", "spf_single"]:
                b = measured[(baseline, 1, seed, traffic, ts, fs, count)]
                expected_b = lookup[(baseline, 1, seed, traffic, ts)]
                if (
                    a["matrix_digest"] != b["matrix_digest"]
                    or b["forwarding_digest"] != expected_b["forwarding_digest"]
                ):
                    raise ValueError("unmatched baseline")
                values = (
                    decomposition(
                        expected_s["profile"],
                        expected_b["profile"],
                        base.number(a["metrics"]["max_utilization"]),
                        base.number(b["metrics"]["max_utilization"]),
                    )
                    if a["metrics"]
                    else None
                )
                matched += 1
                family = (
                    "regular-d6" if spec["family"] == "regular" else "bridged-regular"
                )
                for cohort in ["all", family, f"n={spec['n']}/{family}"]:
                    groups[(cohort, h, baseline, traffic, count)].append(
                        (graph, values)
                    )
    if total_profiles != plan["expected_profiles"]:
        raise ValueError("incomplete campaign")
    report = {
        "version": 1,
        "model": plan["model"],
        "plan_sha256": base.sha(directory / "plan.json"),
        "analysis_sha256": base.sha(Path(__file__)),
        "profiles_sha256": artifacts,
        "profiles": total_profiles,
        "supported_profiles": supported_profiles,
        "matched_comparisons": matched,
        "summaries": [
            {
                "cohort": cohort,
                "h": h,
                "baseline": baseline,
                "traffic": traffic,
                "flow_ids": count,
                **summarize(rs),
            }
            for (cohort, h, baseline, traffic, count), rs in sorted(groups.items())
        ],
    }
    base.write(args.result, report)
    base.write(args.result.with_suffix(".hotspots.json"), hotspots)
    for r in report["summaries"]:
        if (
            r["cohort"] in ["regular-d6", "bridged-regular"]
            and r["h"] == 2
            and r["baseline"] == "spf_ecmp"
        ):
            print(json.dumps(r, sort_keys=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["run", "analyze"])
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--source", type=Path, default=base.ROOT / "target/allocation-scale-v1"
    )
    parser.add_argument(
        "--binary",
        type=Path,
        default=base.ROOT / "target/release/spraypoint-experiments",
    )
    parser.add_argument("--result", type=Path)
    args = parser.parse_args()
    args.binary = args.binary.resolve()
    if args.command == "run":
        run(args)
    else:
        if args.result is None:
            parser.error("analyze requires --result")
        analyze(args)
