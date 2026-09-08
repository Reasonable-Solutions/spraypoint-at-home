"""Discovery-only selection and finite-panel paired Monte Carlo uncertainty."""

import math
from collections import defaultdict

import numpy as np


def quantile(values, q):
    """Inverse empirical CDF: order statistic ceil(q*n), never interpolation."""
    values = sorted(values)
    if not values:
        raise ValueError("empty quantile")
    return values[max(0, math.ceil(q * len(values)) - 1)]


def comparison(spraypoint, baseline):
    if spraypoint["status"] != "supported":
        return None
    if baseline["status"] != "supported":
        raise ValueError("unsupported SPF baseline")
    if spraypoint["workload_digests"] != baseline["workload_digests"]:
        raise ValueError("unmatched baseline demands")
    rows = []
    for a, b in zip(spraypoint["workloads"], baseline["workloads"]):
        modes = {}
        for mode in ["hash", "independent"]:
            av, bv = a[mode], b[mode]
            if (
                av["seeds"] != bv["seeds"]
                or not av["peaks"]
                or len(av["peaks"]) != len(bv["peaks"])
            ):
                raise ValueError("unpaired realization schedules")
            modes[mode] = float(np.mean(av["peaks"]) / np.mean(bv["peaks"]))
        if a["expected_peak"] <= 0 or b["expected_peak"] <= 0:
            raise ValueError("empty expected profile")
        rows.append(
            {
                "ratios": modes,
                "expected_ratio": a["expected_peak"] / b["expected_peak"],
                "cost_ratio": a["capacity_cost"] / b["capacity_cost"],
                "concentration_ratio": (a["expected_peak"] / a["capacity_cost"])
                / (b["expected_peak"] / b["capacity_cost"]),
            }
        )
    return rows


def select(rows, expected_count):
    """Input must be exclusively discovery; all requested rows count for support."""
    grouped = defaultdict(list)
    for row in rows:
        if row["cohort"] != "discovery":
            raise ValueError("validation leakage into selection")
        grouped[row["parameter"]].append(row)
    candidates = []
    for parameter, entries in sorted(grouped.items()):
        if len(entries) != expected_count or any(e["ratios"] is None for e in entries):
            continue
        states = defaultdict(list)
        for entry in entries:
            states[entry["state"]].extend(r["ratios"]["hash"] for r in entry["ratios"])
        score = max(quantile(v, 0.95) for v in states.values())
        candidates.append({"parameter": parameter, "score": score})
    if not candidates:
        return {
            "selected": None,
            "reason": "no supported complete discovery tuple",
            "candidates": [],
        }
    best_score = min(c["score"] for c in candidates)
    # The frozen lexicographic order uses the canonical parameter key.
    best = min(
        c["parameter"]
        for c in candidates
        if abs(c["score"] - best_score) <= 1e-9 * max(1, abs(best_score))
    )
    return {"selected": best, "candidates": candidates}


def simultaneous_upper(spray, baseline, replicates, seed):
    """Basic paired max-deviation bootstrap, conditional on fixed graph panel.

    Rows are workload cells, columns the SAME hash-seed schedule everywhere.
    Resampling columns jointly preserves empirical cross-cell dependence.
    """
    a, b = np.asarray(spray, dtype=np.float64), np.asarray(baseline, dtype=np.float64)
    if (
        a.ndim != 2
        or a.shape != b.shape
        or min(a.shape) == 0
        or replicates < 1
        or np.any(~np.isfinite(a))
        or np.any(~np.isfinite(b))
        or np.any(a < 0)
        or np.any(b <= 0)
    ):
        raise ValueError("invalid paired bootstrap panel")
    ratios = np.mean(a, axis=1) / np.mean(b, axis=1)
    rng = np.random.Generator(np.random.PCG64(seed))
    deviations = []
    for _ in range(replicates):
        indices = rng.integers(0, a.shape[1], size=a.shape[1])
        sampled = np.mean(a[:, indices], axis=1) / np.mean(b[:, indices], axis=1)
        deviations.append(float(np.max(sampled - ratios)))
    increment = max(0.0, quantile(deviations, 0.95))
    return {
        "ratios": ratios.tolist(),
        "upper": (ratios + increment).tolist(),
        "simultaneous_increment": increment,
        "method": "paired-hash-block-basic-max-deviation-bootstrap-v1",
        "replicates": replicates,
    }


def ridge_fit_predict(train_x, train_y, test_x):
    """Discovery-only standardization; alpha=1, unpenalized intercept."""
    x, y, z = map(lambda a: np.asarray(a, dtype=np.float64), (train_x, train_y, test_x))
    if (
        x.ndim != 2
        or z.ndim != 2
        or not len(x)
        or x.shape[1] != z.shape[1]
        or len(y) != len(x)
    ):
        raise ValueError("invalid ridge inputs")
    mean, scale = x.mean(axis=0), x.std(axis=0)
    scale[scale == 0] = 1
    x = np.column_stack([np.ones(len(x)), (x - mean) / scale])
    z = np.column_stack([np.ones(len(z)), (z - mean) / scale])
    penalty = np.eye(x.shape[1])
    penalty[0, 0] = 0
    coefficients = np.linalg.solve(x.T @ x + penalty, x.T @ y)
    return {
        "prediction": (z @ coefficients).tolist(),
        "coefficients": coefficients.tolist(),
        "mean": mean.tolist(),
        "scale": scale.tolist(),
        "alpha": 1,
    }
