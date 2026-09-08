"""Replay two fixed witnesses through the real Rust construction tracer.

No routing decisions live here. Fresh output directory; exact JSON integers;
deterministic SHA-256-keyed label permutations, with every mapping recorded.
"""

import argparse
import copy
import hashlib
import json
import subprocess
import tempfile
from collections import Counter
from pathlib import Path


def write(path, value):
    with path.open("x") as stream:
        json.dump(value, stream, indent=2, sort_keys=True, allow_nan=False)
        stream.write("\n")


def execute(binary, case, scratch):
    # The temporary path never enters the result or the routing hash.
    path = scratch / "case.json"
    path.write_text(json.dumps(case))
    result = subprocess.run(
        [str(binary), "trace", str(path)], check=True, capture_output=True
    )
    return json.loads(result.stdout)


def outcome(trace):
    result = trace["trace"]["result"]
    return {"supported": "Ok" in result, "error": result.get("Err")}


def relabel(case, index):
    ids = sorted(n["id"] for n in case["graph"]["nodes"])
    permutation = sorted(
        ids,
        key=lambda node: (
            hashlib.sha256(f"witness-label-v1:{index}:{node}".encode()).digest(),
            node,
        ),
    )
    mapping = dict(zip(ids, permutation, strict=True))
    result = copy.deepcopy(case)
    for node in result["graph"]["nodes"]:
        node["id"] = mapping[node["id"]]
    for edge in result["graph"]["edges"]:
        edge["a"], edge["b"] = sorted((mapping[edge["a"]], mapping[edge["b"]]))
    result["endpoints"] = sorted(mapping[n] for n in case["endpoints"])
    return result, [[old, mapping[old]] for old in ids]


def summarize(report):
    """Compact archival projection; retain successful seeds, not just rates."""
    summary = {k: v for k, v in report.items() if k != "witnesses"}
    summary["witnesses"] = {}
    for name, witness in report["witnesses"].items():
        surface = {}
        for trial in witness["surface"]:
            key = (trial["p"], trial["h"], trial["levels"])
            cell = surface.setdefault(
                key,
                {
                    "p": key[0],
                    "h": key[1],
                    "levels": key[2],
                    "requested_seeds": [],
                    "supported_seeds": [],
                },
            )
            cell["requested_seeds"].append(trial["seed"])
            if trial["supported"]:
                cell["supported_seeds"].append(trial["seed"])
        summary["witnesses"][name] = {
            "graph_id": witness["graph_id"],
            "original": witness["original"],
            "extended_summary": witness["extended_summary"],
            "extended_supported_seeds": [
                t["seed"] for t in witness["extended"] if t["supported"]
            ],
            "relabelings": [
                {
                    "index": label["index"],
                    "mapping": label["mapping"],
                    "supported_seeds": [
                        t["seed"] for t in label["trials"] if t["supported"]
                    ],
                }
                for label in witness["relabelings"]
            ],
            "surface": list(surface.values()),
        }
    return summary


