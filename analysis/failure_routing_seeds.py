"""Routing-seed crossing with archived graph/failure/traffic and SPF controls.

No traffic regeneration and no repeated SPF simulation. The existing shared
runner executes only new SprayPoint seeds. Source archive stays read-only.
"""

import argparse
import copy
import json
import math
import shutil
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

import allocation_replication as base
import failure_replication as replication
import failure_transfer as study
from joint_maximum_campaign import encoded, read, write

ROOT = base.ROOT
SOURCE = ROOT / "docs/sweeps/failure-replication-v1"
DEFAULT = Path(__file__).with_name("failure-routing-seeds-v1.json")


def validate_config(config, anchor):
    if set(config) != {"version", "routing_seeds"} or config["version"] != 1:
        raise ValueError("invalid routing-seed protocol")
    seeds = config["routing_seeds"]
    if not isinstance(seeds, list) or not 2 <= len(seeds) <= 8 or seeds[0] != anchor:
        raise ValueError("require archived anchor first, then 1..7 new seeds")
    if any(type(s) is not int or not 0 <= s < 2**64 for s in seeds) or len(
        set(seeds)
    ) != len(seeds):
        raise ValueError("invalid or duplicate routing seed")


def reseed(case, seed):
    if case["routing"] != "spraypoint":
        raise ValueError("SPF is reused, not a seeded treatment")
    return copy.deepcopy(case) | {"routing_seed": seed}


def source_check(binary=None):
    manifest = read(SOURCE / "verification.json")
    if manifest["report_replay"] != "identical":
        raise ValueError("source archive unverified")
    for name, sha in manifest["artifacts"].items():
        if base.sha(SOURCE / name) != sha:
            raise ValueError(f"source artifact changed: {name}")
    plan = read(SOURCE / "plan.json")
    if binary is not None and base.sha(binary) != plan["binary_sha256"]:
        raise ValueError("source calculator binary changed")
    for path, sha in plan["source_sha256"].items():
        if (
            path.startswith("crates/") or path in ["Cargo.toml", "Cargo.lock"]
        ) and base.sha(ROOT / path) != sha:
            raise ValueError("calculator implementation changed")
    return plan


