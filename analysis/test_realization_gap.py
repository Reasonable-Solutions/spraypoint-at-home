import gzip
import math
import unittest

import realization_gap as study


class RealizationGap(unittest.TestCase):
    def test_shape_and_exact_maximum_decomposition(self):
        edges = [
            {
                "link": i,
                "from": 0,
                "to": i + 1,
                "capacity": 1,
                "mean": 2.0,
                "variance": 4.0,
            }
            for i in range(2)
        ]
        header = {"edges": edges, "demand_scale": {"numerator": 1, "denominator": 1}}
        samples = [{"loads": [4, 0]}, {"loads": [0, 4]}]
        shape = study.shape(edges)
        self.assertEqual(shape["gaps"], {"2": 0.0, "4": None, "8": None})
        self.assertAlmostEqual(shape["near"][0]["entropy"], math.log(2))
        result, peaks = study.summarize(header, samples, shape)
        self.assertEqual(peaks, [4.0, 4.0])
        self.assertEqual(
            result["decomposition"],
            {"total": 1.0, "mean_profile_shift": 0.0, "maximum_taking": 1.0},
        )
        self.assertEqual(result["covariance"], [[8.0, -8.0], [-8.0, 8.0]])
        self.assertEqual(result["winner_counts"], {0: 1, 1: 1})

    def test_capacity_ties_and_zero_variance(self):
        edges = [
            {
                "link": i,
                "from": 0,
                "to": i + 1,
                "capacity": i + 1,
                "mean": 2.0,
                "variance": 0.0,
            }
            for i in range(2)
        ]
        header = {"edges": edges, "demand_scale": {"numerator": 1, "denominator": 1}}
        result, _ = study.summarize(header, [{"loads": [2, 4]}] * 3, study.shape(edges))
        self.assertEqual(result["tie_set_counts"], [{"edges": [0, 1], "count": 3}])
        self.assertEqual(result["winner_entropy"], 0.0)
        self.assertEqual(result["decomposition"]["total"], 0.0)
        self.assertTrue(
            all(not e["zero_variance_mismatch"] for e in result["edge_statistics"])
        )

    def test_frozen_schedule_and_deterministic_compression(self):
        self.assertEqual(len(study.GRAPHS), 4)
        self.assertEqual([len(s["seeds"]) for s in study.SAMPLING], [512, 512])
        self.assertEqual(study.SAMPLING[0]["seeds"][0], 2000000)
        raw = b'{"integer":18446744073709551617}\n'
        self.assertEqual(gzip.compress(raw, mtime=0), gzip.compress(raw, mtime=0))
        self.assertEqual(gzip.decompress(gzip.compress(raw, mtime=0)), raw)


if __name__ == "__main__":
    unittest.main()
