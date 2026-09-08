import copy
import unittest
import tempfile
from fractions import Fraction
from pathlib import Path

import maximum_calibration as study
import maximum_holdout as campaign


def fixture():
    header = {
        "demand_scale": {"numerator": 1, "denominator": 1},
        "edges": [{"capacity": 1, "mean": 0.5}] * 2,
    }
    training = [
        {"mode": "independent", "loads": [0, 0]},
        {"mode": "independent", "loads": [1, 1]},
    ]
    return header, training


class MaximumCalibrationTests(unittest.TestCase):
    def test_split_is_disjoint_and_prediction_manifest_detects_mutation(self):
        training = set(campaign.TRAINING[0]["seeds"])
        self.assertEqual(len(training), 1024)
        for schedule in campaign.EVALUATION:
            self.assertEqual(len(set(schedule["seeds"])), 2048)
            self.assertTrue(training.isdisjoint(schedule["seeds"]))
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            campaign.write(directory / "plan.json", {"version": 1})
            campaign.write(directory / "prediction.json", {"threshold": 2})
            campaign.write(
                directory / "prediction-freeze.json",
                {
                    "plan_sha256": campaign.base.sha(directory / "plan.json"),
                    "artifacts": {
                        "prediction.json": campaign.base.sha(
                            directory / "prediction.json"
                        )
                    },
                },
            )
            campaign.verify_freeze(directory)
            (directory / "prediction.json").write_text('{"threshold":3}\n')
            with self.assertRaisesRegex(ValueError, "frozen prediction"):
                campaign.verify_freeze(directory)

    def test_unsupported_construction_is_reported_without_evaluation(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            (directory / "predictions").mkdir()
            campaign.write(
                directory / "predictions/case.json.gz",
                {"header": {"error": {"Unsupported": "fixture"}}, "prediction": None},
            )
            self.assertEqual(
                campaign.score(directory, "case"),
                {"error": {"Unsupported": "fixture"}, "modes": {}},
            )

    def test_prediction_is_frozen_and_test_outliers_extend_support(self):
        h, rows = fixture()
        p = study.predict(h, rows)
        frozen = copy.deepcopy(p)
        score = study.evaluate(p, [Fraction(2)] * 10)
        self.assertEqual(p, frozen)
        self.assertEqual(score["models"]["joint"]["normalized_wasserstein"], 3)
        self.assertEqual(score["models"]["product"]["normalized_wasserstein"], 2.5)
        self.assertEqual(
            score["models"]["joint"]["quantiles"]["19/20"]["observed_exceedance"], 1
        )

    def test_identical_joint_distribution_and_discrete_tails(self):
        p = study.predict(*fixture())
        r = study.evaluate(p, [Fraction(0), Fraction(1)] * 10)
        self.assertEqual(r["models"]["joint"]["normalized_wasserstein"], 0)
        self.assertEqual(r["models"]["joint"]["kolmogorov_distance"], 0)
        tail = r["models"]["joint"]["quantiles"]["19/20"]
        self.assertEqual(tail["predicted_exceedance"], 0)
        self.assertEqual(tail["observed_exceedance"], 0)
        self.assertAlmostEqual(tail["normalized_pinball_loss"], 0.05)

    def test_interval_boundaries_and_replay(self):
        self.assertEqual(study.interval(0, 2048)[0], 0)
        self.assertGreater(study.interval(0, 2048)[1], 0)
        self.assertEqual(study.interval(2048, 2048)[1], 1)
        p = study.predict(*fixture())
        a = study.evaluate(p, [Fraction(0), Fraction(1), Fraction(2)])
        self.assertEqual(a, study.evaluate(p, [Fraction(2), Fraction(0), Fraction(1)]))

    def test_training_source_and_input_validation(self):
        h, rows = fixture()
        rows[0]["mode"] = "hash"
        with self.assertRaisesRegex(ValueError, "reference"):
            study.predict(h, rows)
        with self.assertRaises(ValueError):
            study.evaluate(study.predict(*fixture()), [])


if __name__ == "__main__":
    unittest.main()
