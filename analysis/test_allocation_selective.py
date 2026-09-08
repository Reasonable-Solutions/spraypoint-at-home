"""Hand-verifiable checks for risk sets, state gating and the uniform reduction."""

import unittest

import allocation_bound as bound
import allocation_selective as study
import allocation_variance as uniform
from test_allocation_bound import fib, graph

# Three parallel branches out of one state, plus an unrelated second state.
MODEL = {
    "transitions": [
        (3, 0, "spray", 1, "pointing", 0),
        (3, 0, "spray", 2, "pointing", 1),
        (3, 0, "spray", 4, "pointing", 2),
        (3, 5, "pointing", 6, "pointing", 3),
        (3, 5, "pointing", 7, "pointing", 4),
    ]
}
# State (3,0,spray) splits 0.75/0.20/0.05; state (3,5,pointing) splits 0.9/0.1.
CERTIFICATE = [0.75, 0.20, 0.05, 0.90, 0.10, 1.0]


def edges(*pairs):
    return [{"mean": m, "variance": v} for m, v in pairs]


class RiskSet(unittest.TestCase):
    def test_mean_gate_reads_expected_load_only(self):
        e = edges((1.0, 0.0), (0.8, 4.0), (0.5, 0.0))
        self.assertEqual(study.risk_set(e, "mean", 0.00), {0})
        self.assertEqual(study.risk_set(e, "mean", 0.20), {0, 1})
        self.assertEqual(study.risk_set(e, "mean", 0.50), {0, 1, 2})

    def test_sigma_gate_admits_light_noisy_edges(self):
        # Envelope scores at k=1.5: 1.0, 0.8 + 1.5*2 = 3.8, 0.5.
        e = edges((1.0, 0.0), (0.8, 4.0), (0.5, 0.0))
        self.assertEqual(study.risk_set(e, "sigma", 0.00), {1})
        self.assertEqual(study.risk_set(e, "sigma", 0.50), {1})
        self.assertEqual(study.risk_set(e, "sigma", 0.80), {0, 1})
        # The gate the mean misses: edge 1 is lighter but sets the envelope.
        self.assertNotIn(1, study.risk_set(e, "mean", 0.00))

    def test_full_margin_admits_every_edge(self):
        e = edges((1.0, 0.0), (0.8, 4.0), (0.5, 1.0))
        for gate in study.GATES:
            self.assertEqual(study.risk_set(e, gate, 1.00), {0, 1, 2})

    def test_invalid_gate_and_margin_are_rejected(self):
        e = edges((1.0, 0.0))
        with self.assertRaises(ValueError):
            study.risk_set(e, "median", 0.1)
        for margin in [-0.01, 1.01]:
            with self.assertRaises(ValueError):
                study.risk_set(e, "mean", margin)
        with self.assertRaises(ValueError):
            study.risk_set(edges((0.0, 0.0)), "mean", 0.1)


class Gating(unittest.TestCase):
    def test_only_states_touching_a_risk_edge_are_coarsened(self):
        # Risk edge 0 belongs to the first state; the second state is untouched.
        keep = study.selective_support(MODEL, CERTIFICATE, 0.10, {0})
        self.assertEqual(keep, {0, 1, 3, 4})
        # Risk edge 4 belongs to the second state only.
        keep = study.selective_support(MODEL, CERTIFICATE, 0.20, {4})
        self.assertEqual(keep, {0, 1, 2, 3})

    def test_full_risk_set_reduces_to_the_uniform_threshold(self):
        every = set(range(5))
        for tau in [0.10, 0.20, 0.30, 0.50]:
            self.assertEqual(
                study.selective_support(MODEL, CERTIFICATE, tau, every),
                uniform.support(MODEL, CERTIFICATE, tau),
            )

    def test_empty_risk_set_keeps_the_whole_support(self):
        keep = study.selective_support(MODEL, CERTIFICATE, 0.50, set())
        self.assertEqual(keep, {0, 1, 2, 3, 4})

    def test_gated_state_always_retains_its_largest_share(self):
        # tau above every share in the first state still keeps transition 0.
        keep = study.selective_support(MODEL, CERTIFICATE, 0.50, {0, 1, 2})
        self.assertIn(0, keep)
        self.assertEqual(keep & {0, 1, 2}, {0})

    def test_invalid_thresholds_are_rejected(self):
        for tau in [0.0, -0.1, 0.51]:
            with self.assertRaises(ValueError):
                study.selective_support(MODEL, CERTIFICATE, tau, {0})


class Reduction(unittest.TestCase):
    def test_gating_never_costs_more_expected_peak_than_uniform(self):
        """On a diamond, gating the harmless branch leaves the optimum intact."""
        g = graph(4, [(0, 1, 3000), (0, 2, 1000), (1, 3, 3000), (2, 3, 1000)])
        demands = [(0, 3, 4, 1)]
        state = fib(g, [3])
        model = bound.build_model(g, demands, state)
        x = bound.solve(model)["certificate"]["x"]
        full = study.selective_support(model, x, 0.30, set(range(len(model["edges"]))))
        none = study.selective_support(model, x, 0.30, set())
        self.assertEqual(none, set(range(len(model["transitions"]))))
        self.assertLess(len(full), len(none))
        uniform_peak = bound.solve(uniform.restricted(model, full))["checks"][
            "primal_utilization"
        ]
        ungated_peak = bound.solve(uniform.restricted(model, none))["checks"][
            "primal_utilization"
        ]
        self.assertAlmostEqual(ungated_peak, 0.001)
        self.assertAlmostEqual(uniform_peak, 4 / 3000)
        self.assertGreater(uniform_peak, ungated_peak)


class Grid(unittest.TestCase):
    def test_weighting_grid_is_stable_and_labelled(self):
        self.assertEqual(study.WEIGHTINGS[0], study.CONTROL)
        self.assertEqual(
            len(study.WEIGHTINGS),
            1 + len(study.GATES) * len(study.MARGINS) * len(study.TAUS),
        )
        self.assertEqual(len(set(study.WEIGHTINGS)), len(study.WEIGHTINGS))
        self.assertEqual(study.label("mean", 0.0, 0.1), "mean-000-10")
        self.assertEqual(study.label("sigma", 1.0, 0.3), "sigma-100-30")

    def test_envelope_k_matches_the_variance_study(self):
        self.assertIn(study.ENVELOPE_K, uniform.SURROGATE_K)
        self.assertIn(study.UNIFORM_MARGIN, study.MARGINS)


if __name__ == "__main__":
    unittest.main()
