"""Hand-verifiable reweighting checks: quantization, group splitting, LP fidelity."""

import unittest
from fractions import Fraction

import allocation_bound as bound
import allocation_weights as study
from check_ensemble_reference import paths
from test_allocation_bound import fib, graph


def expected_peak(g, demands, state):
    """Exact expected directional utilization under independent weighted choices."""
    capacity = {e["id"]: e["capacity"] for e in g["edges"]}
    load = {}
    for s, d, num, den in demands:
        for path, probability in paths(state, s, "spray", d):
            for edge in path:
                load[edge] = load.get(edge, 0) + Fraction(num, den) * probability
    return max(v / capacity[e[0]] for e, v in load.items())


class AllocationWeights(unittest.TestCase):
    def test_quantization_sums_and_floors(self):
        self.assertEqual(study.quantize([0.75, 0.25], 16), [12, 4])
        self.assertEqual(study.quantize([1.0, 0.0], 16), [15, 1])
        self.assertEqual(study.quantize([1 / 3] * 3, 10), [4, 3, 3])
        self.assertEqual(sum(study.quantize([0.2, 0.3, 0.5], 65536)), 65536)
        with self.assertRaises(ValueError):
            study.quantize([0.5, -0.5], 16)
        with self.assertRaises(ValueError):
            study.quantize([0.5, 0.5], 1)

    def test_split_ratios_ignore_empty_states(self):
        model = {
            "transitions": [
                (3, 0, "spray", 1, "pointing", 0),
                (3, 0, "spray", 2, "pointing", 2),
                (3, 5, "pointing", 1, "pointing", 4),
            ]
        }
        ratios = study.split_ratios(model, [0.75, 0.25, 0.0, 1.0])
        self.assertEqual(ratios[(3, 0, "spray")], {(1, 0): 0.75, (2, 2): 0.25})
        self.assertIsNone(ratios[(3, 5, "pointing")])
        with self.assertRaises(ValueError):
            study.split_ratios(model, [0.75, 0.25])

    def test_reweighting_reproduces_the_lp_optimum_and_splits_shared_groups(self):
        # Diamond with unequal branch capacities: optimal split is 3:1.
        g = graph(4, [(0, 1, 3000), (0, 2, 1000), (1, 3, 3000), (2, 3, 1000)])
        demands = [(0, 3, 4, 1)]
        state = fib(g, [3])
        # Share one group between spray and pointing at router 0.
        r = state["routers"]["0"]
        r["pointing"]["3"]["action"]["id"] = r["spray"]["3"]["action"]["id"]
        for key in list(r["groups"]):
            if int(key) != r["spray"]["3"]["action"]["id"]:
                del r["groups"][key]
        for router in state["routers"].values():
            for hops in router["groups"].values():
                for h in hops:
                    h["interface"] = 0
            router["ingress"] = {}
        model = bound.build_model(g, demands, state)
        solution = bound.solve(model)
        optimum = solution["checks"]["primal_utilization"]
        self.assertAlmostEqual(optimum, 0.001)
        installed, stats = study.reweight(
            state, model, solution["certificate"]["x"], 16
        )
        root = installed["routers"]["0"]
        spray_id = root["spray"]["3"]["action"]["id"]
        pointing_id = root["pointing"]["3"]["action"]["id"]
        self.assertNotEqual(spray_id, pointing_id)
        self.assertEqual(
            sorted(h["weight"] for h in root["groups"][str(spray_id)]), [4, 12]
        )
        heavy = max(root["groups"][str(spray_id)], key=lambda h: h["weight"])
        self.assertEqual(heavy["neighbor"], 1)
        # The pointing entry at the source carries no LP flow: original weights.
        self.assertEqual(
            [h["weight"] for h in root["groups"][str(pointing_id)]], [1, 1]
        )
        self.assertEqual(stats["split_shared_groups"], 1)
        self.assertEqual(stats["reweighted"], 1)
        self.assertEqual(stats["kept_original_no_lp_flow"], 1)
        self.assertEqual(stats["max_quantization_error"], 0.0)
        self.assertEqual(expected_peak(g, demands, installed), Fraction(1, 1000))
        self.assertEqual(expected_peak(g, demands, state), Fraction(2, 1000))
        # Nexthop sets are unchanged by reweighting.
        for router, original in state["routers"].items():
            for context in ["spray", "pointing"]:
                for dst, entry in original[context].items():
                    if entry["action"]["kind"] != "group":
                        continue
                    before = {
                        (h["neighbor"], h["link"])
                        for h in original["groups"][str(entry["action"]["id"])]
                    }
                    new = installed["routers"][router][context][dst]["action"]["id"]
                    after = {
                        (h["neighbor"], h["link"])
                        for h in installed["routers"][router]["groups"][str(new)]
                    }
                    self.assertEqual(before, after)
        with self.assertRaises(ValueError):
            study.reweight(state, bound.build_model(g, demands), [0.0] * 20, 16)


if __name__ == "__main__":
    unittest.main()


