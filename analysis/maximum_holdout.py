"""Two-phase frozen prediction/evaluation campaign using the Rust flow tracer."""

import argparse
import gzip
import json
import shutil
import subprocess
from pathlib import Path

import networkx as nx
import scipy

import allocation_replication as base
import maximum_calibration as calibration
import realization_gap as original
from joint_maximum_campaign import encoded, read, write

ROOT = base.ROOT
GRAPHS = [
    ("regular-a", "regular", 16, 6, 610001),
    ("regular-b", "regular", 16, 6, 610002),
    ("grid20", "grid", 4, 5, 0),
    ("clos16", "clos", 12, 4, 0),
]
TRAINING = [
    {
        "mode": "independent",
        "master_seed": 730001,
        "seeds": list(range(7000000, 7001024)),
    }
]
EVALUATION = [
    {"mode": "hash", "master_seed": 0, "seeds": list(range(8000000, 8002048))},
    {
        "mode": "independent",
        "master_seed": 730001,
        "seeds": list(range(7100000, 7102048)),
    },
]


def identity():
    return base.source_identity() | {
        f"analysis/{name}.py": base.sha(ROOT / "analysis" / f"{name}.py")
        for name in [
            "maximum_calibration",
            "maximum_holdout",
            "test_maximum_calibration",
            "joint_maximum",
            "joint_maximum_campaign",
            "realization_gap",
        ]
    }


def call(binary, *args, value=None):
    raw = subprocess.check_output(
        [str(binary), *args], input=None if value is None else encoded(value)
    )
    return raw


def network(graph):
    g = nx.Graph()
    g.add_nodes_from(n["id"] for n in graph["nodes"])
    g.add_edges_from((e["a"], e["b"]) for e in graph["edges"])
    return g


def plan(args):
    out = args.directory
    out.mkdir(parents=True, exist_ok=False)
    for folder in [
        "graphs",
        "requests",
        "training",
        "predictions",
        "evaluation",
        "scores",
    ]:
        (out / folder).mkdir()
    selection = {
        "version": 1,
        "graphs": GRAPHS,
        "routing_seed": 620001,
        "matrix_seed": 630001,
        "pair_seed": 640001,
        "size_seed": 650001,
        "flow_ids": 4,
        "training_sampling": TRAINING,
        "evaluation_sampling": EVALUATION,
        "primary_quantiles": ["9/10", "19/20"],
        "exploratory_quantiles": ["99/100"],
        "hypothesis": "Whole-path joint predictions may transfer better than product marginals on structured graphs; no assumed winner.",
        "scope": "Fresh graph instances relative to the preceding four-graph joint diagnostic; Clos is a family challenge absent there, not novel to all earlier project research. Grid also changes size. No fitted predictor or universal family-generalization claim.",
        "phase_boundary": "All training predictions frozen and checksummed before any evaluation simulation. No test labels used for marginal estimation or threshold selection.",
        "uncertainty": "95% exact binomial intervals for evaluation exceedance, conditional on frozen thresholds and pseudorandom draws treated as independent. Not simultaneous intervals and do not include training uncertainty. No significance-count calibration claim.",
        "training_uncertainty": "1024 reference draws and no bootstrap/repeated training batches; finite training-CDF error remains part of prediction error. p99 has roughly ten training-tail observations and is exploratory.",
        "failure_policy": "Keep unsupported construction records without replacement; unexpectedly failed SPF or invalid forwarding is a fatal campaign error.",
        "budget": {
            "cases": 64,
            "maximum_training_realizations": 65536,
            "maximum_evaluation_realizations": 262144,
        },
    }
    write(out / "selection.json", selection)
    old_archive = ROOT / "docs/sweeps/realization-gap-v1"
    old_inputs, old_graphs = {}, {}
    for path in sorted((old_archive / "requests").glob("*.json.gz")):
        g = read(path)["case"]["graph"]
        key = encoded(g)
        if key not in old_graphs:
            old_graphs[key] = network(g)
            old_inputs[str(path.relative_to(ROOT))] = base.sha(path)
    cases, inputs, new_graphs = {}, {}, []
    for label, family, n, degree, seed in GRAPHS:
        fixture = json.loads(
            call(
                args.binary,
                "generate",
                "--family",
                family,
                "--n",
                str(n),
                "--degree",
                str(degree),
                "--seed",
                str(seed),
            )
        )
        physical = fixture["graph"]
        g = network(physical)
        if any(
            nx.is_isomorphic(g, previous)
            for previous in [*old_graphs.values(), *new_graphs]
        ):
            raise ValueError(
                f"predeclared graph repeats a prior diagnostic fixture: {label}; stop, do not replace silently"
            )
        new_graphs.append(g)
        path = out / "graphs" / f"{label}.json"
        write(path, fixture)
        inputs[str(path.relative_to(out))] = base.sha(path)
        weighted = {
            "version": 1,
            "allocation": {
                "version": 1,
                "graph": physical,
                "routing_seeds": [620001],
                "traffic_seeds": [630001],
                "flow_seeds": [8000000],
                "flow_counts": [4],
                "include_construction": False,
            },
            "size_seeds": [650001],
            "pair_seeds": [640001],
        }
        for index in range(1, 32, 2):
            case = json.loads(
                call(
                    args.binary,
                    "weighted-case",
                    "/dev/stdin",
                    str(index),
                    value=weighted,
                )
            )
            if case["graph"] != physical:
                raise ValueError("weighted case changed graph")
            traffic = (
                "all-pairs"
                if len({(f["src"], f["dst"]) for f in case["flows"]})
                > len(physical["nodes"])
                else "permutation"
            )
            sizes = "equal" if (index // 2) % 2 == 0 else "elephant80"
            name = f"{label}-{case['routing']}-h{case['params']['h']}-{traffic}-{sizes}"
            path = out / "requests" / f"{name}.json.gz"
            write(path, case)
            inputs[str(path.relative_to(out))] = base.sha(path)
            cases[name] = {
                "graph": label,
                "family": family,
                "routing": case["routing"],
                "h": case["params"]["h"],
                "traffic": traffic,
                "sizes": sizes,
            }
    if len(cases) != 64:
        raise ValueError("unexpected schedule")
    write(
        out / "plan.json",
        {
            "version": 1,
            "study": "maximum-holdout-v1",
            "cases": cases,
            "selection_sha256": base.sha(out / "selection.json"),
            "source_sha256": identity(),
            "binary_sha256": base.sha(args.binary),
            "scipy": scipy.__version__,
            "inputs": inputs,
            "novelty_oracle_sha256": old_inputs,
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
                "novel_graphs": len(new_graphs),
                **selection["budget"],
            }
        )
    )