def study(args):
    root = Path(__file__).resolve().parents[1]
    fixtures = root / "docs/sweeps/small-v1/witnesses"
    binary = args.binary.resolve()
    args.output.mkdir(parents=True, exist_ok=False)
    revision = subprocess.check_output(
        ["jj", "log", "--no-graph", "-r", "@", "-T", 'change_id ++ " " ++ commit_id'],
        cwd=root,
        text=True,
    )
    source_paths = sorted(
        [
            root / "Cargo.lock",
            root / "Cargo.toml",
            root / "flake.nix",
            Path(__file__).resolve(),
        ]
        + list((root / "crates").rglob("*.rs"))
        + list((root / "crates").rglob("Cargo.toml"))
    )
    report = {
        "version": 1,
        "policy": "bounded-small-v1",
        "implementation": {
            "revision": revision,
            "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
            "source_sha256": {
                str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in source_paths
            },
        },
        "source_manifest": json.loads((fixtures.parent / "manifest.json").read_text()),
        "fixture_sha256": {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(fixtures.glob("*.json"))
        },
        "config": {
            "seed_count": args.seeds,
            "relabelings": args.relabelings,
            "relabel_seed_count": args.relabel_seeds,
            "permutation_scheme": "SHA-256(witness-label-v1:index:node), digest then node order",
            "original_seeds": [0, 1, 42, 72555],
            "surface": "p,h=1..3; levels=0..7; four original seeds; both witnesses",
        },
        "witnesses": {},
    }
    with tempfile.TemporaryDirectory(prefix="spraypoint-witness-") as directory:
        scratch = Path(directory)
        for name in ["low", "high"]:
            case = json.loads((fixtures / f"{name}-case.json").read_text())
            catalog = json.loads((fixtures / f"{name}-catalog.json").read_text())
            item = {
                "graph_id": catalog["id"],
                "original": [],
                "extended": [],
                "relabelings": [],
                "surface": [],
            }
            for seed in report["config"]["original_seeds"]:
                case["routing_seed"] = seed
                trace = execute(binary, case, scratch)
                filename = f"{name}-seed-{seed}-trace.json"
                write(args.output / filename, trace)
                # Isolate destinations because ordinary calculation stops at
                # its first rejection; this does not change per-destination logic.
                destinations = []
                for destination in case["endpoints"]:
                    single = copy.deepcopy(case)
                    single["endpoints"] = [destination]
                    isolated = execute(binary, single, scratch)
                    rings = [
                        e for e in isolated["trace"]["events"] if e["kind"] == "rings"
                    ]
                    destinations.append(
                        {
                            "destination": destination,
                            **outcome(isolated),
                            "rings": rings,
                        }
                    )
                item["original"].append(
                    {
                        "seed": seed,
                        "trace_file": filename,
                        **outcome(trace),
                        "destinations": destinations,
                    }
                )
            for seed in range(args.seeds):
                case["routing_seed"] = seed
                item["extended"].append(
                    {"seed": seed, **outcome(execute(binary, case, scratch))}
                )
            for index in range(args.relabelings):
                renamed, mapping = relabel(case, index)
                trials = []
                for seed in range(args.relabel_seeds):
                    renamed["routing_seed"] = seed
                    trials.append(
                        {"seed": seed, **outcome(execute(binary, renamed, scratch))}
                    )
                item["relabelings"].append(
                    {"index": index, "mapping": mapping, "trials": trials}
                )
            for p in range(1, 4):
                for h in range(1, 4):
                    for levels in range(8):
                        for seed in report["config"]["original_seeds"]:
                            cell = copy.deepcopy(case)
                            cell["params"].update(p=p, h=h, levels=levels)
                            cell["routing_seed"] = seed
                            item["surface"].append(
                                {
                                    "p": p,
                                    "h": h,
                                    "levels": levels,
                                    "seed": seed,
                                    **outcome(execute(binary, cell, scratch)),
                                }
                            )
            item["extended_summary"] = dict(
                Counter(
                    "supported" if t["supported"] else "unsupported"
                    for t in item["extended"]
                )
            )
            report["witnesses"][name] = item
            print(name, item["extended_summary"], flush=True)
    report["trace_sha256"] = {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(args.output.glob("*-trace.json"))
    }
    write(args.output / "report.json", report)
    write(args.output / "summary.json", summarize(report))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--binary", type=Path, default=Path("target/debug/spraypoint-experiments")
    )
    parser.add_argument("--seeds", type=int, default=256)
    parser.add_argument("--relabelings", type=int, default=16)
    parser.add_argument("--relabel-seeds", type=int, default=64)
    arguments = parser.parse_args()
    if arguments.seeds < 1 or arguments.relabelings < 0 or arguments.relabel_seeds < 1:
        parser.error("positive seed counts and nonnegative relabelings required")
    study(arguments)
