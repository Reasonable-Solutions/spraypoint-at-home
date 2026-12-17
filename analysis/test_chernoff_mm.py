"""Unit tests for the HiGHS-backed Python `chernoff_mm` library."""

import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import chernoff_mm as cmm


class ChernoffMmTests(unittest.TestCase):
    def test_flow_sketch_moments(self):
        sk = cmm.FlowSketch.from_items([80.0, 5.0, 5.0, 5.0, 5.0])
        self.assertAlmostEqual(sk.sum_d, 100.0)
        self.assertAlmostEqual(sk.sum_d2, 6500.0)
        self.assertAlmostEqual(sk.effective_size, 65.0)
        self.assertAlmostEqual(sk.effective_count, 10000.0 / 6500.0)

    def test_bipartite_mixed_bulk_plus_elephants(self):
        # 4 servers: 2 fine bulk streams + 4 cycle elephants
        mask = np.zeros((6, 4), dtype=bool)
        mask[0, :] = True
        mask[1, :] = True
        for i in range(4):
            mask[2 + i, i] = True
            mask[2 + i, (i + 1) % 4] = True
        cost = np.ones((6, 4), dtype=float)
        workloads = [cmm.FlowSketch.from_items([2.0] * 150) for _ in range(2)] + [
            cmm.FlowSketch.from_items([100.0]) for _ in range(4)
        ]
        sol = cmm.solve_bipartite_chernoff(
            cost, mask, workloads, multi_starts=4, seed=42
        )
        x = sol["x"]
        self.assertTrue(np.allclose(x.sum(axis=1), 1.0))
        # Elephants must snap to corners
        for i in range(2, 6):
            self.assertGreater(x[i].max(), 0.99)
        # Bulk classes remain split
        self.assertGreaterEqual((x[:2] > 0.05).sum(), 4)
        self.assertLessEqual(sol["expected_peak"], 255.0)

    def test_bipartite_sketch_matches_exact_histogram_on_elephants(self):
        rng = np.random.default_rng(123)
        n, m = 12, 8
        mask = np.zeros((n, m), dtype=bool)
        for i in range(n):
            mask[i, rng.choice(m, size=4, replace=False)] = True
        for j in range(m):
            if not mask[:, j].any():
                mask[rng.integers(0, n), j] = True
        cost = rng.uniform(0.9, 1.6, size=(n, m))
        raw_jobs = [[2.0] * 100 for _ in range(4)] + [[100.0] for _ in range(8)]
        sketches = [cmm.FlowSketch.from_items(js) for js in raw_jobs]

        sol_exact = cmm.solve_bipartite_chernoff(
            cost, mask, raw_jobs, multi_starts=4, seed=7
        )
        sol_sketch = cmm.solve_bipartite_chernoff(
            cost, mask, sketches, multi_starts=4, seed=7
        )
        self.assertAlmostEqual(
            sol_exact["chernoff_bound"], sol_sketch["chernoff_bound"], places=3
        )

    def test_dag_separates_colliding_elephants(self):
        # 4 leaves (0..3), 2 spines (4,5); 4 colliding elephants (0->2, 1->2, 2->0, 3->0)
        caps = np.ones(16, dtype=float)
        arcs = []
        for dst in (0, 2):
            for leaf in range(4):
                if leaf == dst:
                    continue
                for s in range(2):
                    arcs.append((dst, leaf, 4 + s, leaf * 2 + s))
            for s in range(2):
                arcs.append((dst, 4 + s, None, 8 + s * 4 + dst))
        demands = [
            (2, 0, cmm.FlowSketch.from_items([100.0])),
            (2, 1, cmm.FlowSketch.from_items([100.0])),
            (0, 2, cmm.FlowSketch.from_items([100.0])),
            (0, 3, cmm.FlowSketch.from_items([100.0])),
        ]
        sol = cmm.solve_dag_chernoff(arcs, caps, demands, multi_starts=3, seed=99)
        self.assertLess(sol["chernoff_bound"], 115.0)

    def test_fluid_and_atomic_limits_recover_and_dominate_wcmp(self):
        # 1. Fluid limit (n_eff -> inf) recovers exact Google WCMP (2/3 : 1/3) on damaged Fat-Tree pod
        pod_caps = np.array([10.0, 10.0, 1.0, 1.0, 1.0])
        pod_arcs = [
            (99, 0, 4, 0),
            (99, 0, 5, 1),
            (99, 4, None, 2),
            (99, 4, None, 3),
            (99, 5, None, 4),
        ]
        pod_sol = cmm.solve_dag_chernoff(
            pod_arcs,
            pod_caps,
            [(99, 0, cmm.FlowSketch(sum_d=3.0, sum_d2=3e-5))],
            multi_starts=3,
            seed=1,
        )
        f = pod_sol["arc_flows"]
        s_out = f[0] + f[1]
        self.assertAlmostEqual(f[0] / s_out, 2.0 / 3.0, places=3)
        self.assertAlmostEqual(f[1] / s_out, 1.0 / 3.0, places=3)

        # 2. Asymmetric Clos(4, 4) with (Leaf 0, Sp0) and (Leaf 1, Sp0) down, 3 -> 1 gather:
        #    - Fluid limit achieves 3/4 = 0.7500 cut optimum (beating myopic WCMP 11/12 = 0.9167)
        #    - Atomic limit (n_eff = 1) separates all 3 elephants onto disjoint spines (peak 1.0 vs WCMP 1.75)
        arcs = []
        caps = []
        for leaf in range(3):
            for s in range(4):
                if leaf in (0, 1) and s == 0:
                    continue
                arcs.append((3, leaf, 4 + s, len(caps)))
                caps.append(1.0)
        for s in range(4):
            arcs.append((3, 4 + s, None, len(caps)))
            caps.append(1.0)

        sol_fluid = cmm.solve_dag_chernoff(
            arcs,
            caps,
            [(3, src, cmm.FlowSketch(sum_d=1.0, sum_d2=1e-5)) for src in range(3)],
            multi_starts=3,
            seed=7,
        )
        self.assertAlmostEqual(
            3.0 * float(np.max(sol_fluid["arc_flows"])), 0.75, places=2
        )
        self.assertLessEqual(sol_fluid["chernoff_bound"], 0.78)

        sol_atomic = cmm.solve_dag_chernoff(
            arcs,
            caps,
            [(3, src, cmm.FlowSketch.from_items([1.0])) for src in range(3)],
            multi_starts=3,
            seed=7,
        )
        self.assertAlmostEqual(
            3.0 * float(np.max(sol_atomic["arc_flows"])), 1.0, places=2
        )
        self.assertLess(sol_atomic["chernoff_bound"], 1.15)

    def test_causal_bipartite_blend_persists_or_hedges(self):
        # 2 big servers (cap=4 => cost=0.25) + 2 small servers (cap=1 => cost=1.0)
        cost = np.tile(np.array([0.25, 0.25, 1.0, 1.0]), (4, 1))
        mask = np.ones((4, 4), dtype=bool)
        fallback = np.tile(np.array([0.4, 0.4, 0.1, 0.1]), (4, 1))

        w_prev = [
            cmm.FlowSketch.from_items([100.0]),
            cmm.FlowSketch.from_items([100.0]),
            cmm.FlowSketch.from_items([0.2] * 100),
            cmm.FlowSketch.from_items([0.2] * 100),
        ]
        x_prev = cmm.solve_bipartite_chernoff(cost, mask, w_prev, seed=11)["x"]

        # Persistent skew keeps lambda* near 0
        x_persist_ch = cmm.solve_bipartite_chernoff(cost, mask, w_prev, seed=11)["x"]
        x_blend_p, lam_p = cmm.calibrate_bipartite_blend(
            cost, mask, w_prev, x_prev, fallback, x_persist_ch
        )
        self.assertLessEqual(lam_p, 0.15)
        self.assertTrue(np.allclose(x_blend_p.sum(axis=1), 1.0))

        # Surprise singleton hitting formerly-quiet mouse class 2 (parked on small server) dials lambda* -> fallback
        w_flip = [
            cmm.FlowSketch.from_items([0.2] * 100),
            cmm.FlowSketch.from_items([0.2] * 100),
            cmm.FlowSketch.from_items([100.0]),
            cmm.FlowSketch.from_items([0.2] * 100),
        ]
        x_flip_ch = cmm.solve_bipartite_chernoff(cost, mask, w_flip, seed=11)["x"]
        _, lam_f = cmm.calibrate_bipartite_blend(
            cost, mask, w_flip, x_prev, fallback, x_flip_ch
        )
        self.assertGreaterEqual(lam_f, 0.75)


if __name__ == "__main__":
    unittest.main()
