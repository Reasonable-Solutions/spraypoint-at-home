"""Crossed training/evaluation replication with fixed maximum predictors."""

import argparse
import gzip
import math
import shutil
import statistics
import subprocess
from pathlib import Path

import maximum_calibration as calibration
import maximum_holdout as runner
import realization_gap as original
from joint_maximum_campaign import encoded, read, write

ROOT = runner.ROOT
SOURCE = ROOT / "docs/sweeps/maximum-holdout-v1"
CASES = [
    "grid20-spraypoint-h1-permutation-equal",
    "grid20-spraypoint-h2-all-pairs-equal",
    "regular-a-spraypoint-h2-permutation-elephant80",
    "regular-b-spraypoint-h2-all-pairs-equal",
    "grid20-spf_ecmp-h1-permutation-equal",
    "grid20-spf_single-h1-permutation-equal",
]
SIZES = [256, 1024, 4096]
TRAIN_BATCHES = 8
EVAL_BATCHES = 4


def schedule(role, batch):
    if role not in ["training", "hash", "independent"] or not 0 <= batch < (
        TRAIN_BATCHES if role == "training" else EVAL_BATCHES
    ):
        raise ValueError("invalid role/batch")
    start = {"training": 9100000, "hash": 9200000, "independent": 9300000}[
        role
    ] + batch * 10000
    return [
        {
            "mode": "hash" if role == "hash" else "independent",
            "master_seed": 0 if role == "hash" else 940001,
            "seeds": list(
                range(start, start + (max(SIZES) if role == "training" else 1024))
            ),
        }
    ]


def crossed(values):
    """Finite-panel orthogonal sums of squares, not random-effect estimates.

    Rows=training batches, columns=evaluation batches. Population denominators
    give total variance = training-axis + evaluation-axis + interaction.
    """
    if (
        not values
        or not values[0]
        or any(len(r) != len(values[0]) for r in values)
        or any(not math.isfinite(v) for r in values for v in r)
    ):
        raise ValueError("finite rectangular matrix required")
    b, k = len(values), len(values[0])
    row_means = [math.fsum(r) / k for r in values]
    col_means = [math.fsum(row[j] for row in values) / b for j in range(k)]
    mean = math.fsum(row_means) / b
    training = math.fsum((m - mean) ** 2 for m in row_means) / b
    evaluation = math.fsum((m - mean) ** 2 for m in col_means) / k
    interaction = math.fsum(
        (values[i][j] - row_means[i] - col_means[j] + mean) ** 2
        for i in range(b)
        for j in range(k)
    ) / (b * k)
    total = math.fsum((v - mean) ** 2 for row in values for v in row) / (b * k)
    if not math.isclose(
        total, training + evaluation + interaction, rel_tol=1e-10, abs_tol=1e-20
    ):
        raise ValueError("crossed decomposition identity")
    return {
        "mean": mean,
        "training_axis_variance": training,
        "evaluation_axis_variance": evaluation,
        "interaction_variance": interaction,
        "total_variance": total,
        "training_averages": row_means,
        "evaluation_averages": col_means,
    }


def identity():
    return runner.identity() | {
        f"analysis/{name}.py": runner.base.sha(ROOT / "analysis" / f"{name}.py")
        for name in ["training_uncertainty", "test_training_uncertainty"]
    }


