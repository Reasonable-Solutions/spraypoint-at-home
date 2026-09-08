"""Selection, graph-weighting, frozen inputs and unsupported outcome regressions."""

import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import networkx as nx

import failure_replication as replication
import failure_transfer as study
from joint_maximum_campaign import read, write
from test_allocation_bound import graph
from test_failure_transfer import case


def row(
    label, expected_before=0.8, expected_after=0.7, hash_before=0.9, hash_after=1.1
):
    def state(expected, hashed, restriction):
        return {
            "status": "supported",
            "relative_to_ecmp": {
                "expected_peak": expected,
                "realized_mean_peak": {"hash": hashed, "independent": hashed},
            },
            "allocation_factors": {"path_restriction": restriction},
            "physical_bound": {"optimum": 1.0},
        }

    return {
        "graph": label,
        "family": "regular",
        "routing": "spraypoint",
        "h": 2,
        "matrix": "permutation",
        "size": "equal",
        "failure": {"kind": "edge", "id": 0},
        "selection_rule": "random",
        "before": state(expected_before, hash_before, 1.0),
        "after": state(expected_after, hash_after, 1.5),
        "transfer": {"expected_peak": 1.2, "realized_mean_peak": {"hash": 1.3}},
    }


def report(rows):
    return {
        "pairs": {str(i): r for i, r in enumerate(rows)},
        "state_counts": {},
        "models": 0,
        "realizations": 0,
    }


