import copy
import unittest

from fabric import validate_path


class PathOracleTests(unittest.TestCase):
    def setUp(self):
        def entry(group):
            return {"action": {"kind": "group", "id": group}}

        def hop(interface, neighbor, link):
            return {"interface": interface, "neighbor": neighbor, "link": link}

        self.input = {"hosts": [{"id": 0, "router": 0}, {"id": 2, "router": 2}]}
        self.fib = {
            "routers": {
                "0": {
                    "spray": {"2": entry(0)},
                    "pointing": {"2": entry(1)},
                    "groups": {"0": [hop(10, 1, 0)], "1": [hop(12, 2, 1)]},
                },
                "1": {"pointing": {"2": entry(0)}, "groups": {"0": [hop(11, 0, 0)]}},
                "2": {
                    "pointing": {"2": {"action": {"kind": "deliver", "interface": 20}}}
                },
            }
        }
        self.path = [(63, 0, 10), (62, 1, 11), (61, 0, 12), (60, 2, 20)]

    def test_source_revisit_is_not_a_loop(self):
        path, revisit = validate_path(self.path, 0, 2, self.fib, self.input)
        self.assertTrue(revisit)
        self.assertEqual(len(path), 3)

    def test_pointing_loop_is_detected(self):
        bad = copy.deepcopy(self.fib)
        bad["routers"]["0"]["pointing"]["2"]["action"]["id"] = 0
        with self.assertRaisesRegex(AssertionError, "loop"):
            validate_path(
                [(63, 0, 10), (62, 1, 11), (61, 0, 10), (60, 1, 11)],
                0,
                2,
                bad,
                self.input,
            )

    def test_wrong_nexthop_is_detected(self):
        with self.assertRaisesRegex(AssertionError, "installed group"):
            validate_path([(63, 0, 999)], 0, 2, self.fib, self.input)

    def test_capture_gaps_are_not_mistaken_for_delivery(self):
        with self.assertRaisesRegex(AssertionError, "capture gap"):
            validate_path([self.path[0], *self.path[2:]], 0, 2, self.fib, self.input)


if __name__ == "__main__":
    unittest.main()