def plan(args):
    out = args.directory
    out.mkdir(parents=True, exist_ok=False)
    for folder in [
        "requests",
        "training",
        "predictions",
        "hash",
        "independent",
        "scores",
    ]:
        (out / folder).mkdir()
    old = read(SOURCE / "plan.json")
    if old["binary_sha256"] != runner.base.sha(args.binary):
        raise ValueError("original calculator binary required")
    cases, sources = (
        {},
        {
            str((SOURCE / "plan.json").relative_to(ROOT)): runner.base.sha(
                SOURCE / "plan.json"
            )
        },
    )
    for name in CASES:
        for folder in ["requests", "predictions"]:
            path = SOURCE / folder / f"{name}.json.gz"
            sources[str(path.relative_to(ROOT))] = runner.base.sha(path)
        frozen = read(SOURCE / "predictions" / f"{name}.json.gz")
        if frozen["prediction"] is None:
            raise ValueError(
                "selected diagnostic case was unsupported; do not substitute"
            )
        shutil.copyfile(
            SOURCE / "requests" / f"{name}.json.gz",
            out / "requests" / f"{name}.json.gz",
        )
        cases[name] = {
            "metadata": old["cases"][name],
            "header": frozen["header"],
            "request_sha256": runner.base.sha(out / "requests" / f"{name}.json.gz"),
        }
    write(
        out / "plan.json",
        {
            "version": 1,
            "study": "training-uncertainty-v1",
            "cases": cases,
            "selection": "Six already-inspected supported fixtures: grid h1 permutation equal (prior tail discrepancy), grid h2 all-pairs equal, contrasting regular fixtures, matched grid ECMP/single-path controls. Diagnostic selection, not graph holdout or a population sample. Previously rejected Clos cases remain in the originating study, not replaced here.",
            "hypothesis": "Training replication may explain some prior tail ranking; persistent product/joint differences may remain. Neither monotonic size improvement nor a universal winner is assumed.",
            "sizes": SIZES,
            "training_batches": TRAIN_BATCHES,
            "evaluation_batches_per_mode": EVAL_BATCHES,
            "pairing": "Within each independent training batch, sizes are nested prefixes. Both predictors see identical data. Every prediction is crossed with the same four independent evaluation batches per mode. Predictions frozen before evaluation. Cases share random-number schedules and are not independent graph replicates.",
            "primary_quantiles": ["9/10", "19/20"],
            "exploratory_quantiles": ["99/100"],
            "uncertainty": "Signed tail errors decomposed into finite-panel training-axis, evaluation-axis and interaction variances with population denominators. Descriptive orthogonal decomposition, not unbiased latent variance components or confidence bounds on generalization. Existing per-tail binomial intervals remain conditional on fixed thresholds.",
            "inference": "Repeated sizes/batches do not create new graphs. Eight training batches cannot establish extreme tails. No refit or outcome-dependent batch expansion.",
            "schedules": {
                role: [
                    schedule(role, b)
                    for b in range(
                        TRAIN_BATCHES if role == "training" else EVAL_BATCHES
                    )
                ]
                for role in ["training", "hash", "independent"]
            },
            "budget": {
                "training_realizations": len(CASES) * TRAIN_BATCHES * max(SIZES),
                "evaluation_realizations": len(CASES) * 2 * EVAL_BATCHES * 1024,
            },
            "source_sha256": identity(),
            "origin_sha256": sources,
            "binary_sha256": runner.base.sha(args.binary),
            "scipy": runner.scipy.__version__,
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
        {
            "cases": len(cases),
            "prediction_pairs": len(cases) * TRAIN_BATCHES * len(SIZES),
            "realizations": len(cases)
            * (TRAIN_BATCHES * max(SIZES) + 2 * EVAL_BATCHES * 1024),
        }
    )


def verify(args, binary=False):
    p = read(args.directory / "plan.json")
    if p["source_sha256"] != identity() or p["scipy"] != runner.scipy.__version__:
        raise ValueError("implementation changed after freeze")
    if binary and p["binary_sha256"] != runner.base.sha(args.binary):
        raise ValueError("calculator executable changed")
    for name, spec in p["cases"].items():
        if (
            runner.base.sha(args.directory / "requests" / f"{name}.json.gz")
            != spec["request_sha256"]
        ):
            raise ValueError("case changed")
    for path, digest in p["origin_sha256"].items():
        if runner.base.sha(ROOT / path) != digest:
            raise ValueError("origin changed")
    return p


def paths(directory, name, role, batch):
    return [
        directory / role / f"{name}-b{batch}-{chunk}.json.gz"
        for chunk in range(4 if role == "training" else 1)
    ]


def observations(directory, name, role, batch):
    parts = [read(p) for p in paths(directory, name, role, batch)]
    if any(part[0] != parts[0][0] for part in parts):
        raise ValueError("shard header mismatch")
    rows = [parts[0][0], *[s for part in parts for s in part[1:]]]
    original.validate(rows, runner.request(directory, name, schedule(role, batch)))
    return rows


def collect(args, p, name, role, batch):
    targets = paths(args.directory, name, role, batch)
    if any(path.exists() for path in targets) and not all(
        path.exists() for path in targets
    ):
        raise ValueError("partial observation batch; preserve for explicit recovery")
    if not all(path.exists() for path in targets):
        rows = runner.observe(args, name, schedule(role, batch))
        if rows[0] != p["cases"][name]["header"]:
            raise ValueError(
                "graph/FIB/demand/construction changed from original fixture"
            )
        for chunk, path in enumerate(targets):
            write(path, [rows[0], *rows[1 + chunk * 1024 : 1 + (chunk + 1) * 1024]])
    rows = observations(args.directory, name, role, batch)
    if rows[0] != p["cases"][name]["header"]:
        raise ValueError("stored fixture header mismatch")
    return rows


def prediction_path(directory, name, batch, size):
    return directory / "predictions" / f"{name}-b{batch}-n{size}.json.gz"


def training(args):
    p = verify(args, binary=True)
    if (args.directory / "prediction-freeze.json").exists():
        raise ValueError("predictions already frozen")
    for name in sorted(p["cases"]):
        for batch in range(TRAIN_BATCHES):
            rows = collect(args, p, name, "training", batch)
            for size in SIZES:
                predicted = calibration.predict(rows[0], rows[1 : 1 + size])
                path = prediction_path(args.directory, name, batch, size)
                if path.exists():
                    if read(path) != predicted:
                        raise ValueError("existing prediction differs")
                else:
                    write(path, predicted)
            print(f"predicted {name} batch {batch + 1}/{TRAIN_BATCHES}", flush=True)
    frozen = sorted(
        path
        for folder in ["training", "predictions"]
        for path in (args.directory / folder).glob("*.gz")
    )
    write(
        args.directory / "prediction-freeze.json",
        {
            "version": 1,
            "plan_sha256": runner.base.sha(args.directory / "plan.json"),
            "artifacts": {
                str(path.relative_to(args.directory)): runner.base.sha(path)
                for path in frozen
            },
        },
    )


def score_case(directory, name):
    evaluation = {}
    for mode in ["hash", "independent"]:
        for batch in range(EVAL_BATCHES):
            rows = observations(directory, name, mode, batch)
            evaluation[mode, batch] = [
                max(r) for r in calibration.loads(rows[0], rows[1:])
            ]
    results = []
    for size in SIZES:
        for train_batch in range(TRAIN_BATCHES):
            predicted = read(prediction_path(directory, name, train_batch, size))
            for (mode, eval_batch), peaks in sorted(evaluation.items()):
                results.append(
                    {
                        "size": size,
                        "training_batch": train_batch,
                        "evaluation_batch": eval_batch,
                        "mode": mode,
                        "score": calibration.evaluate(predicted, peaks),
                    }
                )
    return results


def summarize_case(rows):
    indexed = {
        (r["size"], r["training_batch"], r["evaluation_batch"], r["mode"]): r["score"]
        for r in rows
    }
    if len(indexed) != len(SIZES) * TRAIN_BATCHES * EVAL_BATCHES * 2 or len(
        indexed
    ) != len(rows):
        raise ValueError("incomplete or duplicate crossed scores")
    summary = {}
    for mode in ["hash", "independent"]:
        summary[mode] = {}
        for size in SIZES:
            models = {}
            for model in ["joint", "product"]:
                matrix = [
                    [
                        indexed[size, b, k, mode]["models"][model]
                        for k in range(EVAL_BATCHES)
                    ]
                    for b in range(TRAIN_BATCHES)
                ]
                models[model] = {
                    "mean_normalized_wasserstein": statistics.mean(
                        s["normalized_wasserstein"] for r in matrix for s in r
                    ),
                    "quantiles": {},
                }
                for q in calibration.QUANTILES:
                    key = str(q)
                    values = [
                        [s["quantiles"][key]["observed_minus_predicted"] for s in r]
                        for r in matrix
                    ]
                    models[model]["quantiles"][key] = {
                        "signed_tail_error": crossed(values),
                        "mean_absolute_tail_error": statistics.mean(
                            abs(v) for r in values for v in r
                        ),
                        "mean_normalized_pinball_loss": statistics.mean(
                            s["quantiles"][key]["normalized_pinball_loss"]
                            for r in matrix
                            for s in r
                        ),
                        "training_thresholds": [
                            r[0]["quantiles"][key]["threshold"] for r in matrix
                        ],
                        "training_tail_probabilities": [
                            r[0]["quantiles"][key]["predicted_exceedance"]
                            for r in matrix
                        ],
                    }
            summary[mode][str(size)] = models
    return summary


def report(directory, p):
    return {
        "version": 1,
        "budget": p["budget"],
        "cases": {
            name: {
                "metadata": spec["metadata"],
                "summary": summarize_case(
                    read(directory / "scores" / f"{name}.json.gz")
                ),
            }
            for name, spec in sorted(p["cases"].items())
        },
    }


def evaluation(args):
    p = verify(args, binary=True)
    runner.verify_freeze(args.directory)
    for name in sorted(p["cases"]):
        for mode in ["hash", "independent"]:
            for batch in range(EVAL_BATCHES):
                collect(args, p, name, mode, batch)
        path = args.directory / "scores" / f"{name}.json.gz"
        if not path.exists():
            write(path, score_case(args.directory, name))
        print(f"evaluated {name}", flush=True)
    write(args.directory / "report.json", report(args.directory, p))


def check(args):
    p = verify(args)
    runner.verify_freeze(args.directory)
    for name in sorted(p["cases"]):
        for batch in range(TRAIN_BATCHES):
            rows = observations(args.directory, name, "training", batch)
            if rows[0] != p["cases"][name]["header"]:
                raise ValueError("training header changed")
            for size in SIZES:
                predicted = calibration.predict(rows[0], rows[1 : 1 + size])
                if encoded(predicted) != gzip.decompress(
                    prediction_path(args.directory, name, batch, size).read_bytes()
                ):
                    raise ValueError("prediction replay differs")
        for mode in ["hash", "independent"]:
            for batch in range(EVAL_BATCHES):
                if (
                    observations(args.directory, name, mode, batch)[0]
                    != p["cases"][name]["header"]
                ):
                    raise ValueError("evaluation header changed")
        if encoded(score_case(args.directory, name)) != gzip.decompress(
            (args.directory / "scores" / f"{name}.json.gz").read_bytes()
        ):
            raise ValueError("score replay differs")
    if (
        encoded(report(args.directory, p))
        != (args.directory / "report.json").read_bytes()
    ):
        raise ValueError("report replay differs")
    files = sorted(
        path
        for path in args.directory.rglob("*")
        if path.is_file() and path.name not in ["README.md", "verification.json"]
    )
    proof = {
        "version": 1,
        "cases": len(p["cases"]),
        "prediction_pairs": len(CASES) * TRAIN_BATCHES * len(SIZES),
        "crossed_score_pairs": len(CASES)
        * TRAIN_BATCHES
        * len(SIZES)
        * EVAL_BATCHES
        * 2,
        "byte_identical_prediction_score_report_replay": True,
        "artifacts": {
            str(path.relative_to(args.directory)): runner.base.sha(path)
            for path in files
        },
    }
    path = args.directory / "verification.json"
    if path.exists():
        if read(path) != proof:
            raise ValueError("verification differs")
    else:
        write(path, proof)
    print({k: v for k, v in proof.items() if k != "artifacts"})


def export(args):
    verify(args)
    runner.verify_freeze(args.directory)
    if args.output is None:
        raise ValueError("--output required")
    shutil.copytree(args.directory, args.output)
    args.directory = args.output
    check(args)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command", choices=["plan", "training", "evaluation", "check", "export"]
    )
    parser.add_argument("directory", type=Path)
    parser.add_argument(
        "--binary", type=Path, default=ROOT / "target/release/spraypoint-experiments"
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    globals()[args.command](args)
