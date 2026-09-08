import unittest

import demand_cross as demand
import edge_local as local
import routing_variance as variance


class Variance(unittest.TestCase):
    def test_frozen_split_and_features(self):
        old = set(demand.TRAIN + demand.TEST + local.TRAIN + local.TEST)
        self.assertFalse(old & set(variance.TRAIN + variance.TEST))
        self.assertFalse(set(variance.TRAIN) & set(variance.TEST))
        self.assertEqual(len(variance.FEATURES), 9)
        self.assertEqual(variance.FEATURES["variance_competition"], [5, 6, 7, 8])

    def test_only_expected_features(self):
        a = {
            "effective_flows_total": 16,
            "expected": {"peak_to_mean": 2},
            "edge_local": {"peak_root_hhi": 0.5},
            "routing_variance": {"peak_cv": 0.25, "competition_score": 3},
        }
        b = {
            "expected": {"peak_to_mean": 1},
            "edge_local": {"peak_root_hhi": 0.4},
            "routing_variance": {"peak_cv": 0, "competition_score": 0},
        }
        f = variance.features(a, b)
        a["actual"] = {"peak_utilization": 1000}
        b["actual"] = {"peak_utilization": 0}
        self.assertEqual(f, variance.features(a, b))
        self.assertEqual(f[5:7], [0.25, 0])
        self.assertEqual(f[8], 0)


if __name__ == "__main__":
    unittest.main()
