import itertools
import unittest

import training_uncertainty as study


class TrainingUncertaintyTests(unittest.TestCase):
    def test_pure_training_evaluation_and_interaction(self):
        train = study.crossed([[0, 0], [2, 2]])
        test = study.crossed([[0, 2], [0, 2]])
        interaction = study.crossed([[0, 1], [1, 0]])
        self.assertEqual(train["training_axis_variance"], 1)
        self.assertEqual(train["evaluation_axis_variance"], 0)
        self.assertEqual(test["evaluation_axis_variance"], 1)
        self.assertEqual(test["training_axis_variance"], 0)
        self.assertEqual(interaction["interaction_variance"], 0.25)
        self.assertEqual(interaction["training_axis_variance"], 0)
        self.assertEqual(interaction["evaluation_axis_variance"], 0)

    def test_variance_identity_offsets_permutations_and_scaling(self):
        values = [[1, 3, 5], [4, 0, 7], [2, 9, 1]]
        original = study.crossed(values)
        changed = study.crossed(
            [[2 * x + 12 for x in reversed(r)] for r in reversed(values)]
        )
        for field in [
            "training_axis_variance",
            "evaluation_axis_variance",
            "interaction_variance",
            "total_variance",
        ]:
            self.assertAlmostEqual(changed[field], 4 * original[field])
        self.assertAlmostEqual(
            original["total_variance"],
            sum(
                original[k]
                for k in [
                    "training_axis_variance",
                    "evaluation_axis_variance",
                    "interaction_variance",
                ]
            ),
        )

    def test_all_schedules_disjoint_but_sizes_nested(self):
        seen = set()
        for role in ["training", "hash", "independent"]:
            for batch in range(
                study.TRAIN_BATCHES if role == "training" else study.EVAL_BATCHES
            ):
                seeds = study.schedule(role, batch)[0]["seeds"]
                self.assertEqual(len(seeds), len(set(seeds)))
                self.assertTrue(seen.isdisjoint(seeds))
                self.assertTrue(set(seeds).isdisjoint(range(7000000, 8002048)))
                seen.update(seeds)
                if role == "training":
                    self.assertEqual(len(seeds), 4096)
                    self.assertTrue(set(seeds[:256]) < set(seeds[:1024]) < set(seeds))
        self.assertEqual(len(seen), 40960)
        with self.assertRaises(ValueError):
            study.schedule("training", 8)

    def test_predictions_only_use_supplied_prefix(self):
        header = {
            "demand_scale": {"numerator": 1, "denominator": 1},
            "edges": [{"capacity": 1, "mean": 0.5}],
        }
        rows = [{"mode": "independent", "loads": [v]} for v in [0] * 4 + [1] * 4]
        short = study.calibration.predict(header, rows[:4])
        long = study.calibration.predict(header, rows)
        self.assertEqual(
            short["models"]["joint"]["quantiles"]["19/20"]["threshold"], [0, 1]
        )
        self.assertEqual(
            long["models"]["joint"]["quantiles"]["19/20"]["threshold"], [1, 1]
        )
        self.assertEqual(short["training_samples"], 4)

    def test_crossed_summary_and_missing_scores(self):
        rows = []
        for size, train, test, mode in itertools.product(
            study.SIZES, range(8), range(4), ["hash", "independent"]
        ):
            model = {
                "normalized_wasserstein": 0,
                "quantiles": {
                    str(q): {
                        "observed_minus_predicted": train * 0.001 + test * 0.002,
                        "normalized_pinball_loss": 1,
                        "threshold": [1, 1],
                        "predicted_exceedance": 0,
                    }
                    for q in study.calibration.QUANTILES
                },
            }
            rows.append(
                {
                    "size": size,
                    "training_batch": train,
                    "evaluation_batch": test,
                    "mode": mode,
                    "score": {"models": {"joint": model, "product": model}},
                }
            )
        summary = study.summarize_case(rows)
        variance = summary["hash"]["256"]["joint"]["quantiles"]["19/20"][
            "signed_tail_error"
        ]
        self.assertAlmostEqual(variance["training_axis_variance"], 5.25e-6)
        self.assertAlmostEqual(variance["evaluation_axis_variance"], 5e-6)
        self.assertAlmostEqual(variance["interaction_variance"], 0)
        self.assertEqual(summary, study.summarize_case(list(reversed(rows))))
        with self.assertRaises(ValueError):
            study.summarize_case(rows[:-1])
        with self.assertRaises(ValueError):
            study.summarize_case(rows + rows[:1])

    def test_invalid_or_constant_matrix(self):
        for values in [[], [[]], [[1], [1, 2]], [[float("nan")]]]:
            with self.assertRaises(ValueError):
                study.crossed(values)
        self.assertEqual(study.crossed([[2] * 4] * 8)["total_variance"], 0)


if __name__ == "__main__":
    unittest.main()
