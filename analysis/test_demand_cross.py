import unittest

from demand_cross import TEST, TRAIN, evaluation, fit, predict, solve


class DemandCross(unittest.TestCase):
    def test_disjoint_assignments(self):
        self.assertFalse(set(TRAIN) & set(TEST))

    def test_solver_and_linear_recovery(self):
        self.assertEqual(solve([[2, 0], [0, 4]], [6, 8]), [3, 2])
        rows = [
            {"graph": "a", "features": [x], "target": 2 + 3 * x} for x in [0, 1, 2, 3]
        ]
        model = fit(rows, 1)
        self.assertAlmostEqual(predict(model, [4]), 14, places=4)

    def test_fit_graph_balanced_and_training_only(self):
        rows = [{"graph": "a", "features": [0], "target": 1}] * 10 + [
            {"graph": "b", "features": [0], "target": 3}
        ]
        model = fit(rows, 0)
        self.assertAlmostEqual(predict(model, [999]), 2)
        self.assertEqual(model["means"], [])
        self.assertIsNone(evaluation([])["absolute_log_error"])


if __name__ == "__main__":
    unittest.main()