class FlowCountTransfer(unittest.TestCase):
    def test_demand_matrix_invariance_and_case_names(self):
        import allocation_weights_count as count

        base_case = {
            "graph": {"version": 1, "nodes": [{"id": i, "up": True} for i in range(3)]},
            "routing": "spraypoint",
            "policy": "bounded-small-v1",
            "params": {"p": 2, "h": 2, "levels": 1},
            "routing_seed": 42,
            "endpoints": [0, 1, 2],
            "failures": [],
            "demand_scale": {"numerator": 1, "denominator": 4},
            "flows": [{"src": 0, "dst": 1, "flow_id": 0, "demand": 4}],
        }
        split = base_case | {
            "flows": [{"src": 0, "dst": 1, "flow_id": i, "demand": 1} for i in range(4)]
        }
        moved = base_case | {"flows": [{"src": 0, "dst": 2, "flow_id": 0, "demand": 4}]}
        rerouted = base_case | {"routing_seed": 43}
        self.assertTrue(count.same_demand_matrix(base_case, split))
        self.assertFalse(count.same_demand_matrix(base_case, moved))
        self.assertFalse(count.same_demand_matrix(base_case, rerouted))
        self.assertEqual(
            count.case_name("grid16", split, 3),
            "grid16-spraypoint-h2-permutation-elephant80",
        )
        self.assertEqual(
            count.case_name("grid16", base_case, 1),
            "grid16-spraypoint-h2-permutation-equal",
        )


class HopWorkRegularization(unittest.TestCase):
    def test_slack_trades_peak_for_shorter_paths(self):
        # Two disjoint paths from 0 to 3: two hops via 1, three hops via 2 and 4.
        g = graph(
            5, [(0, 1, 1000), (1, 3, 1000), (0, 2, 1000), (2, 4, 1000), (4, 3, 1000)]
        )
        demands = [(0, 3, 4, 1)]
        state = fib(g, [3])
        # Permit both branches at the source, not just the shortest one.
        r = state["routers"]["0"]
        for context in ["spray", "pointing"]:
            gid = str(r[context]["3"]["action"]["id"])
            r["groups"][gid] = [
                {"neighbor": 1, "link": 0, "weight": 1},
                {"neighbor": 2, "link": 2, "weight": 1},
            ]
        for router in state["routers"].values():
            for hops in router["groups"].values():
                for h in hops:
                    h["interface"] = 0
            router["ingress"] = {}
        model = bound.build_model(g, demands, state)
        minmax = bound.solve(model)
        z_star = minmax["certificate"]["x"][-1]
        self.assertAlmostEqual(minmax["checks"]["primal_utilization"], 0.002)
        tight = bound.solve_regularized(model, z_star * (1 + 1e-9))
        self.assertAlmostEqual(tight["checks"]["hop_work"], 2.5, places=6)
        self.assertAlmostEqual(tight["checks"]["peak_utilization"], 0.002, places=9)
        loose = bound.solve_regularized(model, 2 * z_star)
        self.assertAlmostEqual(loose["checks"]["hop_work"], 2.0, places=9)
        self.assertAlmostEqual(loose["checks"]["peak_utilization"], 0.004, places=9)
        installed, _ = study.reweight(state, model, loose["certificate"]["x"], 16)
        root = installed["routers"]["0"]
        spray = root["groups"][str(root["spray"]["3"]["action"]["id"])]
        self.assertEqual({h["neighbor"]: h["weight"] for h in spray}, {1: 15, 2: 1})
        balanced, _ = study.reweight(state, model, tight["certificate"]["x"], 16)
        root = balanced["routers"]["0"]
        spray = root["groups"][str(root["spray"]["3"]["action"]["id"])]
        self.assertEqual({h["neighbor"]: h["weight"] for h in spray}, {1: 8, 2: 8})
        corrupted = dict(loose["certificate"], x=[0.0] * len(loose["certificate"]["x"]))
        with self.assertRaises(ValueError):
            bound.regularized_certificate_checks(model, 2 * z_star, corrupted)


