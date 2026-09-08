import unittest

import demand_cross as d
import edge_local as e


class EdgeLocal(unittest.TestCase):
    def test_fresh_split_and_predeclared_features(self):
        self.assertFalse(set(e.TRAIN + e.TEST) & set(d.TRAIN + d.TEST))
        self.assertFalse(set(e.TRAIN) & set(e.TEST))
        self.assertEqual(e.FEATURES["edge_local"], [3, 4])
        self.assertEqual(e.FEATURES["global_plus_local"], list(range(5)))

    def test_features_do_not_consume_actual_outcomes(self):
        a = {
            "effective_flows_total": 16,
            "expected": {"peak_to_mean": 2},
            "edge_local": {"peak_root_hhi": 0.5},
        }
        b = {"expected": {"peak_to_mean": 3}, "edge_local": {"peak_root_hhi": 0.25}}
        f = e.features(a, b)
        a["actual"] = {"peak_utilization": 999}
        b["actual"] = {"peak_utilization": 0.0001}
        self.assertEqual(e.features(a, b), f)
        self.assertEqual(f[0], 0.25)
        self.assertEqual(f[3:], [0.5, 0.25])


if __name__ == "__main__":
    unittest.main()
