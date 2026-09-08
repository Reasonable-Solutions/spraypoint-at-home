import copy
import tempfile
import unittest
from pathlib import Path

import selector

o = selector.original


def fixture():
    case = {
        "flows": [{"demand": 3}],
        "demand_scale": {"numerator": 1, "denominator": 3},
    }
    sampling = [{"mode": mode, "seeds": [1, 2]} for mode in ["hash", "independent"]]
    header = {
        "kind": "header",
        "error": None,
        "offered_raw": 3,
        "flow_count": 1,
        "forwarding_digest": "fib",
        "edges": [{"mean": 1.0, "variance": 0.0}],
    }
    records = [{"request": 0, "record": header}]
    for mode in ["hash", "independent"]:
        for seed in [1, 2]:
            records.append(
                {
                    "request": 0,
                    "record": {
                        "kind": "compact_sample",
                        "mode": mode,
                        "seed": seed,
                        "delivered_raw": 3,
                        "hop_work_raw": 6,
                        "peak_raw_utilization": {"numerator": seed, "denominator": 7},
                        "loads_digest": "a" * 64,
                    },
                }
            )
    return {"workloads": [case], "sampling": sampling, "records": records}


class Tests(unittest.TestCase):
    def test_cold_warm_and_changed_input_are_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            saved = fixture()
            o.write(root / "input.json.gz", saved)
            s = selector.Store(root, root / "cache.sqlite")
            first = s.summary("input.json.gz")
            self.assertEqual(first, s.summary("input.json.gz"))
            self.assertEqual(s.counts["built"], 1)
            s.close()
            s = selector.Store(root, root / "cache.sqlite")
            self.assertEqual(first, s.summary("input.json.gz"))
            self.assertEqual(s.counts["disk_hits"], 1)
            # A new content hash must not reuse the old verified summary.
            bad = copy.deepcopy(saved)
            bad["records"][1]["record"]["delivered_raw"] = 2
            o.write(root / "bad.json.gz", bad)
            with self.assertRaisesRegex(ValueError, "invalid compact sample"):
                s.summary("bad.json.gz")
            s.close()

    def test_cache_corruption_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            o.write(root / "input.json.gz", fixture())
            s = selector.Store(root, root / "cache.sqlite")
            s.summary("input.json.gz")
            with s.db:
                s.db.execute("UPDATE summaries SET value=?", (b"corrupt",))
            s.local.clear()
            with self.assertRaisesRegex(ValueError, "cache integrity"):
                s.summary("input.json.gz")
            s.close()

    def test_exact_comparison_inputs_are_retained(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            saved = fixture()
            o.write(root / "input.json.gz", saved)
            s = selector.Store(root, root / "cache.sqlite")
            compact = s.summary("input.json.gz")
            full = o.compact_summary(
                saved["records"],
                [{"case": saved["workloads"][0], "sampling": saved["sampling"]}],
            )
            a = {
                "status": "supported",
                "workload_digests": compact["workload_digests"],
                "workloads": full,
            }
            b = a | {"workloads": compact["workloads"]}
            self.assertEqual(
                o.encoded(o.stats.comparison(a, a)), o.encoded(o.stats.comparison(b, b))
            )
            s.close()


if __name__ == "__main__":
    unittest.main()