class QuadraticStage(unittest.TestCase):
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
        self.z_star = bound.solve(self.model)["certificate"]["x"][-1]

    def weights_at_source(self, solution):
        installed, _ = study.reweight(
            self.state, self.model, solution["certificate"]["x"], 16
        )
        root = installed["routers"]["0"]
        group = root["groups"][str(root["spray"]["3"]["action"]["id"])]
        return {h["neighbor"]: h["weight"] for h in group}

    def test_plateau_energy_prefers_the_wide_branch_within_slack(self):
        self.assertAlmostEqual(self.z_star, 0.25)
        tight = bound.solve_quadratic(
            self.model, self.z_star, self.z_star * (1 + 1e-9), 1e-3
        )
        self.assertEqual(self.weights_at_source(tight), {1: 12, 2: 4})
        self.assertAlmostEqual(tight["checks"]["peak_utilization"], 0.001, places=7)
        self.assertEqual(tight["checks"]["edges_within_5pct"], 4)
        # With a 100% cap, energy minimization splits 9:1 toward the 3000 branch.
        loose = bound.solve_quadratic(self.model, self.z_star, 2 * self.z_star, 1e-3)
        self.assertEqual(self.weights_at_source(loose), {1: 14, 2: 2})
        self.assertAlmostEqual(loose["checks"]["peak_utilization"], 0.0012, places=6)
        self.assertAlmostEqual(loose["checks"]["plateau_energy"], 3.2, places=5)
        self.assertEqual(loose["checks"]["edges_within_10pct"], 2)
        corrupted = dict(
            loose["certificate"], dual=[0.0] * len(loose["certificate"]["dual"])
        )
        with self.assertRaises(ValueError):
            bound.quadratic_certificate_checks(
                self.model, self.z_star, 2 * self.z_star, 1e-3, corrupted
            )

    def test_hop_weight_trades_balance_for_fewer_paths(self):
        g = graph(
            5, [(0, 1, 1000), (1, 3, 1000), (0, 2, 1000), (2, 4, 1000), (4, 3, 1000)]
        )
        demands = [(0, 3, 4, 1)]
        state = fib(g, [3])
        r = state["routers"]["0"]
        for context in ["spray", "pointing"]:
            gid = str(r[context]["3"]["action"]["id"])
            r["groups"][gid] = [
                {"neighbor": 1, "link": 0, "weight": 1},
                {"neighbor": 2, "link": 2, "weight": 1},
            ]
        for router in state["routers"].values():
            for hops in router["groups"].values():
                for h in hops:
                    h["interface"] = 0
            router["ingress"] = {}
        model = bound.build_model(g, demands, state)
        z_star = bound.solve(model)["certificate"]["x"][-1]
        balanced = bound.solve_quadratic(model, z_star, 2 * z_star, 1e-3)
        short = bound.solve_quadratic(model, z_star, 2 * z_star, 100.0)
        source = lambda s: {
            h["neighbor"]: h["weight"]
            for h in study.reweight(state, model, s["certificate"]["x"], 16)[0][
                "routers"
            ]["0"]["groups"]["0"]
        }
        # Energy alone favors the two-hop path 3:2 (60/40); a large hop weight collapses it.
        self.assertEqual(source(balanced), {1: 10, 2: 6})
        self.assertEqual(source(short), {1: 15, 2: 1})
        self.assertLess(short["checks"]["hop_work"], balanced["checks"]["hop_work"])
        self.assertLess(
            balanced["checks"]["plateau_energy"], short["checks"]["plateau_energy"]
        )


class UnsplittableOracle(unittest.TestCase):
    def test_discrete_gap_on_a_diamond(self):
        import unsplittable_oracle as oracle_study

        g = graph(4, [(0, 1, 1000), (0, 2, 1000), (1, 3, 1000), (2, 3, 1000)])
        state = fib(g, [3])
        for router in state["routers"].values():
            for hops in router["groups"].values():
                for h in hops:
                    h["interface"] = 0
            router["ingress"] = {}
        capacities = {e["id"]: e["capacity"] for e in g["edges"]}
        paths = oracle_study.permitted_paths(state, {(0, 3)})
        self.assertEqual(len(paths[(0, 3)]), 2)

        def case(demands):
            return {
                "flows": [
                    {"src": 0, "dst": 3, "flow_id": i, "demand": d}
                    for i, d in enumerate(demands)
                ]
            }

        # Three unit flows: fractional 1.5, unsplittable 2, pair-level 3.
        classes = oracle_study.demand_classes(case([1, 1, 1]), "flow")
        self.assertEqual(classes, [(0, 3, 1, 3)])
        solution = oracle_study.solve(paths, classes, capacities)
        peak, _ = oracle_study.verify(solution, classes, paths, capacities)
        self.assertEqual(peak, Fraction(2, 1000))
        self.assertEqual(solution["status"], 0)
        pair = oracle_study.demand_classes(case([1, 1, 1]), "pair")
        self.assertEqual(pair, [(0, 3, 3, 1)])
        pair_solution = oracle_study.solve(paths, pair, capacities)
        self.assertEqual(
            oracle_study.verify(pair_solution, pair, paths, capacities)[0],
            Fraction(3, 1000),
        )
        # Four equal flows close the gap; an 80% elephant cannot be split.
        four = oracle_study.demand_classes(case([1, 1, 1, 1]), "flow")
        self.assertEqual(
            oracle_study.verify(
                oracle_study.solve(paths, four, capacities), four, paths, capacities
            )[0],
            Fraction(2, 1000),
        )
        elephant = oracle_study.demand_classes(case([12, 1, 1, 1]), "flow")
        self.assertEqual(elephant, [(0, 3, 1, 3), (0, 3, 12, 1)])
        self.assertEqual(
            oracle_study.verify(
                oracle_study.solve(paths, elephant, capacities),
                elephant,
                paths,
                capacities,
            )[0],
            Fraction(12, 1000),
        )
        corrupted = dict(solution, assignment=[3, 0])
        with self.assertRaises(ValueError):
            oracle_study.verify(corrupted, classes, paths, capacities)
