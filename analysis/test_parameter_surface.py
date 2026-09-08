import unittest

from parameter_surface import METRICS, baseline_key, graph_balanced, paired_metrics


def metrics(value):
    return dict.fromkeys(METRICS, value)


class SurfaceSemantics(unittest.TestCase):
    def test_graph_balancing_and_unsupported_denominators(self):
        result = graph_balanced(
            [("a", metrics(2)), ("a", metrics(4)), ("a", None), ("b", metrics(9))]
        )
        self.assertEqual(
            result["utilization_ratio"], 6
        )  # (mean(2,4)+9)/2, not mean(2,4,9)
        self.assertAlmostEqual(result["support_rate"], (2 / 3 + 1) / 2)
        self.assertEqual(result["requested_cases"], 4)
        self.assertEqual(result["supported_cases"], 3)

    def test_unsupported_is_null_performance_not_zero(self):
        result = graph_balanced([("a", None)])
        self.assertEqual(result["support_rate"], 0)
        self.assertEqual(result["supported_graphs"], 0)
        self.assertIsNone(result["utilization_ratio"])

    def test_baseline_join_ignores_dummy_parameters(self):
        row = {
            "graph_id": "g",
            "seed": 42,
            "p": 7,
            "h": 6,
            "ell": 2,
            "traffic": "hub",
            "flow_ids": 16,
        }
        self.assertEqual(
            baseline_key(row, "spf_ecmp"), ("g", "spf_ecmp", 42, 1, 1, 0, "hub", 16)
        )

    def test_mismatched_demand_is_not_comparable(self):
        with self.assertRaisesRegex(ValueError, "demand mismatch"):
            paired_metrics(
                {"reachable_demand": 3}, {"status": "success", "reachable_demand": 2}
            )


if __name__ == "__main__":
    unittest.main()
