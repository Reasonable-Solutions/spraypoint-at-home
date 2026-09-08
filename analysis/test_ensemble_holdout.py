import unittest

from ensemble_holdout import prediction, sign, specs, summary


class HoldoutAnalysis(unittest.TestCase):
    def test_selection_fixed_before_outcomes(self):
        self.assertEqual(len(specs()), 6)
        self.assertEqual({s["seed"] for s in specs()}, {104729, 130363})
        self.assertEqual({s["n"] for s in specs()}, {16, 32, 64})

    def test_prediction_not_identity(self):
        v = prediction(
            {
                "actual_peak_ratio": 1.4,
                "expected_peak_ratio": 0.7,
                "capacity_cost_ratio": 1.6,
            }
        )
        self.assertEqual(v["sign_agreement"], 0)
        self.assertEqual(v["expected_spray_win"], 1)
        self.assertGreater(v["absolute_log_error"], v["cost_only_absolute_log_error"])
        self.assertEqual(sign(1), 0)

    def test_graph_balance_and_unsupported(self):
        def value(actual):
            return {
                "capacity_cost_ratio": 2,
                "concentration_ratio": 0.5,
                "expected_peak_ratio": 1,
                "actual_peak_ratio": actual,
                "realization_factor": actual,
                "spray_actual_over_expected_peak": actual,
                "baseline_actual_over_expected_peak": 1,
            }

        r = summary([("a", value(2)), ("a", value(2)), ("b", value(0.5)), ("c", None)])
        self.assertEqual(r["requested_graphs"], 3)
        self.assertEqual(r["supported_graphs"], 2)
        self.assertEqual(r["measured_spray_win"], 0.5)
        self.assertEqual(r["actual_peak_ratio"], 1.25)
        self.assertIsNone(summary([("c", None)])["absolute_log_error"])


if __name__ == "__main__":
    unittest.main()
