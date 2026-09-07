import copy
import unittest

from backend_equivalence import semantics
from holo import fail_closed, graph_diff


class HoloAssertions(unittest.TestCase):
    def setUp(self):
        local = {
            "prefix": {"network": 167772160, "length": 24},
            "action": {"kind": "deliver", "host": 0, "interface": 0},
        }
        remote = {
            "prefix": {"network": 167772416, "length": 24},
            "action": {"kind": "group", "id": 7},
        }
        self.baseline = {
            "routers": {
                "0": {
                    "ingress": {"0": "spray", "2": "pointing"},
                    "spray": {"0": local, "1": remote},
                    "pointing": {"0": local, "1": remote},
                    "groups": {
                        "7": [{"neighbor": 1, "interface": 2, "link": 42, "weight": 1}]
                    },
                }
            }
        }

    def test_encoding_is_not_semantics_but_nexthops_are(self):
        changed = copy.deepcopy(self.baseline)
        fib = changed["routers"]["0"]
        fib["groups"]["99"] = fib["groups"].pop("7")
        for context in ["spray", "pointing"]:
            fib[context]["1"]["action"]["id"] = 99
        self.assertEqual(semantics(changed), semantics(self.baseline))
        fib["groups"]["99"][0]["neighbor"] = 2
        self.assertNotEqual(semantics(changed), semantics(self.baseline))

    def test_fail_closed_needs_local_delivery_and_guards(self):
        reply = {
            "state": copy.deepcopy(self.baseline),
            "learning": {"provider_error": "unavailable"},
            "converged": False,
            "accepted_input_digest": None,
        }
        self.assertFalse(fail_closed(reply, 0, self.baseline))
        fib = reply["state"]["routers"]["0"]
        fib["groups"] = {}
        for context in ["spray", "pointing"]:
            del fib[context]["1"]
        self.assertTrue(fail_closed(reply, 0, self.baseline))
        del fib["ingress"]["2"]
        self.assertFalse(fail_closed(reply, 0, self.baseline))

    def test_graph_diff_is_structural(self):
        graph = {
            "routers": [0, 1],
            "edges": [{"a": 0, "b": 1, "metric": 10}],
            "hosts": [],
        }
        self.assertEqual(
            graph_diff(graph, graph),
            {
                "missing_routers": [],
                "unexpected_routers": [],
                "missing_edges": [],
                "unexpected_edges": [],
                "metric_differences": [],
                "missing_hosts": [],
                "unexpected_hosts": [],
            },
        )
        changed = copy.deepcopy(graph)
        changed["edges"][0]["metric"] = 20
        self.assertTrue(graph_diff(graph, changed)["metric_differences"])


if __name__ == "__main__":
    unittest.main()
