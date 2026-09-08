"""Predeclared new-graph validation and fixed-FIB flow-count response curves."""

import argparse
import json
import math
import subprocess
from collections import defaultdict
from pathlib import Path

import allocation_replication as base
import allocation_scale as scale
import edge_ensemble as ensemble
import networkx as nx


def specs():
    return [
        {"family": "regular", "n": n, "degree": 6, "seed": seed}
        for n in [16, 32, 64]
        for seed in [104729, 130363]
    ]


def identity():
    return ensemble.identity() | {
        "analysis/ensemble_holdout.py": base.sha(Path(__file__))
    }


def physical(graph):
    g = nx.Graph()
    g.add_nodes_from(n["id"] for n in graph["nodes"])
    g.add_edges_from((e["a"], e["b"]) for e in graph["edges"])
    return g


def plan(args):
    out = args.output
    out.mkdir(parents=True, exist_ok=False)
    for name in ["requests", "profiles", "observations"]:
        (out / name).mkdir()
    # Declare all hypotheses and selection before generating or routing graphs.
    base.write(
        out / "selection.json",
        {
            "version": 1,
            "specs": specs(),
            "flow_counts": [1, 2, 4, 8, 16],
            "routing_seeds": [42, 72555],
            "traffic_seeds": [909, 910],
            "flow_seeds": base.FLOW_SEEDS,
            "hypotheses": [
                "h2 versus ECMP: expected all-pairs peak ratio > 1",
                "h2 versus ECMP: expected permutation peak ratio < 1",
                "absolute log measured/expected peak-ratio error falls from 1 to 16 IDs",
            ],
            "interpretation": "new graphs, same family; no fitted model; identities are not validation; no outcome-based replacements",
        },
    )
    old_path = base.ROOT / "docs/sweeps/allocation-scale-v1/requests.json"
    old = json.loads(old_path.read_text())
    seen = [physical(r["graph"]) for r in old.values()]
    hashes, panel = {}, []
    for s in specs():
        fixture = scale.invoke(
            args.binary,
            "generate",
            "--family",
            s["family"],
            "--n",
            s["n"],
            "--degree",
            s["degree"],
            "--seed",
            s["seed"],
        )
        graph = fixture["graph"]
        g = physical(graph)
        if (
            len(g) != s["n"]
            or not nx.is_connected(g)
            or set(dict(g.degree()).values()) != {6}
        ):
            raise ValueError("invalid held-out graph")
        if any(
            nx.is_isomorphic(g, other)
            for other in seen
            if len(other) == len(g) and other.number_of_edges() == g.number_of_edges()
        ):
            raise ValueError("held-out fixture repeats an old/new unlabeled graph")
        seen.append(g)
        # Digest is obtained from the existing graph scorer, not Python JSON.
        temporary = out / f"fixture-{s['n']}-{s['seed']}.json"
        base.write(temporary, fixture)
        scored = scale.invoke(
            args.binary, "score", temporary, "--subset-max-n", 8, "--with-id"
        )
        graph_id = scored["graph_digest"]
        request = {
            "version": 1,
            "graph": graph,
            "routing_seeds": [42, 72555],
            "traffic_seeds": [909, 910],
            "flow_seeds": base.FLOW_SEEDS,
            "flow_counts": [1, 2, 4, 8, 16],
            "include_construction": True,
        }
        path = out / "requests" / f"{graph_id}.json"
        base.write(path, request)
        hashes[path.name] = base.sha(path)
        panel.append({"graph_id": graph_id, "spec": s, "scores": scored["scores"]})
    base.write(out / "panel.json", panel)
    base.write(
        out / "plan.json",
        {
            "version": 1,
            "study": "ensemble-holdout-v1",
            "policy": "bounded-small-v1",
            "p": 2,
            "ell": 1,
            "h": [1, 2],
            "source_sha256": identity(),
            "binary_sha256": base.sha(args.binary),
            "selection_sha256": base.sha(out / "selection.json"),
            "panel_sha256": base.sha(out / "panel.json"),
            "request_sha256": hashes,
            "excluded_requests_sha256": base.sha(old_path),
            "isomorphism_check": "networkx " + nx.__version__,
            "expected_observations": 4800,
            "expected_profiles": 240,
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


def verified(out):
    p = json.loads((out / "plan.json").read_text())
    for name in ["selection", "panel"]:
        if base.sha(out / f"{name}.json") != p[f"{name}_sha256"]:
            raise ValueError(f"{name} changed")
    for name, digest in p["request_sha256"].items():
        if base.sha(out / "requests" / name) != digest:
            raise ValueError("request changed")
    return p


def run(args):
    p = verified(args.output)
    if p["source_sha256"] != identity() or p["binary_sha256"] != base.sha(args.binary):
        raise ValueError("implementation changed; use a fresh directory")
    completed = 0
    for name in sorted(p["request_sha256"]):
        request = args.output / "requests" / name
        graph = request.stem
        for folder, command in [
            ("profiles", "edge-ensemble"),
            ("observations", "allocation-replicate"),
        ]:
            path = args.output / folder / f"{graph}.jsonl"
            marker = path.with_suffix(".done.json")
            if marker.exists():
                if base.sha(path) != json.loads(marker.read_text())["sha256"]:
                    raise ValueError("checkpoint changed")
                continue
            with path.open("xb") as stream:
                subprocess.run(
                    [str(args.binary), command, str(request)], stdout=stream, check=True
                )
            rows = base.rows(path)
            if folder == "observations":
                base.validate(rows, json.loads(request.read_text()), graph)
            elif (
                len(rows) != 40
                or len({ensemble.key(r["treatment"]) for r in rows}) != 40
            ):
                raise ValueError("bad profile coverage")
            base.write(marker, {"sha256": base.sha(path), "rows": len(rows)})
            print(f"completed {graph[:12]} {folder}: {len(rows)} rows", flush=True)
        completed += 1
        if args.limit_graphs and completed >= args.limit_graphs:
            break


def sign(value):
    return 0 if math.isclose(value, 1.0, rel_tol=1e-12) else (1 if value > 1 else -1)


def prediction(values):
    actual, expected = values["actual_peak_ratio"], values["expected_peak_ratio"]
    return {
        "expected_spray_win": float(sign(expected) == -1),
        "measured_spray_win": float(sign(actual) == -1),
        "sign_agreement": float(sign(actual) == sign(expected)),
        "absolute_log_error": abs(math.log(actual / expected)),
        "cost_only_absolute_log_error": abs(
            math.log(actual / values["capacity_cost_ratio"])
        ),
        "parity_absolute_log_error": abs(math.log(actual)),
    }


def summary(rows):
    result = ensemble.summarize(rows)
    graphs = defaultdict(list)
    for graph, value in rows:
        if value is not None:
            graphs[graph].append(prediction(value))
    names = prediction(
        {"actual_peak_ratio": 1, "expected_peak_ratio": 1, "capacity_cost_ratio": 1}
    )
    return result | {
        name: base.mean(base.mean(v[name] for v in vs) for vs in graphs.values())
        for name in names
    }


def analyze(args):
    p = verified(args.output)
    groups, pairs, hashes = defaultdict(list), {}, {}
    count, profile_count = 0, 0
    for item in json.loads((args.output / "panel.json").read_text()):
        graph, n = item["graph_id"], item["spec"]["n"]
        request = json.loads((args.output / "requests" / f"{graph}.json").read_text())
        data = {}
        for folder in ["profiles", "observations"]:
            path = args.output / folder / f"{graph}.jsonl"
            digest = base.sha(path)
            if (
                digest
                != json.loads(path.with_suffix(".done.json").read_text())["sha256"]
            ):
                raise ValueError("checkpoint changed")
            hashes[str(path.relative_to(args.output))] = digest
            data[folder] = base.rows(path)
        actual = base.validate(data["observations"], request, graph)
        count += len(actual)
        profiles = {ensemble.key(r["treatment"]): r for r in data["profiles"]}
        profile_count += len(profiles)
        if len(profiles) != len(data["profiles"]) or set(profiles) != {
            k[:5] for k in actual
        }:
            raise ValueError("profile schedule mismatch")
        for row in profiles.values():
            t = row["treatment"]
            original = actual[tuple(t[k] for k in base.FIELDS)]
            if any(
                row[k] != original[k]
                for k in ["graph_digest", "matrix_digest", "forwarding_digest", "error"]
            ):
                raise ValueError("unmatched profile graph/matrix/FIB/support")
            if (row["profile"] is None) != (original["metrics"] is None):
                raise ValueError("support mismatch")
            if row["profile"] is not None:
                ensemble.validate_profile(row["profile"], n)
        for k, a in actual.items():
            route, h, rs, traffic, ts, fs, flows = k
            if a["forwarding_digest"] != profiles[k[:5]]["forwarding_digest"]:
                raise ValueError("FIB changed across flow counts/seeds")
            if route != "spraypoint":
                continue
            for baseline in ["spf_ecmp", "spf_single"]:
                bk = (baseline, 1, rs, traffic, ts, fs, flows)
                b = actual[bk]
                values = (
                    ensemble.decomposition(
                        profiles[k[:5]]["profile"],
                        profiles[bk[:5]]["profile"],
                        base.number(a["metrics"]["max_utilization"]),
                        base.number(b["metrics"]["max_utilization"]),
                    )
                    if a["metrics"]
                    else None
                )
                for cohort in ["all", f"n={n}", graph]:
                    groups[(cohort, h, baseline, traffic, flows)].append(
                        (graph, values)
                    )
                pairs[(graph, h, baseline, rs, traffic, ts, fs, flows)] = values
    if count != p["expected_observations"] or profile_count != p["expected_profiles"]:
        raise ValueError("incomplete campaign")
    transitions = defaultdict(list)
    for key, first in pairs.items():
        graph, h, baseline, rs, traffic, ts, fs, start = key
        for end in [2, 16] if start == 1 else {2: [4], 4: [8], 8: [16]}.get(start, []):
            last = pairs[(*key[:-1], end)]
            if (first is None) != (last is None):
                raise ValueError("support changed across counts")
            delta = (
                None
                if first is None
                else prediction(last)["absolute_log_error"]
                - prediction(first)["absolute_log_error"]
            )
            transitions[(h, baseline, traffic, start, end)].append((graph, delta))
    changes = []
    for key, rows in sorted(transitions.items()):
        good = defaultdict(list)
        for graph, delta in rows:
            if delta is not None:
                good[graph].append(delta)
        changes.append(
            dict(zip(["h", "baseline", "traffic", "from_ids", "to_ids"], key))
            | {
                "requested_pairs": len(rows),
                "supported_pairs": sum(map(len, good.values())),
                "mean_absolute_log_error_change": base.mean(
                    base.mean(vs) for vs in good.values()
                ),
                "fraction_improved": base.mean(
                    base.mean(float(v < -1e-12) for v in vs) for vs in good.values()
                ),
            }
        )
    report = {
        "version": 1,
        "plan_sha256": base.sha(args.output / "plan.json"),
        "analysis_sha256": base.sha(Path(__file__)),
        "observations": count,
        "profiles": profile_count,
        "artifact_sha256": hashes,
        "summaries": [
            dict(zip(["cohort", "h", "baseline", "traffic", "flow_ids"], k))
            | summary(v)
            for k, v in sorted(groups.items())
        ],
        "count_transitions": changes,
    }
    base.write(args.result, report)
    for row in report["summaries"]:
        if row["cohort"] == "all" and row["h"] == 2 and row["baseline"] == "spf_ecmp":
            print(json.dumps(row, sort_keys=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["plan", "run", "analyze"])
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--binary",
        type=Path,
        default=base.ROOT / "target/release/spraypoint-experiments",
    )
    parser.add_argument("--limit-graphs", type=int)
    parser.add_argument("--result", type=Path)
    args = parser.parse_args()
    args.binary = args.binary.resolve()
    if args.command == "analyze" and args.result is None:
        parser.error("analyze requires --result")
    {"plan": plan, "run": run, "analyze": analyze}[args.command](args)
