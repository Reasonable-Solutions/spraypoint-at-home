"""Demand-only crossing, paired controls, seed accounting and ordinary-path audit."""

import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import failure_demand_placement as placement
from joint_maximum_campaign import read, write
from test_failure_routing_seeds import seeded


def case():
    return {
        "graph": {"nodes": [0, 1, 2]},
        "routing_seed": 1,
        "demand_scale": {"numerator": 1, "denominator": 10},
        "flows": [
            {"src": s, "dst": d, "flow_id": i, "demand": demand}
            for s, d, ds in [(0, 1, [12, 1]), (1, 2, [24, 2])]
            for i, demand in enumerate(ds)
        ],
    }


class DemandPlacementTests(unittest.TestCase):
    def test_protocol_and_budget(self):
        config = read(placement.DEFAULT)
        placement.validate_config(config)
        self.assertEqual(384 * (len(config["pair_seeds"]) - 1) * 2 * 256, 393216)
        for seeds in [
            [640001],
            [640001, 640001],
            [640001, True],
            [1, 2],
            [640001, -1],
            [640001, 2**64],
        ]:
            with self.assertRaises(ValueError):
                placement.validate_config(config | {"pair_seeds": seeds})
        with self.assertRaises(ValueError):
            placement.validate_config(config | {"matrix": "all-pairs"})

    def test_only_pair_demand_moves_without_mutating_input(self):
        anchor = case()
        original = copy.deepcopy(anchor)
        candidate = copy.deepcopy(anchor)
        for flow, demand in zip(candidate["flows"], [24, 2, 12, 1]):
            flow["demand"] = demand
        placement.check_demand_only(anchor, candidate)
        self.assertEqual(anchor, original)
        # Identical placements are retained, not outcome-selected replacements.
        placement.check_demand_only(anchor, anchor)
        for mutate in [
            lambda c: c.update(routing_seed=2),
            lambda c: c["flows"][0].update(flow_id=42),
            lambda c: c["flows"][0].update(dst=2),
            lambda c: c["flows"][0].update(demand=25),
            lambda c: c.update(forwarding={}),
            lambda c: c.update(demand_scale={"numerator": 2, "denominator": 10}),
        ]:
            bad = copy.deepcopy(candidate)
            mutate(bad)
            with self.assertRaises(ValueError):
                placement.check_demand_only(anchor, bad)

    def test_reject_same_histogram_but_changed_elephant_identity(self):
        anchor = case()
        candidate = copy.deepcopy(anchor)
        candidate["flows"][0]["demand"], candidate["flows"][1]["demand"] = 1, 12
        with self.assertRaisesRegex(ValueError, "proportions"):
            placement.check_demand_only(anchor, candidate)

    def test_crossed_panel_counts_missing_support_and_mixed_outcomes(self):
        config = read(placement.DEFAULT)
        pairs = {}
        for ps in config["pair_seeds"]:
            for rs in config["routing_seeds"]:
                value = 1.1 if ps == config["pair_seeds"][-1] else 0.8
                pairs[f"{ps}/{rs}"] = seeded("g", rs, value) | {"pair_seed": ps}
        summary = placement.summarize(pairs, config)
        cell = summary["crossed_cells"][0]["after"]
        self.assertEqual(cell["requested"], 12)
        self.assertEqual(cell["hash"]["wins"], 8)
        self.assertTrue(cell["hash"]["mixed_outcomes"])
        self.assertFalse(cell["hash"]["robust_win"])
        key = next(iter(pairs))
        missing = dict(pairs)
        del missing[key]
        with self.assertRaises(ValueError):
            placement.summarize(missing, config)
        bad = copy.deepcopy(pairs)
        bad[key]["after"] = {
            "status": "construction_unsupported",
            "header": {"forwarding_digest": None, "error": {"kind": "unsupported"}},
        }
        self.assertEqual(
            placement.summarize(bad, config)["crossed_cells"][0]["after"]["supported"],
            11,
        )

    def test_audit_requires_full_header_and_both_modes_match(self):
        request = {
            "version": 1,
            "case": {},
            "sampling": [
                {"mode": "hash", "seeds": [1, 2]},
                {"mode": "independent", "seeds": [3, 4]},
            ],
        }
        rows = [{"kind": "header", "forwarding_digest": "fib"}] + [
            {"kind": "sample", "mode": m, "seed": s, "loads": [s]}
            for m, ss in [("hash", [1, 2]), ("independent", [3, 4])]
            for s in ss
        ]
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            (out / "requests").mkdir()
            (out / "observations").mkdir()
            for state in ["before", "after"]:
                write(out / "requests" / f"x-{state}.json.gz", request)
                write(out / "observations" / f"x-{state}.json.gz", rows)
            ordinary = [rows[0], rows[1], rows[3]]
            with (
                patch.object(placement, "archive_root", return_value=out),
                patch.object(placement.realization_gap, "validate"),
                patch.object(placement.base, "sha", return_value="sha"),
                patch.object(
                    placement.study,
                    "call",
                    return_value=b"\n".join(
                        placement.encoded(r).strip() for r in ordinary
                    ),
                ) as call,
            ):
                result = placement.compatibility_audit(
                    out, Path("binary"), {"x": {}}, {"binary_sha256": "old"}, {}
                )
                self.assertEqual(result["unique_requests"], 1)
                self.assertEqual(result["new_audit_realizations"], 2)
                self.assertEqual(call.call_count, 1)
            altered = copy.deepcopy(ordinary)
            altered[0]["reweighted_from"] = "fib"
            with (
                patch.object(placement, "archive_root", return_value=out),
                patch.object(placement.realization_gap, "validate"),
                patch.object(
                    placement.study,
                    "call",
                    return_value=b"\n".join(
                        placement.encoded(r).strip() for r in altered
                    ),
                ),
            ):
                with self.assertRaisesRegex(ValueError, "compatibility failed"):
                    placement.compatibility_audit(
                        out, Path("binary"), {"x": {}}, {"binary_sha256": "old"}, {}
                    )


if __name__ == "__main__":
    unittest.main()
