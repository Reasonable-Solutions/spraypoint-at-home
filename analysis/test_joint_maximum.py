import itertools
import random
import unittest
from collections import Counter
from fractions import Fraction

import joint_maximum as study


class JointMaximumTests(unittest.TestCase):
    def test_positive_and_negative_dependence(self):
        positive = study.summarize(study.distributions([[0, 0], [1, 1]]))
        negative = study.summarize(study.distributions([[0, 1], [1, 0]]))
        self.assertEqual(positive["product_mean"], 0.75)
        self.assertEqual(positive["joint_mean"], 0.5)
        self.assertEqual(negative["product_mean"], 0.75)
        self.assertEqual(negative["joint_mean"], 1)
        self.assertEqual(positive["wasserstein_1"], 0.25)
        self.assertEqual(negative["kolmogorov_distance"], 0.25)

    def test_cartesian_independence_and_degenerate_cases(self):
        for rows in [
            list(itertools.product([0, 1], repeat=3)),
            [[7, 7]] * 3,
            [[0, 2], [1, 2]],
            [[0], [4], [2]],
            [[0, 0]],
        ]:
            summary = study.summarize(study.distributions(rows))
            self.assertEqual(summary["wasserstein_1"], 0)
            self.assertEqual(summary["kolmogorov_distance"], 0)

    def test_exact_product_against_cartesian_enumeration(self):
        rng = random.Random(7319)
        for n, edges in itertools.product(range(2, 5), range(1, 5)):
            rows = [
                [Fraction(rng.randrange(8), rng.randrange(1, 4)) for _ in range(edges)]
                for _ in range(n)
            ]
            exhaustive = Counter(max(v) for v in itertools.product(*zip(*rows)))
            for value, joint, product in study.distributions(rows):
                self.assertEqual(
                    product,
                    Fraction(
                        sum(c for v, c in exhaustive.items() if v <= value), n**edges
                    ),
                )
                self.assertEqual(joint, Fraction(sum(max(r) <= value for r in rows), n))

    def test_permutations_preserve_marginals_not_joint_law(self):
        a = study.distributions([[0, 0], [1, 1]])
        b = study.distributions([[0, 1], [1, 0]])
        self.assertEqual([(x, p) for x, _, p in a], [(x, p) for x, _, p in b])
        rows = [[2, 3, 0], [1, 0, 4], [7, 1, 1]]
        self.assertEqual(
            study.distributions(rows),
            study.distributions([list(reversed(r)) for r in reversed(rows)]),
        )

    def test_atoms_and_strict_exceedance(self):
        summary = study.summarize(study.distributions([[0, 0], [1, 1]]))
        tail = summary["exceedance_at_product_quantile"]["19/20"]
        self.assertEqual(
            tail,
            {
                "threshold": 1.0,
                "joint_exceedance": 0.0,
                "product_exceedance": 0.0,
                "joint_minus_product": 0.0,
            },
        )

    def test_rational_capacities_scale_and_subset_capture(self):
        header = {
            "edges": [
                {"link": 0, "from": 0, "to": 1, "capacity": 2, "mean": 1},
                {"link": 1, "from": 1, "to": 2, "capacity": 3, "mean": 0.5},
            ],
            "demand_scale": {"numerator": 2, "denominator": 7},
        }
        samples = [{"loads": [2, 0]}, {"loads": [0, 3]}]
        result = study.analyze(header, samples)
        self.assertEqual(
            result["subsets"]["top1"]["full_maximum_captured_fraction"], 0.5
        )
        self.assertEqual(result["subsets"]["all"]["joint_mean"], 2 / 7)
        self.assertEqual(result["subsets"]["all"]["product_mean"], 3 / 14)
        self.assertEqual(result["all_edge_cdf"], [[0, 1, 0, 0.25], [2, 7, 1, 1]])
        self.assertEqual(study.analyze(header, samples), result)

    def test_invalid_observations(self):
        for rows in [[], [[]], [[1], [1, 2]], [[-1]], [[0.1]]]:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                study.distributions(rows)


if __name__ == "__main__":
    unittest.main()
