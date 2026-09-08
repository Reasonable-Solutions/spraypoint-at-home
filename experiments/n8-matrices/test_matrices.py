import copy
import unittest

import matrices as m


def case(t):
    flows = [
        {"src": a, "dst": b, "flow_id": i, "demand": 1}
        for i, (a, b) in enumerate(
            pair
            for pair in sorted(m.expected_pairs(t["hub"]))
            for _ in range(t["flow_count"])
        )
    ]
    scale = m.Fraction(8, len(flows))
    return {
        "endpoints": list(range(8)),
        "flows": flows,
        "demand_scale": {
            "numerator": scale.numerator,
            "denominator": scale.denominator,
        },
    }


class MatrixTests(unittest.TestCase):
    def test_complete_unique_matrix_panel(self):
        tasks = m.treatments()
        self.assertEqual(len(tasks), 36)
        self.assertEqual(sum(t["traffic"] == "all-pairs" for t in tasks), 4)
        self.assertEqual(
            {t["hub"] for t in tasks if t["traffic"] == "hub"}, set(range(8))
        )
        for t in tasks:
            m.validate_case(case(t), t)

    def test_pair_counts_and_demand(self):
        self.assertEqual(len(m.expected_pairs(None)), 56)
        for hub in range(8):
            self.assertEqual(len(m.expected_pairs(hub)), 14)
        for t in m.treatments():
            self.assertEqual(sum(m.gran.pair_demands(case(t)).values()), 8)

    def test_pair_demand_fixed_across_count(self):
        for offset in range(0, 36, 4):
            self.assertEqual(
                m.gran.pair_demands(case(m.treatments()[offset])),
                m.gran.pair_demands(case(m.treatments()[offset + 3])),
            )

    def test_wrong_hub_rejected(self):
        t = m.treatments()[4]
        with self.assertRaisesRegex(ValueError, "endpoint pairs"):
            m.validate_case(case(t), t | {"hub": 1})

    def test_missing_flow_rejected(self):
        t = m.treatments()[0]
        c = case(t)
        c["flows"].pop()
        with self.assertRaisesRegex(ValueError, "endpoint pairs"):
            m.validate_case(c, t)

    def test_unnormalized_demand_rejected(self):
        t = m.treatments()[0]
        c = case(t)
        c["demand_scale"] = {"numerator": 1, "denominator": 1}
        with self.assertRaisesRegex(ValueError, "demand changed"):
            m.validate_case(c, t)

    def test_validation_preserves_case(self):
        t = m.treatments()[0]
        c = case(t)
        before = copy.deepcopy(c)
        m.validate_case(c, t)
        self.assertEqual(c, before)


if __name__ == "__main__":
    unittest.main()
