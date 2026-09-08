"""Hand-verifiable checks for threshold coarsening, restricted solves and the surrogate."""

import math
import unittest
from fractions import Fraction

import allocation_bound as bound
import allocation_variance as study
import allocation_weights as weights
from check_ensemble_reference import paths
from test_allocation_bound import fib, graph

MODEL = {
    "transitions": [
        (3, 0, "spray", 1, "pointing", 0),
        (3, 0, "spray", 2, "pointing", 1),
        (3, 0, "spray", 4, "pointing", 2),
        (3, 5, "pointing", 1, "pointing", 3),
    ]
}
# Shares at state (3,0,"spray") are 0.75, 0.20, 0.05; state (3,5,...) is empty.
CERTIFICATE = [0.75, 0.20, 0.05, 0.0, 1.0]


def moments(state, g, demands):
    """Independent per-edge expected load and variance, straight from the paths.

    Each flow of a pair traverses a loop-free path set once, so the traversal
    indicator has variance q(1-q) and pair contributions add d^2 q(1-q).
    """
    capacity = {e["id"]: e["capacity"] for e in g["edges"]}
    share = {}
    for src, dst, num, den in demands:
        for path, probability in paths(state, src, "spray", dst):
            for edge in path:
                share.setdefault((src, dst), {})
                share[src, dst][edge] = share[src, dst].get(edge, 0) + probability
    mean, variance = {}, {}
    for src, dst, num, den in demands:
        demand = Fraction(num, den)
        for edge, q in share[src, dst].items():
            c = capacity[edge[0]]
            mean[edge] = mean.get(edge, Fraction(0)) + demand * q / c
            variance[edge] = (
                variance.get(edge, Fraction(0)) + demand**2 * q * (1 - q) / c**2
            )
    return mean, variance


class Support(unittest.TestCase):
    def test_threshold_drops_only_small_shares(self):
        self.assertEqual(study.support(MODEL, CERTIFICATE, 0.04), {0, 1, 2})
        self.assertEqual(study.support(MODEL, CERTIFICATE, 0.10), {0, 1})
        self.assertEqual(study.support(MODEL, CERTIFICATE, 0.20), {0, 1})
        self.assertEqual(study.support(MODEL, CERTIFICATE, 0.25), {0})
        self.assertEqual(study.support(MODEL, CERTIFICATE, 0.50), {0})

    def test_empty_states_are_untouched_and_the_largest_always_survives(self):
        # The empty state (3,5,"pointing") never contributes a kept transition.
        for tau in [0.10, 0.30, 0.50]:
            self.assertNotIn(3, study.support(MODEL, CERTIFICATE, tau))
        # A state whose every share is below tau still keeps its largest.
        flat = {"transitions": MODEL["transitions"][:3]}
        self.assertEqual(study.support(flat, [0.4, 0.35, 0.25, 1.0], 0.5), {0})

    def test_invalid_thresholds_are_rejected(self):
        for tau in [0.0, -0.1, 0.51, 1.0]:
            with self.assertRaises(ValueError):
                study.support(MODEL, CERTIFICATE, tau)

    def test_coarsened_zeroes_dropped_transitions_and_keeps_the_peak(self):
        x = study.coarsened(MODEL, CERTIFICATE, {0, 1})
        self.assertEqual(x, [0.75, 0.20, 0.0, 0.0, 1.0])
        self.assertEqual(len(x), len(CERTIFICATE))


class Restriction(unittest.TestCase):
    def test_restricted_and_lift_round_trip(self):
        keep = {0, 2}
        sub = study.restricted(MODEL, keep)
        self.assertEqual(sub["transitions"], [MODEL["transitions"][i] for i in [0, 2]])
        lifted = study.lift(MODEL, sub, [9.0, 7.0, 5.0])
        self.assertEqual(lifted, [9.0, 0.0, 7.0, 0.0, 5.0])

    def test_restriction_cannot_improve_the_optimum(self):
        # Two parallel branches; dropping the thin one must cost expected peak.
        g = graph(4, [(0, 1, 3000), (0, 2, 1000), (1, 3, 3000), (2, 3, 1000)])
        demands = [(0, 3, 4, 1)]
        state = fib(g, [3])
        model = bound.build_model(g, demands, state)
        full = bound.solve(model)
        self.assertAlmostEqual(full["checks"]["primal_utilization"], 0.001)
        keep = study.support(model, full["certificate"]["x"], 0.30)
        sub = study.restricted(model, keep)
        self.assertLess(len(sub["transitions"]), len(model["transitions"]))
        coarse = bound.solve(sub)
        # All four demand units now ride the 3000-capacity branch.
        self.assertAlmostEqual(coarse["checks"]["primal_utilization"], 4 / 3000)
        self.assertGreater(
            coarse["checks"]["primal_utilization"],
            full["checks"]["primal_utilization"],
        )
        self.assertLessEqual(
            max(coarse["checks"]["residuals"].values()), bound.CHECK_TOL
        )