class ReplicationTests(unittest.TestCase):
    def test_frozen_budget_and_schedule(self):
        config = read(replication.DEFAULT)
        replication.validate_config(config)
        self.assertEqual(
            len(config["graphs"]) * 4 * 16 * 2 * 2 * config["draws_per_mode"], 262144
        )
        schedule = replication.sampling(config)
        self.assertEqual([len(s["seeds"]) for s in schedule], [128, 128])
        self.assertEqual(schedule[0]["master_seed"], 0)
        for field, value in [("draws_per_mode", 0), ("hash_start", 2**64 - 1)]:
            with self.assertRaises(ValueError):
                replication.validate_config(config | {field: value})

    def test_reject_duplicate_or_path_labels(self):
        c = read(replication.DEFAULT)
        for label in [c["graphs"][1]["label"], "../escape"]:
            other = copy.deepcopy(c)
            other["graphs"][0]["label"] = label
            with self.assertRaises(ValueError):
                replication.validate_config(other)

    def test_connected_bottleneck_selection_excludes_bridge_and_articulations(self):
        g = graph(
            6,
            [
                (0, 1, 10),
                (1, 2, 10),
                (2, 0, 10),
                (2, 3, 10),
                (3, 4, 10),
                (4, 5, 10),
                (5, 3, 10),
            ],
        )
        result = replication.select(g, 51)
        self.assertEqual(result["eligibility"]["edge"]["excluded_disconnecting"], [3])
        self.assertEqual(
            result["eligibility"]["node"]["excluded_disconnecting"], [2, 3]
        )
        targets = [
            (r["failure"]["kind"], r["failure"]["id"]) for r in result["selected"]
        ]
        self.assertEqual(len(set(targets)), 4)
        for selected in result["selected"]:
            _, after = study.matched(case(g), selected["failure"])
            self.assertTrue(nx.is_connected(study.network(after["graph"])))

    def test_selection_stable_under_input_order_and_repeated_seed(self):
        g = graph(5, [(a, b, 10) for a in range(5) for b in range(a + 1, 5)])
        selected = replication.select(g, 42)
        reordered = g | {
            "edges": list(reversed(g["edges"])),
            "nodes": list(reversed(g["nodes"])),
        }
        self.assertEqual(selected, replication.select(reordered, 42))
        self.assertEqual(selected, replication.select(g, 42))
        self.assertGreater(
            len(
                {
                    tuple(
                        r["failure"]["id"]
                        for r in replication.select(g, seed)["selected"]
                    )
                    for seed in range(10)
                }
            ),
            1,
        )

    def test_too_few_eligible_failures_stop_without_replacement(self):
        with self.assertRaises(ValueError):
            replication.select(graph(3, [(0, 1, 10), (1, 2, 10)]), 4)

    def test_graph_weighting_and_mismatched_expected_realized_outcomes(self):
        a, b = row("a"), row("b", expected_before=0.8, expected_after=1.2)
        s = replication.summarize(report([a, b]))["strata"][0]
        self.assertEqual(s["graphs"], 2)
        self.assertEqual(s["paired_supported"], 2)
        self.assertAlmostEqual(
            s["means"]["expected_relative_transfer"]["mean"],
            (0.7 / 0.8 + 1.2 / 0.8) / 2,
        )
        self.assertEqual(s["counts"]["expected_relative_improvement_not_realized"], 1)
        self.assertEqual(s["counts"]["expected_win_not_realized_after"], 1)
        self.assertEqual(s["counts"]["path_restriction_worsened"], 2)
        with self.assertRaises(ValueError):
            replication.summarize(report([a, a]))

    def test_unsupported_outcomes_retained_not_scored_or_pooled(self):
        a, b = row("a"), row("b")
        b["after"] = {"status": "construction_unsupported"}
        del b["transfer"]
        s = replication.summarize(report([a, b]))["strata"][0]
        self.assertEqual(s["graphs"], 2)
        self.assertEqual(s["paired_supported"], 1)
        self.assertEqual(
            s["support"]["after"], {"construction_unsupported": 1, "supported": 1}
        )
        self.assertEqual(len(s["per_graph"]), 1)

    def test_analytic_tolerance_is_not_a_statistical_claim(self):
        self.assertFalse(replication.below(1 - 1e-12, 1))
        self.assertTrue(replication.below(0.999, 1))

    def test_shared_runner_accepts_local_sources_and_frozen_schedule(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / "requests").mkdir()
            original = case(graph(3, [(0, 1, 10), (1, 2, 10), (0, 2, 10)]))
            write(out / "source.json", original)
            f = {"kind": "edge", "id": 0}
            schedule = [{"mode": "hash", "master_seed": 0, "seeds": [999]}]
            write(out / "selection.json", {"sampling": schedule})
            requests = {}
            for state, c in zip(["before", "after"], study.matched(original, f)):
                p = out / "requests" / f"test-{state}.json.gz"
                write(p, {"version": 1, "case": c, "sampling": schedule})
                requests[str(p.relative_to(out))] = study.base.sha(p)
            plan = {
                "selection_sha256": study.base.sha(out / "selection.json"),
                "requests": requests,
                "origin_sha256": {},
                "local_origin_sha256": {
                    "source.json": study.base.sha(out / "source.json")
                },
                "pairs": {
                    "test": {
                        "source": "source.json",
                        "source_local": True,
                        "failure": f,
                    }
                },
            }
            write(out / "plan.json", plan)
            self.assertEqual(study.frozen(out), plan)

    def test_shared_runner_preserves_unsupported_and_rejects_spf_failure(self):
        for routing in ["spraypoint", "spf_ecmp"]:
            with tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp)
                for folder in ["requests", "observations"]:
                    (out / folder).mkdir()
                c = case(graph(3, [(0, 1, 10), (1, 2, 10), (0, 2, 10)])) | {
                    "routing": routing
                }
                write(out / "requests/test-after.json.gz", {"case": c})
                header = {
                    "kind": "header",
                    "offered_raw": 9,
                    "forwarding_digest": None,
                    "error": {"kind": "unsupported", "reason": "test"},
                }
                write(out / "observations/test-after.json.gz", [header])
                with patch.object(study, "model_result", return_value={}):
                    if routing == "spraypoint":
                        self.assertEqual(
                            study.state_result(out, "test", "after", False, None)[
                                "status"
                            ],
                            "construction_unsupported",
                        )
                    else:
                        with self.assertRaises(ValueError):
                            study.state_result(out, "test", "after", False, None)


if __name__ == "__main__":
    unittest.main()
