"""Check selected sweep rows against normal CLI replay, including every recovery step.

Run after building the release sweep example and spraypoint-sim binary. This uses
the pinned binaries and a temporary directory, and emits a verification record.
"""

import collections
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from summarize import quantile, read


def run_case(case, directory, suffix):
    scenario = directory / f"{suffix}.json"
    result = directory / f"{suffix}-result.json"
    scenario.write_text(json.dumps(case))
    command = subprocess.run(
        [
            "target/release/spraypoint-sim",
            "replay",
            str(scenario),
            "--output",
            str(result),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert command.returncode in (0, 1), command.stderr
    return json.loads(result.read_text())


def metric_check(expected, result, scenario):
    metrics = result["metrics"]
    for field, other in [
        ("offered", "offered_demand"),
        ("delivered", "delivered_demand"),
        ("looped", "looped_demand"),
    ]:
        assert expected[field] == metrics[other]
    assert expected["demand_hops"] == sum(
        l["demand"] for l in result["link_utilization"]
    )
    ratio = metrics["max_link_utilization"]
    assert expected["max_utilization"] == ratio["numerator"] / ratio["denominator"]
    for metric, field in [
        ("mean_sampled_paths", "sampled_paths"),
        ("mean_sampled_first_hops", "sampled_first_hops"),
    ]:
        assert expected[metric] == sum(d[field] for d in metrics["diversity"]) / len(
            metrics["diversity"]
        )
    # Independent Python BFS checks the stretch statistic against physical hops.
    interfaces = {i["id"]: i["router"] for i in scenario["topology"]["interfaces"]}
    adj = collections.defaultdict(set)
    for link in scenario["topology"]["links"]:
        a, b = interfaces[link["a"]], interfaces[link["b"]]
        adj[a].add(b)
        adj[b].add(a)
    distances = {}
    for src in adj:
        dist = {src: 0}
        queue = collections.deque([src])
        while queue:
            node = queue.popleft()
            for neighbor in adj[node]:
                if neighbor not in dist:
                    dist[neighbor] = dist[node] + 1
                    queue.append(neighbor)
        distances[src] = dist
    hosts = {h["id"]: h["router"] for h in scenario["hosts"]}
    flows = {f["flow_id"]: f for f in scenario["flows"]}
    stretch = []
    for r in result["flow_results"]:
        assert r["outcome"]["kind"] == "delivered"
        flow = flows[r["flow_id"]]
        shortest = distances[hosts[flow["src"]]][hosts[flow["dst"]]]
        stretch.append(r["hop_count"] / shortest)
    for percentile in [50, 95, 99]:
        assert expected[f"stretch_p{percentile}"] == quantile(stretch, percentile / 100)


def main():
    source = Path(sys.argv[1])
    recovery = read(source, "recovery")
    traffic = read(source, "traffic")
    screen = read(source, "screen")
    selected = []
    for strategy in ["spraypoint", "spf"]:
        rs = [
            (i + 1, r)
            for i, r in enumerate(recovery)
            if r["accepted"] and r["strategy"] == strategy
        ]
        for metric in ["worst_looped_demand", "lost_demand_steps"]:
            index, row = max(rs, key=lambda ir: ir[1][metric])
            if ("recovery", index, row) not in selected:
                selected.append(("recovery", index, row))
    for elephant in [False, True]:
        selected.append(
            next(
                ("traffic", i + 1, r)
                for i, r in enumerate(traffic)
                if r["config"] == {"degree": 8, "p": 4, "h": 2, "levels": 1}
                and r["pattern"] == "permutation"
                and r["flows_per_pair"] == 16
                and r["elephant"] == elephant
            )
        )
    selected.append(
        next(("screen", i + 1, r) for i, r in enumerate(screen) if not r["accepted"])
    )
    selected.append(
        next(
            ("recovery", i + 1, r) for i, r in enumerate(recovery) if not r["accepted"]
        )
    )
    evidence = []
    for stage, index, row in selected:
        with tempfile.TemporaryDirectory(
            prefix="spraypoint-sweep-verify-"
        ) as temporary:
            directory = Path(temporary)
            recipe = directory / "row.jsonl"
            recipe.write_text(json.dumps(row) + "\n")
            scenario_path = directory / "scenario.json"
            subprocess.run(
                [
                    "target/release/examples/sweep",
                    "replay",
                    str(recipe),
                    "1",
                    str(scenario_path),
                ],
                check=True,
            )
            scenario = json.loads(scenario_path.read_text())
            result = run_case(scenario, directory, "actual")
            if stage == "traffic":
                metric_check(row["spraypoint"], result, scenario)
                scenario["strategy"] = {"kind": "spf_ecmp"}
                baseline = run_case(scenario, directory, "baseline")
                metric_check(row["spf"], baseline, scenario)
            elif not row["accepted"]:
                error = row["error"] if stage == "screen" else row["failure_error"]
                assert any(f["error"] == error for f in result["failures"])
            else:
                assert not result["failures"]
                start = next(
                    i
                    for i, e in enumerate(scenario["events"])
                    if e["action"]["kind"] == "observe_topology"
                )
                snapshots = result["timeline"][start:]
                demands = {f["flow_id"]: f["demand"] for f in scenario["flows"]}
                reachable = [
                    sum(
                        demands[f["flow_id"]]
                        for f in s["flow_results"]
                        if f["physically_reachable"]
                    )
                    for s in snapshots
                ]
                assert set(reachable) == {row["reachable_demand"]}
                lost = [
                    row["reachable_demand"] - s["metrics"]["delivered_demand"]
                    for s in snapshots
                ]
                assert lost == row["lost_by_step"]
                assert [s["metrics"]["looped_demand"] for s in snapshots] == row[
                    "looped_by_step"
                ]
                assert sum(len(s["operations"]) for s in snapshots) == row["operations"]
                assert sum(lost) == row["lost_demand_steps"]
                assert max(lost) == row["worst_lost_demand"]
                assert (
                    max((i + 1 for i, n in enumerate(lost) if n), default=0)
                    == row["stable_delivery_step"]
                )
                assert lost[-1] == 0
            evidence.append(
                {"stage": stage, "row": index, "config": row["config"], "passed": True}
            )
            print(f"verified {stage} row {index}", file=sys.stderr)
    print(
        json.dumps(
            {"normal_cli_replays": evidence, "traffic_baselines_also_verified": 2},
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
