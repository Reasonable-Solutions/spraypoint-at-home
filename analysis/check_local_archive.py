"""Verify edge-local archive, train-only fits, and every held-out prediction."""

import argparse
import json
import math
from pathlib import Path

import allocation_replication as base
import demand_cross as demand
import edge_local as local
import ensemble_holdout as holdout


def read(path):
    return json.loads(path.read_text())


def main(directory, archive, study=local, expected_predictions=5760):
    plan = read(directory / "plan.json")
    assert plan["source_sha256"] == study.identity()
    assert plan["binary_sha256"] == base.sha(
        Path("target/release/spraypoint-experiments")
    )
    for name in ["plan.json", "selection.json", "panel.json"]:
        assert (directory / name).read_bytes() == (archive / name).read_bytes()
    requests = read(archive / "requests.json")
    selection = read(archive / "selection.json")
    train, test = set(selection["train_pair_seeds"]), set(selection["test_pair_seeds"])
    assert not train & test
    lookups = {}
    for graph, request in requests.items():
        path = directory / "requests" / f"{graph}.json"
        assert read(path) == request
        assert base.sha(path) == plan["request_sha256"][path.name]
        path = directory / "observations" / f"{graph}.jsonl"
        assert path.read_bytes() == (archive / "observations" / path.name).read_bytes()
        lookups[graph] = study.validate(base.rows(path), request, graph)
    report = read(archive / "report.json")
    prediction_paths = report.pop("prediction_shards")
    for path in report.pop("graph_surface_shards").values():
        report["surfaces"].extend(base.rows(archive / path))
    report["surfaces"].sort(
        key=lambda r: tuple(
            r[k]
            for k in ["cohort", "h", "baseline", "traffic", "flow_ids", "sizes", "fold"]
        )
    )
    assert report == read(directory / "report.json")
    predictions = b"".join((archive / path).read_bytes() for path in prediction_paths)
    assert predictions == (directory / "report.predictions.jsonl").read_bytes()
    for name in ["report.json", "report.predictions.jsonl"]:
        assert (directory / name).read_bytes() == (
            directory / ("replay-" + name)
        ).read_bytes()
    models = {(m["h"], m["baseline"], m["model"]): m for m in report["models"]}
    panel = read(archive / "panel.json")
    for (h, baseline, name), model in models.items():
        assert model["feature_indices"] == study.FEATURES[name]
        if model["fit"] is None:
            assert name == "expected"
            continue
        records = []
        for item in panel:
            graph = item["graph_id"]
            rows = lookups[graph]
            for k, a in rows.items():
                if k[:2] != ("spraypoint", h) or k[-1] not in train:
                    continue
                b = rows[(baseline, 1, *k[2:])]
                if a["actual"] is None:
                    continue
                expected = (
                    a["expected"]["peak_expected_utilization"]
                    / b["expected"]["peak_expected_utilization"]
                )
                actual = base.number(a["actual"]["peak_utilization"]) / base.number(
                    b["actual"]["peak_utilization"]
                )
                features = study.features(a, b)
                records.append(
                    {
                        "graph": graph,
                        "features": [features[i] for i in model["feature_indices"]],
                        "target": math.log(actual / expected),
                    }
                )
        assert demand.fit(records, len(model["feature_indices"])) == model["fit"]
    count = 0
    for line in predictions.splitlines():
        p = json.loads(line)
        assert p["fold"] == "test" and p["treatment"]["pair_seed"] in test
        k = demand.key(p)
        a = lookups[p["graph"]][k]
        b = lookups[p["graph"]][(p["baseline"], 1, *k[2:])]
        assert p["features"] == study.features(a, b)
        expected = (
            a["expected"]["peak_expected_utilization"]
            / b["expected"]["peak_expected_utilization"]
        )
        actual = base.number(a["actual"]["peak_utilization"]) / base.number(
            b["actual"]["peak_utilization"]
        )
        assert p["expected_ratio"] == expected and p["actual_ratio"] == actual
        model = models[(p["h"], p["baseline"], p["model"])]
        correction = (
            0
            if model["fit"] is None
            else demand.predict(
                model["fit"], [p["features"][i] for i in model["feature_indices"]]
            )
        )
        ratio = expected * math.exp(correction)
        assert p["predicted_ratio"] == ratio
        assert p["absolute_log_error"] == abs(math.log(actual / ratio))
        assert p["sign_agreement"] == float(holdout.sign(ratio) == holdout.sign(actual))
        count += 1
    assert count == expected_predictions
    print(json.dumps({"verified_predictions": count, "verified_models": len(models)}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument(
        "--archive", type=Path, default=Path("docs/sweeps/edge-local-v1")
    )
    args = parser.parse_args()
    main(args.directory, args.archive)
