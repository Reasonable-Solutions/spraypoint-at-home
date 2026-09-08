"""Heavy endpoint-pair demand placement, not weight tuning or flow-to-path assignment.

Uses the Rust weighted-case generator and existing failure runner unchanged.
plan freezes inputs and audits the ordinary realization path against the old
binary's archive; run executes new placements; check replays archived evidence.
"""

import argparse
import copy
import json
import subprocess
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

import allocation_replication as base
import failure_replication as replication
import failure_routing_seeds as routing
import failure_transfer as study
import realization_gap
from joint_maximum_campaign import encoded, read, write

ROOT = base.ROOT
SOURCE = ROOT / "docs/sweeps/failure-routing-seeds-v1"
TRAFFIC = ROOT / "docs/sweeps/failure-replication-v1"
DEFAULT = Path(__file__).with_name("failure-demand-placement-v1.json")
COMPATIBLE_CHANGES = {
    "analysis/allocation_bound.py",
    "crates/spraypoint-experiments/src/realization.rs",
    "crates/spraypoint-experiments/tests/realization.rs",
    "flake.nix",
}


def validate_config(c):
    if (
        set(c) != {"version", "pair_seeds", "routing_seeds", "matrix", "spraypoint_h"}
        or c["version"] != 1
        or c["matrix"] != "permutation"
        or c["spraypoint_h"] != 2
        or c["routing_seeds"] != [620001, 13000001, 13000002, 13000003]
    ):
        raise ValueError("pilot requires the archived h2/permutation routing panel")
    seeds = c["pair_seeds"]
    if (
        not isinstance(seeds, list)
        or not 2 <= len(seeds) <= 4
        or seeds[0] != 640001
        or any(type(s) is not int or not 0 <= s < 2**64 for s in seeds)
        or len(set(seeds)) != len(seeds)
    ):
        raise ValueError("require anchor pair seed followed by 1..3 distinct u64 seeds")


def selected(row):
    return row["matrix"] == "permutation" and (
        row["routing"] in ["spf_ecmp", "spf_single"]
        or (row["routing"] == "spraypoint" and row["h"] == 2)
    )


def archive_root(row):
    return ROOT / row.get("artifact_root", str(SOURCE.relative_to(ROOT)))


def anchor_pairs():
    pairs = {
        k: r for k, r in read(SOURCE / "report.json.gz")["pairs"].items() if selected(r)
    }
    if len(pairs) != 384:
        raise ValueError("unexpected source panel")
    return pairs


def check_demand_only(anchor, candidate):
    """Exact invariants; no independent recreation of Rust's pair ranking."""
    a, b = copy.deepcopy(anchor), copy.deepcopy(candidate)
    af, bf = a.pop("flows"), b.pop("flows")
    if a != b or len(af) != len(bf):
        raise ValueError("placement changed non-demand inputs")
    if Counter(f["demand"] for f in af) != Counter(f["demand"] for f in bf):
        raise ValueError("placement changed demand multiset/total")
    factors = {}
    for old, new in zip(af, bf):
        od, nd = old.pop("demand"), new.pop("demand")
        if old != new or od <= 0 or nd <= 0:
            raise ValueError("flow identity/order changed or demand invalid")
        pair = (old["src"], old["dst"])
        factor = Fraction(nd, od)
        if factors.setdefault(pair, factor) != factor:
            raise ValueError("within-pair flow proportions changed")


def source_check():
    # Integrity and compatibility are distinct. Old manifests remain immutable;
    # old binary guards are NOT disabled in their original campaign drivers.
    for root in [SOURCE, TRAFFIC]:
        manifest = read(root / "verification.json")
        if manifest["report_replay"] != "identical":
            raise ValueError("unverified source archive")
        for name, sha in manifest["artifacts"].items():
            if base.sha(root / name) != sha:
                raise ValueError(f"source artifact changed: {root / name}")
    old = read(SOURCE / "plan.json")
    changed = {
        name: {"old": sha, "current": base.sha(ROOT / name)}
        for name, sha in old["source_sha256"].items()
        if base.sha(ROOT / name) != sha
    }
    if set(changed) - COMPATIBLE_CHANGES:
        raise ValueError(
            f"unreviewed implementation changes: {set(changed) - COMPATIBLE_CHANGES}"
        )
    return old, changed


