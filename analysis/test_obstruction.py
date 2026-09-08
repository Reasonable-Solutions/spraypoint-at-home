import copy
import unittest

from obstruction import summarize


class PopulationSummary(unittest.TestCase):
    def inputs(self):
        trial = {
            "seed": 0,
            "error": None,
            "forwarding_digest": "fib",
            "rejected_ring": None,
            "slack": [
                {
                    "destination": 0,
                    "inner_candidates": 1,
                    "residual_requiring_attachment": 3,
                    "inner_outer_balance": -2,
                    "inner_nonempty_margin": 0,
                    "waypoint_choice_slack": {"1": -1},
                }
            ],
        }
        audits = [
            {
                "graph_id": "fixture",
                "risks": [
                    {"residual_disconnected": False, "shallow_choice_risk": False}
                ],
                "trials": [trial],
            }
        ]
        catalog = {"fixture": {"scores": {"n": 4, "m": 3, "degrees": {"1": 2, "2": 2}}}}
        baseline = {
            ("fixture", 0): {
                "status": "success",
                "forwarding_digest": "fib",
                "unsupported_reason": "",
            }
        }
        return audits, catalog, baseline

    def test_negative_balance_does_not_become_a_rejection(self):
        result = summarize(*self.inputs())
        self.assertEqual(result["supported_trials"], 1)
        self.assertEqual(result["slack"]["negative_balance_not_rejected"], 1)
        self.assertEqual(result["slack"]["shortened_parent_not_rejected"], 1)

    def test_mismatch_and_incomplete_coverage_are_rejected(self):
        audits, catalog, baseline = self.inputs()
        wrong = copy.deepcopy(baseline)
        wrong[("fixture", 0)]["forwarding_digest"] = "different"
        with self.assertRaisesRegex(ValueError, "mismatch"):
            summarize(audits, catalog, wrong)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            summarize([], catalog, baseline)


if __name__ == "__main__":
    unittest.main()