def plan(args):
    parent = source_check(args.binary)
    anchor = read(SOURCE / "protocol.json")["routing_seed"]
    config = read(args.config)
    validate_config(config, anchor)
    out = args.directory
    out.mkdir(parents=True, exist_ok=False)
    for folder in [
        "sources",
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
        "source": str(SOURCE.relative_to(ROOT)),
        "anchor_seed": anchor,
        "routing_seeds": config["routing_seeds"],
        "fixed": "All eight source graphs, all 32 selected failures, all host placements, flows, demand scales, parameters and both 128-draw schedules unchanged; only Case.routing_seed changes for new SprayPoint rows.",
        "reuse": "Verified source archive supplies anchor SprayPoint, both SPF baselines, and cached physical/permitted LPs. Reused rows are not new measurements. No rerouting SPF and no seed-specific SPF clones in the dataset.",
        "scope": "Four finite routing seeds per fixed graph/failure/traffic/h in the default panel; descriptive seed sensitivity, not construction probabilities, seed tuning, new graph holdouts or extreme-tail calibration.",
        "metrics": "For each fixed graph/failure/traffic/h, support and per-seed before/after ratios to ECMP; within-seed-panel population SD, mean, min/max; robust wins require all requested seeds supported and winning. Equal graph weights within family/h/matrix/size/failure-kind/selection-rule strata. Incomplete cells stay explicit; no missing support imputed as zero or dropped from robust-win denominators.",
        "comparisons": "Inherited 1e-9 relative numeric tie tolerance; descriptive hash means are not significance tests. Hash/reference schedules are shared between routing seeds, not independent graph replicates.",
        "maximum_new_pairs": sum(
            r["routing"] == "spraypoint" for r in parent["pairs"].values()
        )
        * (len(config["routing_seeds"]) - 1),
    }
    selection["maximum_new_realizations"] = (
        selection["maximum_new_pairs"]
        * 2
        * sum(len(s["seeds"]) for s in selection["sampling"])
    )
    write(out / "selection.json", selection)
    pairs, local, requests = {}, {}, {}
    for seed in config["routing_seeds"][1:]:
        for original_key, spec in sorted(parent["pairs"].items()):
            if spec["routing"] != "spraypoint":
                continue
            source_case = read(SOURCE / spec["source"])
            source_path = (
                out
                / "sources"
                / f"{Path(spec['source']).name.removesuffix('.json.gz')}-rs{seed}.json.gz"
            )
            c = reseed(source_case, seed)
            if not source_path.exists():
                write(source_path, c)
            elif read(source_path) != c:
                raise ValueError("source treatment collision")
            key = f"{original_key}-rs{seed}"
            pairs[key] = spec | {
                "source": str(source_path.relative_to(out)),
                "source_local": True,
                "routing_seed": seed,
                "origin_pair": original_key,
                "baseline_key": original_key.replace(
                    f"-spraypoint-h{spec['h']}-", "-spf_ecmp-h1-"
                ),
            }
            for state, case in zip(
                ["before", "after"], study.matched(c, spec["failure"])
            ):
                p = out / "requests" / f"{key}-{state}.json.gz"
                write(
                    p, {"version": 1, "case": case, "sampling": selection["sampling"]}
                )
                requests[str(p.relative_to(out))] = base.sha(p)
    # Reuse certified LPs (including physical models identical across seeds).
    # Copies are private to this campaign; no source-cache writes or hard links.
    for folder in ["models", "solutions"]:
        for p in sorted((SOURCE / folder).iterdir()):
            shutil.copyfile(p, out / folder / p.name)
            local[f"{folder}/{p.name}"] = base.sha(p)
    for p in sorted((out / "sources").iterdir()):
        local[str(p.relative_to(out))] = base.sha(p)
    local["protocol.json"] = base.sha(out / "protocol.json")
    origins = {
        str((SOURCE / name).relative_to(ROOT)): base.sha(SOURCE / name)
        for name in [
            "verification.json",
            "plan.json",
            "protocol.json",
            "selection.json",
            "report.json.gz",
        ]
    }
    write(
        out / "plan.json",
        {
            "version": 1,
            "study": "failure-routing-seeds-v1",
            "pairs": pairs,
            "requests": requests,
            "origin_sha256": origins,
            "local_origin_sha256": local,
            "selection_sha256": base.sha(out / "selection.json"),
            "source_sha256": study.identity(),
            "binary_sha256": base.sha(args.binary),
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
    print(json.dumps({k: v for k, v in selection.items() if k.startswith("maximum")}))


def verify_inputs(out):
    parent = source_check()
    p = study.frozen(out)
    anchor = read(SOURCE / "protocol.json")["routing_seed"]
    config, selection = read(out / "protocol.json"), read(out / "selection.json")
    validate_config(config, anchor)
    if (
        selection["sampling"] != read(SOURCE / "selection.json")["sampling"]
        or selection["routing_seeds"] != config["routing_seeds"]
    ):
        raise ValueError("schedule changed")
    expected = set()
    for seed in config["routing_seeds"][1:]:
        for key, spec in parent["pairs"].items():
            if spec["routing"] != "spraypoint":
                continue
            nk = f"{key}-rs{seed}"
            expected.add(nk)
            row = p["pairs"][nk]
            source_case = read(SOURCE / spec["source"])
            if read(out / row["source"]) != reseed(source_case, seed):
                raise ValueError("changed more than routing seed")
            for field in [
                "graph",
                "family",
                "routing",
                "h",
                "matrix",
                "size",
                "failure",
                "selection_rule",
            ]:
                if row[field] != spec[field]:
                    raise ValueError("pair metadata changed")
            if (
                row["routing_seed"] != seed
                or row["origin_pair"] != key
                or row["baseline_key"]
                != key.replace(f"-spraypoint-h{spec['h']}-", "-spf_ecmp-h1-")
            ):
                raise ValueError("seed/baseline mapping changed")
    if set(p["pairs"]) != expected:
        raise ValueError("seed crossing coverage differs")
    return config


def moments(values):
    mean = math.fsum(values) / len(values)
    return {
        "count": len(values),
        "mean": mean,
        "min": min(values),
        "max": max(values),
        "population_sd": math.sqrt(
            math.fsum((x - mean) ** 2 for x in values) / len(values)
        ),
    }


def summarize(pairs, seeds):
    groups = defaultdict(dict)
    construction = {}
    for row in pairs.values():
        if row["routing"] != "spraypoint":
            continue
        key = (
            row["graph"],
            row["h"],
            row["matrix"],
            row["size"],
            row["failure"]["kind"],
            row["failure"]["id"],
        )
        seed = row["routing_seed"]
        if seed in groups[key]:
            raise ValueError("duplicate seed in fixed-input cell")
        groups[key][seed] = row
        # Traffic/size do not affect construction; edge-failure intact inputs
        # are identical. Node-failure intact inputs omit different host prefixes.
        for state in ["before", "after"]:
            f = row["failure"]
            context = (
                (state, f["kind"], f["id"])
                if state == "after" or f["kind"] == "node"
                else ("before", "intact")
            )
            ck = (row["graph"], row["h"], seed, *context)
            s = row[state]
            signature = {
                "status": s["status"],
                "forwarding_digest": s["header"]["forwarding_digest"],
                "error": s["header"]["error"],
            }
            if construction.setdefault(ck, signature) != signature:
                raise ValueError("same construction input has inconsistent outcome")
    cells = []
    for key, rows in sorted(groups.items()):
        if set(rows) != set(seeds):
            raise ValueError("missing routing seeds")
        first = rows[seeds[0]]
        cell = {
            "graph": key[0],
            "family": first["family"],
            "h": key[1],
            "matrix": key[2],
            "size": key[3],
            "failure": first["failure"],
            "selection_rule": first["selection_rule"],
            "seeds": {},
        }
        for seed in seeds:
            r = rows[seed]
            observation = {}
            for state in ["before", "after"]:
                s = r[state]
                entry = {"status": s["status"]}
                if s["status"] == "supported":
                    relative = s["relative_to_ecmp"]
                    entry |= {
                        "expected_ratio": relative["expected_peak"],
                        "hash_ratio": relative["realized_mean_peak"]["hash"],
                        "reference_ratio": relative["realized_mean_peak"][
                            "independent"
                        ],
                        "path_restriction": s["allocation_factors"]["path_restriction"],
                    }
                observation[state] = entry
            cell["seeds"][str(seed)] = observation
        for state in ["before", "after"]:
            supported = [
                o[state]
                for o in cell["seeds"].values()
                if o[state]["status"] == "supported"
            ]
            stats = (
                {
                    field: moments([r[field] for r in supported])
                    for field in [
                        "expected_ratio",
                        "hash_ratio",
                        "reference_ratio",
                        "path_restriction",
                    ]
                }
                if supported
                else {}
            )
            cell[state] = {
                "supported_seeds": len(supported),
                "requested_seeds": len(seeds),
                "moments": stats,
            }
            for mode in ["expected", "hash", "reference"]:
                wins = sum(replication.below(r[f"{mode}_ratio"], 1) for r in supported)
                cell[state][f"{mode}_wins"] = wins
                cell[state][f"{mode}_robust_win"] = wins == len(seeds)
                cell[state][f"{mode}_mixed_outcomes"] = 0 < wins < len(supported)
        cells.append(cell)
    strata = defaultdict(list)
    for c in cells:
        strata[
            c["family"],
            c["h"],
            c["matrix"],
            c["size"],
            c["failure"]["kind"],
            c["selection_rule"],
        ].append(c)
    aggregate = []
    for key, rows in sorted(strata.items()):
        if len({c["graph"] for c in rows}) != len(rows):
            raise ValueError("duplicate graph in stratum")
        entry = {
            "family": key[0],
            "h": key[1],
            "matrix": key[2],
            "size": key[3],
            "failure_kind": key[4],
            "selection_rule": key[5],
            "graphs": len(rows),
        }
        for state in ["before", "after"]:
            complete = [c for c in rows if c[state]["supported_seeds"] == len(seeds)]
            entry[state] = {
                "complete_graphs": len(complete),
                "supported_graph_seed_cells": sum(
                    c[state]["supported_seeds"] for c in rows
                ),
                "requested_graph_seed_cells": len(rows) * len(seeds),
                "hash_robust_win_graphs": sum(
                    c[state]["hash_robust_win"] for c in rows
                ),
                "hash_mixed_outcome_graphs": sum(
                    c[state]["hash_mixed_outcomes"] for c in rows
                ),
                "complete_graph_mean_of_seed_means": {
                    field: moments(
                        [c[state]["moments"][field]["mean"] for c in complete]
                    )
                    for field in [
                        "expected_ratio",
                        "hash_ratio",
                        "reference_ratio",
                        "path_restriction",
                    ]
                }
                if complete
                else {},
                "complete_graph_mean_seed_sd": {
                    field: math.fsum(
                        c[state]["moments"][field]["population_sd"] for c in complete
                    )
                    / len(complete)
                    for field in [
                        "expected_ratio",
                        "hash_ratio",
                        "reference_ratio",
                        "path_restriction",
                    ]
                }
                if complete
                else {},
            }
        aggregate.append(entry)
    return {
        "version": 1,
        "routing_seeds": seeds,
        "unique_constructions": dict(
            sorted(Counter(s["status"] for s in construction.values()).items())
        ),
        "construction_outcomes": [
            {"key": list(k), **v} for k, v in sorted(construction.items())
        ],
        "cells": cells,
        "strata": aggregate,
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
    config = verify_inputs(args.directory)
    inherited = read(SOURCE / "report.json.gz")
    fresh = study.report(args, args.command == "run", inherited["pairs"])
    pairs = {
        k: r
        | {
            "routing_seed": config["routing_seeds"][0],
            "reused": True,
            "artifact_root": str(SOURCE.relative_to(ROOT)),
        }
        for k, r in inherited["pairs"].items()
    } | fresh["pairs"]
    report = {
        "version": 1,
        "pairs": pairs,
        "new_realizations": fresh["realizations"],
        "reused_realizations": inherited["realizations"],
        "models": fresh["models"],
        "new_state_counts": fresh["state_counts"],
    }
    summary = summarize(pairs, config["routing_seeds"])
    if args.command == "run":
        write(args.directory / "report.json.gz", report)
        write(args.directory / "summary.json.gz", summary)
    else:
        for name, value in [("report", report), ("summary", summary)]:
            if encoded(value) != encoded(read(args.directory / f"{name}.json.gz")):
                raise ValueError(f"{name} replay differs")
        # Includes reused certificates; inherited FIBs/loads remain in source archive.
        for path in sorted((args.directory / "solutions").glob("*.json.gz")):
            model = read(args.directory / "models" / path.name)
            solution = read(path)
            if (
                study.lp.digest(model) != solution["model_sha256"]
                or study.lp.certificate_checks(model, solution["certificate"])
                != solution["checks"]
            ):
                raise ValueError("cached certificate differs")
        artifacts = {
            str(p.relative_to(args.directory)): base.sha(p)
            for p in sorted(args.directory.rglob("*"))
            if p.is_file() and p.name not in ["README.md", "verification.json"]
        }
        verified = {
            "version": 1,
            "report_replay": "identical",
            "artifacts": artifacts,
            "source_manifest_sha256": base.sha(SOURCE / "verification.json"),
            "new_realizations": fresh["realizations"],
            "models": fresh["models"],
            "unique_constructions": summary["unique_constructions"],
        }
        path = args.directory / "verification.json"
        if path.exists():
            if read(path) != verified:
                raise ValueError("archive manifest changed")
        else:
            write(path, verified)
        print(
            json.dumps(
                {k: v for k, v in verified.items() if k != "artifacts"}, sort_keys=True
            )
        )


if __name__ == "__main__":
    main()
