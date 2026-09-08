import copy
import unittest

from coverage_refine import summarize


class CoverageSummary(unittest.TestCase):
    def inputs(self):
        catalog = {
            "fixture": {
                "scores": {"n": 2, "m": 1},
                "graph": {"nodes": [{"id": 0}, {"id": 1}]},
                "shape": "A_",
            }
        }
        row = {
            "version": 1,
            "graph_id": "fixture",
            "original_trials": 4,
            "observed_failures": [],
            "risks": [
                {
                    "router": 0,
                    "shallow_choice_risk": True,
                    "avoidable_component_risk": False,
                },
                {
                    "router": 1,
                    "shallow_choice_risk": False,
                    "avoidable_component_risk": False,
                },
            ],
        }
        return row, catalog

    def test_reports_removed_flags_without_losing_denominators(self):
        row, catalog = self.inputs()
        summary = summarize([row], catalog)
        self.assertEqual(summary["original_trials"], 4)
        self.assertEqual(
            summary["excluding_witnesses"]["shallow_choice_risk"]["false_positive"], 1
        )
        self.assertEqual(
            summary["excluding_witnesses"]["avoidable_component_risk"]["true_negative"],
            1,
        )

    def test_rejects_incomplete_duplicate_and_missed_failure(self):
        row, catalog = self.inputs()
        with self.assertRaisesRegex(ValueError, "incomplete"):
            summarize([], catalog)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            summarize([row, row], catalog)
        missed = copy.deepcopy(row)
        missed["observed_failures"] = [[0, 0]]
        with self.assertRaisesRegex(ValueError, "missed rejection"):
            summarize([missed], catalog)


if __name__ == "__main__":
    unittest.main()
