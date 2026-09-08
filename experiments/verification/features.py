"""Exact JSON-key normalization for frozen regime-v1 feature verification.

No float tolerances, score changes, or changes to the frozen analysis sources.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "analysis"))
# isort: off
# Campaign sets BLAS thread limits before analysis imports NumPy/SciPy.
import regime_campaign as campaign
import regime_analysis as analysis
# isort: on

original_features = analysis.structural_features


def normalize_histogram(features):
    histogram = features["distance_histogram"]
    if any(type(k) is not int or k < 1 for k in histogram):
        raise ValueError("expected positive integer distance keys before JSON encoding")
    # JSON objects only have string keys. Normalize BEFORE sort_keys=True sorts
    # them, matching the type of keys loaded from the immutable score archive.
    return features | {"distance_histogram": {str(k): v for k, v in histogram.items()}}


def structural_features(graph):
    return normalize_histogram(original_features(graph))


def require_equal(expected, actual, label):
    if campaign.encoded(expected) != campaign.encoded(actual):
        differences = sorted(
            k
            for k in expected.keys() | actual.keys()
            if campaign.encoded(expected.get(k)) != campaign.encoded(actual.get(k))
        )
        raise ValueError(f"feature replay differs: {label}; fields={differences}")
