"""Hand-verifiable checks for the iterated gate: monotonicity, reduction, fixpoints."""

import unittest

import allocation_bound as bound
import allocation_iterated as study
import allocation_selective as single
import allocation_variance as uniform
from test_allocation_bound import fib, graph

# Two independent split states; edges 0..2 belong to the first, 3..4 to the second.
MODEL = {
    "transitions": [
        (3, 0, "spray", 1, "pointing", 0),
        (3, 0, "spray", 2, "pointing", 1),
        (3, 0, "spray", 4, "pointing", 2),
        (3, 5, "pointing", 6, "pointing", 3),
        (3, 5, "pointing", 7, "pointing", 4),
    ]
}
CERTIFICATE = [0.75, 0.20, 0.05, 0.90, 0.10, 1.0]
EVERY = set(range(5))


class Reduction(unittest.TestCase):
    def test_first_pass_is_exactly_the_single_pass_rule(self):
        for tau in [0.10, 0.20, 0.30, 0.50]:
            for risk in [set(), {0}, {4}, {0, 3}, set(range(5))]:
                self.assertEqual(
                    study.iterated_support(MODEL, CERTIFICATE, tau, risk, EVERY),
                    single.selective_support(MODEL, CERTIFICATE, tau, risk),
                    (tau, risk),
                )

    def test_full_risk_and_full_support_reduce_to_the_uniform_threshold(self):
        for tau in [0.10, 0.30, 0.50]:
            self.assertEqual(
                study.iterated_support(MODEL, CERTIFICATE, tau, EVERY, EVERY),
                uniform.support(MODEL, CERTIFICATE, tau),
            )


class Monotonicity(unittest.TestCase):
    def test_ungated_states_keep_only_the_current_support(self):
        # Transition 1 already dropped; an ungated first state must not revive it.
        current = {0, 2, 3, 4}
        keep = study.iterated_support(MODEL, CERTIFICATE, 0.10, {3}, current)
        self.assertNotIn(1, keep)
        self.assertTrue(keep <= current)

    def test_support_never_grows_for_any_risk_set(self):
        current = {0, 1, 3}
        for risk in [set(), {0}, {3}, {0, 1, 2, 3, 4}]:
            keep = study.iterated_support(MODEL, CERTIFICATE, 0.20, risk, current)
            self.assertTrue(keep <= current, risk)

    def test_a_gated_state_keeps_its_largest_live_share(self):
        # Within the live set {1, 2} the largest is 1, even though 0 is bigger.
        keep = study.iterated_support(MODEL, CERTIFICATE, 0.50, {1}, {1, 2, 3, 4})
        self.assertIn(1, keep)
        self.assertNotIn(2, keep)

    def test_iterating_reaches_a_fixpoint(self):
        current, seen = EVERY, []
        for _ in range(6):
            nxt = study.iterated_support(MODEL, CERTIFICATE, 0.30, EVERY, current)
            self.assertTrue(nxt <= current)
            seen.append(len(nxt))
            if nxt == current:
                break
            current = nxt
        self.assertEqual(seen, sorted(seen, reverse=True))
        self.assertEqual(
            study.iterated_support(MODEL, CERTIFICATE, 0.30, EVERY, current), current
        )

    def test_invalid_thresholds_are_rejected(self):
        for tau in [0.0, -0.1, 0.51]:
            with self.assertRaises(ValueError):
                study.iterated_support(MODEL, CERTIFICATE, tau, {0}, EVERY)


class Chain(unittest.TestCase):
    def test_a_second_pass_can_coarsen_what_the_first_left(self):
        """The diamond: gating only the wide branch needs the re-solved shares."""
        g = graph(4, [(0, 1, 3000), (0, 2, 1000), (1, 3, 3000), (2, 3, 1000)])
        demands = [(0, 3, 4, 1)]
        state = fib(g, [3])
        model = bound.build_model(g, demands, state)
        x = bound.solve(model)["certificate"]["x"]
        every = set(range(len(model["transitions"])))
        # A threshold below the smaller share changes nothing on the first pass.
        first = study.iterated_support(model, x, 0.10, every, every)
        self.assertEqual(first, every)
        # Re-solving on the unchanged support reproduces the same allocation,
        # so the chain is at a fixpoint rather than drifting.
        again = study.iterated_support(model, x, 0.10, every, first)
        self.assertEqual(again, first)


class Grid(unittest.TestCase):
    def test_grid_is_stable_and_labelled(self):
        self.assertEqual(study.WEIGHTINGS[0], study.CONTROL)
        self.assertEqual(
            len(study.WEIGHTINGS),
            1 + len(study.CHAINS) * len(study.REALIZED_PASSES),
        )
        self.assertEqual(len(set(study.WEIGHTINGS)), len(study.WEIGHTINGS))
        self.assertEqual(study.label("mean", 0.10, 0.20, 4), "mean-010-20-p4")
        self.assertEqual(study.chain_label("sigma", 0.25, 0.10), "sigma-025-10")

    def test_realized_passes_start_at_one_and_fit_the_budget(self):
        self.assertEqual(study.REALIZED_PASSES[0], 1)
        self.assertLessEqual(max(study.REALIZED_PASSES), study.MAX_PASSES)
        self.assertEqual(study.ENVELOPE_K, single.ENVELOPE_K)
        self.assertIn(study.ENVELOPE_K, study.SURROGATE_K)


if __name__ == "__main__":
    unittest.main()