def verify_inputs(args, binary=False):
    p = read(args.directory / "plan.json")
    if p["source_sha256"] != identity() or p["scipy"] != scipy.__version__:
        raise ValueError("source/environment changed after freeze")
    if binary and p["binary_sha256"] != base.sha(args.binary):
        raise ValueError("calculator executable changed")
    if p["selection_sha256"] != base.sha(args.directory / "selection.json"):
        raise ValueError("selection changed")
    for root, paths in [
        (args.directory, p["inputs"]),
        (ROOT, p["novelty_oracle_sha256"]),
    ]:
        for name, digest in paths.items():
            if base.sha(root / name) != digest:
                raise ValueError(f"input changed: {name}")
    return p


def request(directory, name, schedule):
    return {
        "version": 1,
        "case": read(directory / "requests" / f"{name}.json.gz"),
        "sampling": schedule,
    }


def observe(args, name, schedule):
    req = request(args.directory, name, schedule)
    rows = [
        json.loads(line)
        for line in call(
            args.binary, "realization", "/dev/stdin", value=req
        ).splitlines()
    ]
    original.validate(rows, req)
    if rows[0]["error"] is not None and req["case"]["routing"] != "spraypoint":
        raise ValueError("SPF unexpectedly failed")
    return rows


def training(args):
    p = verify_inputs(args, binary=True)
    if (args.directory / "prediction-freeze.json").exists():
        raise ValueError("predictions already frozen")
    for name in sorted(p["cases"]):
        path = args.directory / "training" / f"{name}.json.gz"
        if not path.exists():
            write(path, observe(args, name, TRAINING))
        rows = read(path)
        original.validate(rows, request(args.directory, name, TRAINING))
        result = {
            "header": rows[0],
            "prediction": None
            if rows[0]["error"] is not None
            else calibration.predict(rows[0], rows[1:]),
        }
        dest = args.directory / "predictions" / f"{name}.json.gz"
        if dest.exists():
            if read(dest) != result:
                raise ValueError("existing prediction mismatch")
        else:
            write(dest, result)
        print(f"predicted {name}", flush=True)
    paths = [
        args.directory / folder / f"{name}.json.gz"
        for name in sorted(p["cases"])
        for folder in ["training", "predictions"]
    ]
    write(
        args.directory / "prediction-freeze.json",
        {
            "version": 1,
            "plan_sha256": base.sha(args.directory / "plan.json"),
            "artifacts": {
                str(path.relative_to(args.directory)): base.sha(path) for path in paths
            },
        },
    )


def verify_freeze(directory):
    f = read(directory / "prediction-freeze.json")
    if f["plan_sha256"] != base.sha(directory / "plan.json"):
        raise ValueError("plan changed after prediction freeze")
    for path, digest in f["artifacts"].items():
        if base.sha(directory / path) != digest:
            raise ValueError(f"frozen prediction/training changed: {path}")


def evaluation_paths(directory, name):
    return [
        directory / "evaluation" / f"{name}-{mode}-{chunk}.json.gz"
        for mode in ["hash", "independent"]
        for chunk in range(2)
    ]


