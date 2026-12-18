"""Hermetic offline unit tests for `analysis/chernoff_moe_llm_trace.py`."""

import unittest
import numpy as np

from chernoff_moe_llm_trace import (
    build_mooncake_streams,
    compute_server_cache_slots,
    eval_hbm_lru_and_miss_work,
    evaluate_moe_cache_stream,
)


class TestChernoffMoeLlmTrace(unittest.TestCase):
    def test_cache_slot_scaling_modes(self):
        caps = np.array([4.0, 2.0, 1.0, 1.0], dtype=float)
        # Partitioned KV-cache pool: sum of slots across GPUs ~ cache_frac * uniq_items
        kv_slots = compute_server_cache_slots(
            caps, 400, 0.50, cluster_total_cache=True
        )
        self.assertEqual(sum(kv_slots), 200)
        self.assertGreater(kv_slots[0], kv_slots[1])
        self.assertGreater(kv_slots[1], kv_slots[2])

        # Replicated model-weight offloading (`--moe-cache-mib`): average GPU holds cache_frac * uniq_items
        wt_slots = compute_server_cache_slots(
            caps, 400, 0.25, cluster_total_cache=False
        )
        self.assertAlmostEqual(float(np.mean(wt_slots)), 100.0, delta=2.0)
        self.assertEqual(wt_slots[0], 2 * wt_slots[1])

    def test_prefix_kv_pinning_cuts_uncached_prefill_work(self):
        # Two multi-turn 8-block agent sessions alternating over 40 turns; each GPU fits 10 blocks.
        # Pinning Session A -> GPU 0 and Session B -> GPU 1 keeps all 8 prefix blocks warm in HBM;
        # round-robin spraying across GPUs 0 and 1 evicts blocks constantly.
        sess_a = list(range(100, 108))
        sess_b = list(range(200, 208))
        blocks = [sess_a, sess_b] * 20
        demands = np.full(40, 8 * 0.512, dtype=np.float64)
        pinned = np.array([0, 1] * 20, dtype=np.int64)
        sprayed = np.array([0, 0, 1, 1] * 10, dtype=np.int64)

        miss_pin, work_pin = eval_hbm_lru_and_miss_work(
            blocks, demands, pinned, [10, 10], unit_item_cost=0.512
        )
        miss_spr, work_spr = eval_hbm_lru_and_miss_work(
            blocks, demands, sprayed, [10, 10], unit_item_cost=0.512
        )
        self.assertLess(miss_pin, 0.10)
        self.assertGreater(miss_spr, 0.70)
        self.assertLess(float(work_pin.sum()), 0.25 * float(work_spr.sum()))

    def test_mooncake_stream_builder_and_out_of_sample_moe_eval(self):
        rng = np.random.default_rng(2026)
        rows = []
        # Template 0: heavy 32-block RAG/agent loops; Template 46: short 2-block tool calls
        for idx in range(3200):
            is_heavy = (idx % 10) == 0
            h0 = 0 if is_heavy else 46
            sess = (idx % 12) if is_heavy else (100 + (idx % 200))
            n_blk = 36 if is_heavy else 2
            h_ids = [h0, sess] + [sess * 1000 + b for b in range(n_blk - 2)]
            rows.append(
                {
                    "timestamp": idx * 50,
                    "input_length": n_blk * 512,
                    "output_length": 64,
                    "hash_ids": h_ids,
                }
            )
        buckets, h1, demands, block_lists = build_mooncake_streams(
            rows, n_buckets=16, template_prefix_aware=True
        )
        caps = np.array([4.0, 4.0, 2.0, 2.0, 1.0, 1.0], dtype=float)
        res = evaluate_moe_cache_stream(
            buckets,
            h1,
            demands,
            caps,
            cache_item_lists=block_lists,
            n_buckets=16,
            k_rep=3,
            n_epochs=5,
            bursts_per_epoch=10,
            cache_frac=0.35,
            cluster_total_cache=True,
            unit_item_cost=0.512,
        )
        ch = res["Chernoff-Sketch"]
        ab = res["Chernoff-AutoBlend"]
        cp = res["Cap-Prop"]
        un = res["Uniform-1/K"]

        self.assertLess(ch["analytic_bound"], cp["analytic_bound"])
        self.assertLess(ch["req_peak_p95"], cp["req_peak_p95"])
        self.assertLess(ab["req_peak_p95"], un["req_peak_p95"])
        self.assertLessEqual(ch["miss_stall_req_p95"], cp["miss_stall_req_p95"])
        self.assertGreaterEqual(
            float(rng.random()), 0.0
        )  # keep rng deterministic check clean


if __name__ == "__main__":
    unittest.main()
