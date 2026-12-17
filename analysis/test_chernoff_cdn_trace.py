"""Hermetic offline unit tests for `analysis/chernoff_cdn_trace.py`."""

import unittest
import numpy as np

from chernoff_cdn_trace import (
    build_k_replica_mask,
    eval_lru_miss_ratio,
    evaluate_trace_arrays,
    splitmix64_uniform,
)


class TestChernoffCdnTrace(unittest.TestCase):
    def test_replica_mask_and_hash_invariants(self):
        mask = build_k_replica_mask(n_buckets=32, n_servers=12, k_rep=3, seed=7)
        self.assertEqual(mask.shape, (32, 12))
        np.testing.assert_array_equal(mask.sum(axis=1), np.full(32, 3))
        col_sums = mask.sum(axis=0)
        self.assertTrue(np.all(col_sums >= 7) and np.all(col_sums <= 9))

        u = splitmix64_uniform(np.arange(10_000, dtype=np.int64), 42)
        self.assertTrue(np.all((u >= 0.0) & (u < 1.0)))
        self.assertAlmostEqual(float(u.mean()), 0.5, delta=0.02)

    def test_single_replica_pinning_reduces_duplicate_lru_misses(self):
        # Two hot objects requested repeatedly: pinning each object to 1 server keeps both in RAM,
        # whereas round-robining each object across 2 servers whose per-server cache holds only 1 object thrashingly misses!
        keys = np.array([100, 200] * 40, dtype=np.int64)
        sizes = np.full(80, 10.0, dtype=np.float64)
        pinned_servers = np.array([0, 1] * 40, dtype=np.int64)
        sprayed_servers = np.array([0, 0, 1, 1] * 20, dtype=np.int64)

        miss_pinned = eval_lru_miss_ratio(keys, sizes, pinned_servers, 2, cache_bytes_per_server=12.0)
        miss_sprayed = eval_lru_miss_ratio(keys, sizes, sprayed_servers, 2, cache_bytes_per_server=12.0)
        self.assertLess(miss_pinned, 0.05)
        self.assertGreater(miss_sprayed, 0.45)

    def test_out_of_sample_mixed_blob_and_mouse_trace(self):
        rng = np.random.default_rng(2026)
        n_req = 12_000
        # Class 1..3: persistent heavy blob prefixes (25-40 MB); Class 0: many 20 KB metadata mice
        is_blob = rng.random(n_req) < 0.08
        ctypes = np.where(is_blob, rng.integers(1, 4, size=n_req), 0).astype(np.int64)
        keys = np.where(
            is_blob,
            ctypes * 10_000 + rng.integers(0, 60, size=n_req),
            rng.integers(100_000, 105_000, size=n_req),
        ).astype(np.int64)
        sizes = np.where(
            is_blob,
            rng.uniform(25e6, 40e6, size=n_req),
            rng.uniform(15e3, 30e3, size=n_req),
        )
        caps = np.array([4.0, 4.0, 2.0, 2.0, 1.0, 1.0], dtype=float)

        res = evaluate_trace_arrays(
            keys,
            ctypes,
            sizes,
            caps,
            n_buckets=16,
            k_rep=3,
            n_epochs=4,
            bursts_per_epoch=10,
            prefix_aware=True,
        )
        ch = res["Chernoff-Sketch"]
        ab = res["Chernoff-AutoBlend"]
        lp = res["LP-MinMax"]
        cp = res["Cap-Prop"]
        un = res["Uniform-1/K"]

        self.assertLess(ch["analytic_bound"], lp["analytic_bound"])
        self.assertLess(ch["req_peak_p95"], cp["req_peak_p95"])
        self.assertLess(ab["req_peak_p95"], cp["req_peak_p95"])
        self.assertLess(ch["req_peak_p95"], un["req_peak_p95"])
        self.assertLessEqual(ch["lru_byte_miss"], cp["lru_byte_miss"])

    def test_autoblend_hedges_unseen_singleton_regime(self):
        rng = np.random.default_rng(77)
        n_req = 8_000
        # Sparse uniform mice everywhere, plus rare unrepeated 800 MB singletons hitting random keys
        keys = rng.integers(0, 2_000_000, size=n_req, dtype=np.int64)
        ctypes = rng.integers(0, 32, size=n_req, dtype=np.int64)
        sizes = rng.uniform(10e3, 25e3, size=n_req)
        singleton_idx = rng.choice(n_req, size=40, replace=False)
        sizes[singleton_idx] = 800e6
        caps = np.array([4.0, 4.0, 1.0, 1.0, 1.0, 1.0], dtype=float)

        res = evaluate_trace_arrays(
            keys,
            ctypes,
            sizes,
            caps,
            n_buckets=16,
            k_rep=3,
            n_epochs=5,
            bursts_per_epoch=10,
            prefix_aware=True,
            burst_horizon_scaling=False,
        )
        ch = res["Chernoff-Sketch"]
        ab = res["Chernoff-AutoBlend"]
        self.assertGreater(ab["blend_lambda_mean"], 0.35)
        self.assertLess(ab["req_peak_p95"], ch["req_peak_p95"])


if __name__ == "__main__":
    unittest.main()