def compatibility_audit(out, binary, pairs, old, changed):
    """Two archived draws per unique input, covering every pilot FIB and traffic size."""
    seen, probes = {}, {}
    for key, row in sorted(pairs.items()):
        root = archive_root(row)
        for state in ["before", "after"]:
            request = read(root / "requests" / f"{key}-{state}.json.gz")
            narrow = request | {
                "sampling": [s | {"seeds": s["seeds"][:1]} for s in request["sampling"]]
            }
            signature = encoded(narrow)
            if signature not in seen:
                records = [
                    json.loads(line)
                    for line in study.call(binary, "realization", narrow).splitlines()
                ]
                realization_gap.validate(records, narrow)
                seen[signature] = records
            records = seen[signature]
            archived = read(root / "observations" / f"{key}-{state}.json.gz")
            chosen = {(s["mode"], s["seeds"][0]) for s in narrow["sampling"]}
            expected = [archived[0]] + [
                s for s in archived[1:] if (s["mode"], s["seed"]) in chosen
            ]
            if encoded(records) != encoded(expected):
                raise ValueError(
                    f"ordinary realization compatibility failed: {key}/{state}"
                )
            probes[f"{key}/{state}"] = {
                "request_sha256": study.lp.digest(narrow),
                "canonical_records_sha256": study.lp.digest(records),
            }
    evidence = {
        "version": 1,
        "old_binary_sha256": old["binary_sha256"],
        "current_binary_sha256": base.sha(binary),
        "reviewed_source_changes": changed,
        "scope": "No forwarding override. Full headers and first archived draw of each mode match in canonical bytes for every selected before/after case. Not a universal binary-equivalence proof. Every new placement additionally must preserve its anchor FIB digest and construction outcome.",
        "unique_requests": len(seen),
        "new_audit_realizations": sum(len(r) - 1 for r in seen.values()),
        "probes": probes,
    }
    write(out / "compatibility.json.gz", evidence)
    return evidence


