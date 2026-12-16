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


if __name__ == "__main__":
    unittest.main()