def load_evaluation(directory, name):
    parts = [read(path) for path in evaluation_paths(directory, name)]
    if any(part[0] != parts[0][0] for part in parts):
        raise ValueError("evaluation header mismatch")
    return [parts[0][0], *[sample for part in parts for sample in part[1:]]]


def score(directory, name):
    frozen = read(directory / "predictions" / f"{name}.json.gz")
    if frozen["prediction"] is None:
        return {"error": frozen["header"]["error"], "modes": {}}
    rows = load_evaluation(directory, name)
    if rows[0] != frozen["header"]:
        raise ValueError("evaluation graph/FIB/demand differs from prediction")
    original.validate(rows, request(directory, name, EVALUATION))
    modes = {}
    for mode in ["hash", "independent"]:
        samples = [s for s in rows[1:] if s["mode"] == mode]
        peaks = [max(row) for row in calibration.loads(rows[0], samples)]
        modes[mode] = calibration.evaluate(frozen["prediction"], peaks)
    return {"error": None, "modes": modes}


def report(directory, p):
    cases = {
        name: {"metadata": meta, **read(directory / "scores" / f"{name}.json")}
        for name, meta in sorted(p["cases"].items())
    }
    supported = sum(c["error"] is None for c in cases.values())
    return {
        "version": 1,
        "cases": cases,
        "supported_cases": supported,
        "unsupported_cases": len(cases) - supported,
        "training_realizations": supported * 1024,
        "evaluation_realizations": supported * 4096,
    }


def evaluation(args):
    p = verify_inputs(args, binary=True)
    verify_freeze(args.directory)
    for name in sorted(p["cases"]):
        frozen = read(args.directory / "predictions" / f"{name}.json.gz")
        if frozen["prediction"] is not None:
            paths = evaluation_paths(args.directory, name)
            if any(path.exists() for path in paths) and not all(
                path.exists() for path in paths
            ):
                raise ValueError(
                    f"partial evaluation for {name}; preserve it for explicit recovery"
                )
            if not all(path.exists() for path in paths):
                rows = observe(args, name, EVALUATION)
                for index, path in enumerate(paths):
                    write(
                        path,
                        [rows[0], *rows[1 + index * 1024 : 1 + (index + 1) * 1024]],
                    )
        dest = args.directory / "scores" / f"{name}.json"
        if not dest.exists():
            write(dest, score(args.directory, name))
        print(f"evaluated {name}", flush=True)
    write(args.directory / "report.json", report(args.directory, p))


def check(args):
    p = verify_inputs(args)
    verify_freeze(args.directory)
    for name in sorted(p["cases"]):
        rows = read(args.directory / "training" / f"{name}.json.gz")
        original.validate(rows, request(args.directory, name, TRAINING))
        predicted = (
            None
            if rows[0]["error"] is not None
            else calibration.predict(rows[0], rows[1:])
        )
        if encoded({"header": rows[0], "prediction": predicted}) != gzip.decompress(
            (args.directory / "predictions" / f"{name}.json.gz").read_bytes()
        ):
            raise ValueError("prediction replay differs")
        if (
            encoded(score(args.directory, name))
            != (args.directory / "scores" / f"{name}.json").read_bytes()
        ):
            raise ValueError("score replay differs")
    if (
        encoded(report(args.directory, p))
        != (args.directory / "report.json").read_bytes()
    ):
        raise ValueError("report replay differs")
    paths = sorted(
        path
        for path in args.directory.rglob("*")
        if path.is_file() and path.name not in ["README.md", "verification.json"]
    )
    proof = {
        "version": 1,
        "cases": len(p["cases"]),
        "byte_identical_prediction_score_report_replay": True,
        "prediction_freeze_sha256": base.sha(args.directory / "prediction-freeze.json"),
        "artifacts": {
            str(path.relative_to(args.directory)): base.sha(path) for path in paths
        },
    }
    path = args.directory / "verification.json"
    if path.exists():
        if read(path) != proof:
            raise ValueError("artifact manifest differs")
    else:
        write(path, proof)
    print(
        json.dumps({k: v for k, v in proof.items() if k != "artifacts"}, sort_keys=True)
    )


def export(args):
    verify_inputs(args)
    verify_freeze(args.directory)
    if args.output is None:
        raise ValueError("--output required")
    # Only this campaign's generated directory; fail rather than overwrite.
    shutil.copytree(args.directory, args.output)
    args.directory = args.output
    check(args)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "command", choices=["plan", "training", "evaluation", "check", "export"]
    )
    p.add_argument("directory", type=Path)
    p.add_argument(
        "--binary", type=Path, default=ROOT / "target/release/spraypoint-experiments"
    )
    p.add_argument("--output", type=Path)
    args = p.parse_args()
    globals()[args.command](args)
