import copy
import json
import unittest

import features


def path_graph(n):
    return {
        "version": 1,
        "nodes": [{"id": i, "up": True} for i in range(n)],
        "edges": [
            {"id": i, "a": i, "b": i + 1, "up": True, "cost": 1, "capacity": 1000}
            for i in range(n - 1)
        ],
    }


class FeatureReplayTests(unittest.TestCase):
    def test_real_distance_ten_roundtrip_regression(self):
        original = features.original_features(path_graph(11))
        archived = json.loads(features.campaign.encoded(original))
        self.assertNotEqual(
            features.campaign.encoded(original), features.campaign.encoded(archived)
        )
        normalized = features.normalize_histogram(original)
        features.require_equal(archived, normalized, "path11")
        self.assertEqual(normalized["distance_histogram"]["10"], 2)
        self.assertTrue(all(type(k) is int for k in original["distance_histogram"]))
        self.assertEqual(normalized, json.loads(features.campaign.encoded(normalized)))

    def test_tiny_graph_still_exact(self):
        original = features.original_features(path_graph(4))
        self.assertEqual(
            features.campaign.encoded(original),
            features.campaign.encoded(features.normalize_histogram(original)),
        )

    def test_only_histogram_key_types_change(self):
        original = features.original_features(path_graph(11))
        before = copy.deepcopy(original)
        actual = features.normalize_histogram(original)
        for key in original.keys() - {"distance_histogram"}:
            self.assertEqual(
                features.campaign.encoded(original[key]),
                features.campaign.encoded(actual[key]),
            )
        self.assertEqual(original, before)

    def test_real_mismatches_are_rejected(self):
        value = features.structural_features(path_graph(11))
        for key in ["diameter", "normalized_laplacian_lambda2", "spectral_residual"]:
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, key):
                features.require_equal(
                    value, value | {key: value[key] + 1e-12}, "changed"
                )
        changed = copy.deepcopy(value)
        changed["distance_histogram"]["10"] += 1
        with self.assertRaisesRegex(ValueError, "distance_histogram"):
            features.require_equal(value, changed, "changed-count")
        with self.assertRaises(ValueError):
            features.require_equal(value, value | {"unexpected": 1}, "changed-schema")

    def test_unexpected_keys_fail_closed(self):
        for histogram in [{"1": 2}, {0: 2}, {True: 2}, {1.5: 2}, {1: 2, "1": 3}]:
            with self.subTest(histogram=histogram), self.assertRaises(ValueError):
                features.normalize_histogram({"distance_histogram": histogram})


if __name__ == "__main__":
    unittest.main()
