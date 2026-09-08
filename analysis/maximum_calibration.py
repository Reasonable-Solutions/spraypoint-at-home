"""Prediction from reference draws only; evaluation on disjoint peak samples."""

import bisect
import math
from collections import Counter
from fractions import Fraction
from functools import lru_cache

from scipy.stats import binomtest

import joint_maximum as joint

QUANTILES = [Fraction(9, 10), Fraction(19, 20), Fraction(99, 100)]


def loads(header, samples):
    scale = Fraction(
        header["demand_scale"]["numerator"], header["demand_scale"]["denominator"]
    )
    if scale <= 0 or not samples or not header["edges"]:
        raise ValueError("nonempty positive-demand observations required")
    if any(e["capacity"] <= 0 for e in header["edges"]):
        raise ValueError("positive capacity required")
    rows = []
    for s in samples:
        if len(s["loads"]) != len(header["edges"]) or any(
            not isinstance(v, int) or v < 0 for v in s["loads"]
        ):
            raise ValueError("invalid loads")
        rows.append(
            [
                scale * Fraction(v, e["capacity"])
                for v, e in zip(s["loads"], header["edges"])
            ]
        )
    return rows


def predict(header, training):
    if any(s["mode"] != "independent" for s in training):
        raise ValueError("prediction requires independent reference samples")
    cdf = joint.distributions(loads(header, training))
    summary = joint.summarize(cdf)
    models = {}
    for model, column in [("joint", 1), ("product", 2)]:
        quantiles = {}
        for q in QUANTILES:
            row = next(row for row in cdf if row[column] >= q)
            quantiles[str(q)] = {
                "threshold": [row[0].numerator, row[0].denominator],
                "predicted_exceedance": float(1 - row[column]),
            }
        models[model] = {"mean": summary[f"{model}_mean"], "quantiles": quantiles}
    return {
        "training_samples": len(training),
        "expected_peak": max(e["mean"] for e in header["edges"]),
        "models": models,
        "cdf": [[v.numerator, v.denominator, float(j), float(p)] for v, j, p in cdf],
    }


@lru_cache(maxsize=None)
def interval(k, n):
    ci = binomtest(k, n).proportion_ci(confidence_level=0.95, method="exact")
    return [ci.low, ci.high]


def evaluate(prediction, peaks):
    if not peaks or any(p < 0 for p in peaks):
        raise ValueError("nonnegative nonempty evaluation required")
    peaks = sorted(peaks)
    n = len(peaks)
    expected = prediction["expected_peak"]
    if not math.isfinite(expected) or expected <= 0:
        raise ValueError("positive expected peak required")
    atoms = {Fraction(a, b): (j, p) for a, b, j, p in prediction["cdf"]}
    counts = Counter(peaks)
    observed_mean = float(sum(peaks) / n)
    scores = {}
    for model, index in [("joint", 0), ("product", 1)]:
        previous, predicted_cdf, observed_cdf = Fraction(0), 0.0, 0.0
        w1, ks = 0.0, 0.0
        for value in sorted(set(atoms) | set(counts)):
            w1 += float(value - previous) * abs(predicted_cdf - observed_cdf)
            if value in atoms:
                predicted_cdf = atoms[value][index]
            observed_cdf += counts[value] / n
            ks = max(ks, abs(predicted_cdf - observed_cdf))
            previous = value
        tails = {}
        for q in QUANTILES:
            prediction_q = prediction["models"][model]["quantiles"][str(q)]
            t = Fraction(*prediction_q["threshold"])
            k = n - bisect.bisect_right(peaks, t)
            predicted_tail = prediction_q["predicted_exceedance"]
            pinball = (
                sum(q * (v - t) if v >= t else (1 - q) * (t - v) for v in peaks) / n
            )
            empirical_q = peaks[math.ceil(q * n) - 1]
            tails[str(q)] = {
                "threshold": prediction_q["threshold"],
                "predicted_exceedance": predicted_tail,
                "observed_exceedances": k,
                "observed_exceedance": k / n,
                "observed_minus_predicted": k / n - predicted_tail,
                "conditional_evaluation_interval95": interval(k, n),
                "normalized_pinball_loss": float(pinball) / expected,
                "normalized_quantile_error": float(t - empirical_q) / expected,
            }
        predicted_mean = prediction["models"][model]["mean"]
        scores[model] = {
            "predicted_mean": predicted_mean,
            "normalized_mean_error": (predicted_mean - observed_mean) / expected,
            "normalized_wasserstein": w1 / expected,
            "kolmogorov_distance": ks,
            "quantiles": tails,
        }
    return {"evaluation_samples": n, "observed_mean": observed_mean, "models": scores}