class Mechanism(unittest.TestCase):
    """Coarsening must lower variance and raise the expected peak on a hand case."""

    def setUp(self):
        self.g = graph(4, [(0, 1, 3000), (0, 2, 1000), (1, 3, 3000), (2, 3, 1000)])
        self.demands = [(0, 3, 4, 1)]
        self.state = fib(self.g, [3])
        for router in self.state["routers"].values():
            for hops in router["groups"].values():
                for h in hops:
                    h["interface"] = 0
            router["ingress"] = {}
        self.model = bound.build_model(self.g, self.demands, self.state)
        self.x = bound.solve(self.model)["certificate"]["x"]

    def install(self, x):
        return weights.reweight(self.state, self.model, x, 16)[0]

    def test_flat_optimum_splits_three_to_one(self):
        installed = self.install(self.x)
        hops = installed["routers"]["0"]["groups"]["0"]
        self.assertEqual(sorted(h["weight"] for h in hops), [4, 12])
        mean, variance = moments(installed, self.g, self.demands)
        self.assertAlmostEqual(float(max(mean.values())), 0.001)
        # q = 3/4 on the wide branch: 16 * (3/16) / 3000^2.
        self.assertAlmostEqual(float(variance[0, 0, 1]), 16 * (0.75 * 0.25) / 3000**2)

    def test_coarsening_trades_expected_peak_for_variance(self):
        flat_mean, flat_variance = moments(self.install(self.x), self.g, self.demands)
        keep = study.support(self.model, self.x, 0.30)
        coarse = self.install(study.coarsened(self.model, self.x, keep))
        mean, variance = moments(coarse, self.g, self.demands)
        self.assertGreater(max(mean.values()), max(flat_mean.values()))
        self.assertLess(
            math.fsum(map(float, variance.values())),
            math.fsum(map(float, flat_variance.values())),
        )
        # A minimum weight of one keeps the dropped nexthop present, not removed.
        hops = coarse["routers"]["0"]["groups"]["0"]
        self.assertEqual(len(hops), 2)
        self.assertEqual(sorted(h["weight"] for h in hops), [1, 15])


class Reporting(unittest.TestCase):
    def test_group_profile_counts_effective_nexthops(self):
        def override(weights_by_group):
            return {
                "routers": {
                    "0": {
                        "groups": {
                            str(i): [
                                {"neighbor": j, "link": j, "weight": w}
                                for j, w in enumerate(ws)
                            ]
                            for i, ws in enumerate(weights_by_group)
                        }
                    }
                }
            }

        profile = study.group_profile(override([[1, 1]]))
        self.assertEqual(profile["multi_nexthop_groups"], 1)
        self.assertEqual(profile["effectively_split_groups"], 1)
        self.assertAlmostEqual(profile["mean_effective_nexthops"], 2.0)
        # A near-deterministic group is present but not effectively split.
        profile = study.group_profile(override([[65535, 1]]))
        self.assertEqual(profile["multi_nexthop_groups"], 1)
        self.assertEqual(profile["effectively_split_groups"], 0)
        self.assertLess(profile["mean_effective_nexthops"], 1.01)
        # Single-nexthop groups are not split states at all.
        self.assertEqual(
            study.group_profile(override([[7]]))["multi_nexthop_groups"], 0
        )

    def test_surrogate_is_the_one_sigma_envelope(self):
        header = {
            "edges": [{"mean": 1.0, "variance": 0.0}, {"mean": 0.8, "variance": 0.25}]
        }
        self.assertAlmostEqual(study.surrogate(header, 0.0), 1.0)
        # At k = 0.3 the deterministic edge still leads: 0.8 + 0.15 < 1.0.
        self.assertAlmostEqual(study.surrogate(header, 0.3), 1.0)
        # At k = 1 the noisier, lighter edge takes over: 0.8 + 0.5.
        self.assertAlmostEqual(study.surrogate(header, 1.0), 1.3)

    def test_weighting_grid_is_stable_and_labelled(self):
        self.assertEqual(study.WEIGHTINGS[0], study.CONTROL)
        self.assertEqual(
            len(study.WEIGHTINGS), 1 + len(study.TAUS) * len(study.FAMILIES)
        )
        self.assertEqual(len(set(study.WEIGHTINGS)), len(study.WEIGHTINGS))
        self.assertEqual(study.label("keep", 0.05), "keep-05")
        self.assertEqual(study.label("resolve", 0.5), "resolve-50")


if __name__ == "__main__":
    unittest.main()