def generate(binary, graph, pair_seed):
    c = read(TRAFFIC / "protocol.json")
    request = {
        "version": 1,
        "allocation": {
            "version": 1,
            "graph": graph,
            "routing_seeds": [c["routing_seed"]],
            "traffic_seeds": [c["traffic_seed"]],
            "flow_seeds": [c["hash_start"]],
            "flow_counts": [4],
            "include_construction": False,
        },
        "size_seeds": [c["size_seed"]],
        "pair_seeds": [pair_seed],
    }
    cases = {}
    # Existing weighted-case schedule: retain skewed h2/SPF permutation rows.
    for index in [13, 15, 21, 23, 29, 31]:
        case = replication.invoke(
            binary, "weighted-case", "/dev/stdin", index, value=request
        )
        tag = (
            case["routing"],
            case["params"]["h"],
            "equal" if (index // 2) % 2 == 0 else "elephant80",
        )
        if tag in cases or len({(f["src"], f["dst"]) for f in case["flows"]}) != len(
            graph["nodes"]
        ):
            raise ValueError("weighted generator schedule changed")
        cases[tag] = case
    return request, cases


def driver_identity():
    return {
        f"analysis/{name}": base.sha(ROOT / "analysis" / name)
        for name in [
            "failure_demand_placement.py",
            "test_failure_demand_placement.py",
        ]
    }


def plan(args):
    config = read(args.config)
    validate_config(config)
    old, changed = source_check()
    pairs = anchor_pairs()
    out = args.directory
    out.mkdir(parents=True, exist_ok=False)
    for folder in [
        "sources",
        "generators",
        "requests",
        "observations",
        "fibs",
        "models",
        "solutions",
    ]:
        (out / folder).mkdir()
    write(out / "protocol.json", config)
    selection = {
        "version": 1,
        "sampling": read(SOURCE / "selection.json")["sampling"],
        "axis": "pair_seed only: relocate the 80% heavy pair-demand set; fixed permutation mapping, flow IDs, elephant identity, routing seeds, calculated weights and hash/reference schedules",
        "scope": "All eight archived graphs and 32 failures; h2 permutation, equal and elephant80, four routing seeds and both SPF controls. h1, all-pairs, permutation-map changes and optimized allocation deferred. No best-seed selection.",
        "node_failure": "Remove incident demands from both matched states, with no renormalization. Surviving offered demand can differ between placements; comparisons to SPF use exactly the same surviving demands.",
        "inference": "Finite conditional crossed panel, not independent graph replicas or significance tests. Construction trials are unchanged, not multiplied by placement. Seed collisions retained and counted, never replaced.",
        "maximum_new_pairs": len(pairs) * (len(config["pair_seeds"]) - 1),
        "maximum_new_realizations": len(pairs)
        * (len(config["pair_seeds"]) - 1)
        * 2
        * 256,
        "audit": "Before measurement, compare both modes' first draw and full headers for every anchor state under the current binary. Audit draws counted separately, not as replications.",
    }
    write(out / "selection.json", selection)
    print(
        json.dumps({k: v for k, v in selection.items() if k.startswith("maximum")}),
        flush=True,
    )
    audit = compatibility_audit(out, args.binary, pairs, old, changed)
    print(
        f"Compatibility: {audit['unique_requests']} unique requests matched", flush=True
    )
    generated, new, requests = {}, {}, {}
    for key, row in sorted(pairs.items()):
        anchor = read(archive_root(row) / row["source"])
        for ps in config["pair_seeds"]:
            cache = (row["graph"], ps)
            if cache not in generated:
                gen_request, generated[cache] = generate(
                    args.binary, anchor["graph"], ps
                )
                write(out / "generators" / f"{cache[0]}-ps{ps}.json.gz", gen_request)
            case = generated[cache][(row["routing"], row["h"], row["size"])] | {
                "routing_seed": row["routing_seed"]
            }
            check_demand_only(anchor, case)
            if ps == config["pair_seeds"][0]:
                if case != anchor:
                    raise ValueError("Rust generator did not reproduce original anchor")
                continue
            name = f"{row['graph']}-{row['routing']}-h{row['h']}-{row['size']}-rs{row['routing_seed']}-ps{ps}.json.gz"
            path = out / "sources" / name
            if not path.exists():
                write(path, case)
            elif read(path) != case:
                raise ValueError("source collision")
            nk = f"{key}-ps{ps}"
            baseline = row.get("origin_pair", key).replace(
                f"-{row['routing']}-h{row['h']}-", "-spf_ecmp-h1-"
            )
            new[nk] = {
                k: row[k]
                for k in [
                    "graph",
                    "family",
                    "routing",
                    "h",
                    "matrix",
                    "size",
                    "failure",
                    "selection_rule",
                    "routing_seed",
                ]
            } | {
                "pair_seed": ps,
                "anchor_pair": key,
                "source": f"sources/{name}",
                "source_local": True,
                "baseline_key": f"{baseline}-ps{ps}",
            }
            for state, c in zip(
                ["before", "after"], study.matched(case, row["failure"])
            ):
                path = out / "requests" / f"{nk}-{state}.json.gz"
                write(
                    path, {"version": 1, "case": c, "sampling": selection["sampling"]}
                )
                requests[str(path.relative_to(out))] = base.sha(path)
    write(
        out / "plan.json",
        {
            "version": 1,
            "study": "failure-demand-placement-v1",
            "pairs": new,
            "requests": requests,
            "source_sha256": study.identity(),
            "driver_sha256": driver_identity(),
            "binary_sha256": base.sha(args.binary),
            "selection_sha256": base.sha(out / "selection.json"),
            "origin_sha256": {
                str((root / name).relative_to(ROOT)): base.sha(root / name)
                for root in [SOURCE, TRAFFIC]
                for name in [
                    "verification.json",
                    "plan.json",
                    "protocol.json",
                    "selection.json",
                    "report.json.gz",
                ]
            },
            "local_origin_sha256": {
                str(p.relative_to(out)): base.sha(p)
                for p in sorted(out.rglob("*"))
                if p.is_file() and p.parts[-2] != "requests"
            },
            "revision": subprocess.check_output(
                [
                    "jj",
                    "--ignore-working-copy",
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


def verify_inputs(out):
    source_check()
    p = study.frozen(out)
    if p["driver_sha256"] != driver_identity():
        raise ValueError("placement driver changed after freeze")
    config = read(out / "protocol.json")
    validate_config(config)
    anchors = anchor_pairs()
    expected = {f"{key}-ps{ps}" for key in anchors for ps in config["pair_seeds"][1:]}
    if set(p["pairs"]) != expected:
        raise ValueError("incomplete placement crossing")
    for key, row in p["pairs"].items():
        anchor = anchors[row["anchor_pair"]]
        if key != f"{row['anchor_pair']}-ps{row['pair_seed']}":
            raise ValueError("placement identity changed")
        for field in [
            "graph",
            "family",
            "routing",
            "h",
            "matrix",
            "size",
            "failure",
            "selection_rule",
            "routing_seed",
        ]:
            if row[field] != anchor[field]:
                raise ValueError("anchor metadata changed")
        baseline = anchor.get("origin_pair", row["anchor_pair"]).replace(
            f"-{anchor['routing']}-h{anchor['h']}-", "-spf_ecmp-h1-"
        )
        if row["baseline_key"] != f"{baseline}-ps{row['pair_seed']}":
            raise ValueError("unmatched SPF baseline")
        check_demand_only(
            read(archive_root(anchor) / anchor["source"]), read(out / row["source"])
        )
    return config, anchors


def placement_coverage(out, anchors, config):
    """Detect repeated demand assignments, including collisions after node pruning."""
    plan = read(out / "plan.json")
    result = []
    for key, anchor in sorted(anchors.items()):
        if anchor["routing"] != "spf_ecmp":
            continue
        cases = {config["pair_seeds"][0]: read(archive_root(anchor) / anchor["source"])}
        cases |= {
            ps: read(out / plan["pairs"][f"{key}-ps{ps}"]["source"])
            for ps in config["pair_seeds"][1:]
        }
        row = {f: anchor[f] for f in ["graph", "size", "failure", "selection_rule"]}
        for index, state in enumerate(["before", "after"]):
            assignments, offered = {}, {}
            for ps, case in cases.items():
                c = study.matched(case, anchor["failure"])[index]
                assignments[str(ps)] = study.lp.digest(
                    {"flows": c["flows"], "demand_scale": c["demand_scale"]}
                )
                total = Fraction(**c["demand_scale"]) * sum(
                    f["demand"] for f in c["flows"]
                )
                offered[str(ps)] = {
                    "numerator": total.numerator,
                    "denominator": total.denominator,
                }
            row[state] = {
                "assignment_digests": assignments,
                "distinct_assignments": len(set(assignments.values())),
                "offered_demand": offered,
            }
        result.append(row)
    return result


def summarize(pairs, config):
    by_placement = {
        str(ps): routing.summarize(
            {k: r for k, r in pairs.items() if r["pair_seed"] == ps},
            config["routing_seeds"],
        )
        for ps in config["pair_seeds"]
    }
    groups = defaultdict(dict)
    for row in pairs.values():
        if row["routing"] != "spraypoint":
            continue
        key = (row["graph"], row["size"], row["failure"]["kind"], row["failure"]["id"])
        sample = (row["pair_seed"], row["routing_seed"])
        if sample in groups[key]:
            raise ValueError("duplicate placement/routing cell")
        groups[key][sample] = row
    expected = {
        (ps, rs) for ps in config["pair_seeds"] for rs in config["routing_seeds"]
    }
    cells = []
    for key, rows in sorted(groups.items()):
        if set(rows) != expected:
            raise ValueError("missing crossed seed cells")
        first = next(iter(rows.values()))
        c = {
            field: first[field]
            for field in ["graph", "family", "size", "failure", "selection_rule"]
        }
        for state in ["before", "after"]:
            supported = [
                r[state] for r in rows.values() if r[state]["status"] == "supported"
            ]
            c[state] = {"requested": len(expected), "supported": len(supported)}
            for mode in ["hash", "independent"]:
                values = [
                    s["relative_to_ecmp"]["realized_mean_peak"][mode] for s in supported
                ]
                wins = sum(replication.below(v, 1) for v in values)
                c[state][mode] = {
                    "moments": routing.moments(values) if values else None,
                    "wins": wins,
                    "robust_win": wins == len(expected),
                    "mixed_outcomes": 0 < wins < len(values),
                }
        cells.append(c)
    return {
        "version": 1,
        "by_pair_seed": by_placement,
        "crossed_cells": cells,
        "construction_note": "Per-placement construction counts are the same inputs; do not add them.",
        "inference": "Observed means across shared hash schedules; finite-panel robustness, not significance or independent graph replication.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["plan", "run", "check"])
    parser.add_argument("directory", type=Path)
    parser.add_argument("--config", type=Path, default=DEFAULT)
    parser.add_argument(
        "--binary", type=Path, default=ROOT / "target/release/spraypoint-experiments"
    )
    args = parser.parse_args()
    if args.command == "plan":
        plan(args)
        return
    config, anchors = verify_inputs(args.directory)
    fresh = study.report(args, args.command == "run")
    for row in fresh["pairs"].values():
        anchor = anchors[row["anchor_pair"]]
        for state in ["before", "after"]:
            a, b = row[state], anchor[state]
            if (
                a["status"] != b["status"]
                or a["header"]["forwarding_digest"] != b["header"]["forwarding_digest"]
                or a["header"]["error"] != b["header"]["error"]
            ):
                raise ValueError("demand placement changed construction/FIB")
    pairs = {
        f"{k}-ps{config['pair_seeds'][0]}": r
        | {
            "pair_seed": config["pair_seeds"][0],
            "reused": True,
            "artifact_root": str(archive_root(r).relative_to(ROOT)),
        }
        for k, r in anchors.items()
    } | fresh["pairs"]
    report = {
        "version": 1,
        "pairs": pairs,
        "new_realizations": fresh["realizations"],
        "reused_realizations": sum(
            m["count"]
            for r in anchors.values()
            for s in ["before", "after"]
            for m in r[s]["profile"]["modes"].values()
        ),
        "audit_realizations": read(args.directory / "compatibility.json.gz")[
            "new_audit_realizations"
        ],
        "models": fresh["models"],
        "new_state_counts": fresh["state_counts"],
    }
    summary = summarize(pairs, config)
    summary["placement_coverage"] = placement_coverage(args.directory, anchors, config)
    for name, value in [("report", report), ("summary", summary)]:
        path = args.directory / f"{name}.json.gz"
        if args.command == "run" and not path.exists():
            write(path, value)
        elif encoded(read(path)) != encoded(value):
            raise ValueError(f"{name} replay differs")
    if args.command == "check":
        manifest = {
            "version": 1,
            "report_replay": "identical",
            "new_realizations": fresh["realizations"],
            "models": fresh["models"],
            "artifacts": {
                str(p.relative_to(args.directory)): base.sha(p)
                for p in sorted(args.directory.rglob("*"))
                if p.is_file() and p.name not in ["README.md", "verification.json.gz"]
            },
        }
        path = args.directory / "verification.json.gz"
        if path.exists():
            if read(path) != manifest:
                raise ValueError("verification manifest changed")
        else:
            write(path, manifest)
        print(json.dumps({k: v for k, v in manifest.items() if k != "artifacts"}))


if __name__ == "__main__":
    main()
