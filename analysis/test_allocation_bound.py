"""Hand-verifiable oracles and independent per-pair path-LP cross-checks."""

import copy
import random
import unittest
from collections import Counter

import networkx as nx
import numpy as np
from scipy.optimize import linprog

import allocation_bound as bound
from check_ensemble_reference import paths


def graph(n, links):
    return {
        "version": 1,
        "nodes": [{"id": i, "up": True} for i in range(n)],
        "edges": [
            {"id": i, "a": a, "b": b, "up": True, "capacity": c, "cost": 1}
            for i, (a, b, c) in enumerate(links)
        ],
    }


def fib(g, destinations, override=None):
    network = nx.Graph((e["a"], e["b"]) for e in g["edges"])
    links = {frozenset((e["a"], e["b"])): e["id"] for e in g["edges"]}
    result = {"routers": {}}
    for node in g["nodes"]:
        r = node["id"]
        f = {"spray": {}, "pointing": {}, "groups": {}}
        for dst in destinations:
            dist = nx.single_source_shortest_path_length(network, dst)
            for context in ["spray", "pointing"]:
                if r == dst:
                    action = {"kind": "deliver", "host": dst}
                else:
                    choices = sorted(n for n in network[r] if dist[n] == dist[r] - 1)
                    choices = (override or {}).get((r, context, dst), choices)
                    gid = str(len(f["groups"]))
                    f["groups"][gid] = [
                        {"neighbor": n, "link": links[frozenset((r, n))], "weight": 1}
                        for n in choices
                    ]
                    action = {"kind": "group", "id": int(gid)}
                f[context][str(dst)] = {"action": action}
        result["routers"][str(r)] = f
    return result


def optimum(g, demands, state=None):
    return bound.solve(bound.build_model(g, demands, state))["checks"][
        "primal_utilization"
    ]


def path_lp(g, demands, state=None):
    """Independent columns=complete per-pair paths, no state-flow aggregation."""
    edges = [
        (e["id"], a, b)
        for e in g["edges"]
        for a, b in [(e["a"], e["b"]), (e["b"], e["a"])]
    ]
    caps = [e["capacity"] for e in g["edges"] for _ in range(2)]
    network = nx.Graph((e["a"], e["b"]) for e in g["edges"])
    ids = {frozenset((e["a"], e["b"])): e["id"] for e in g["edges"]}
    columns = []
    for i, (s, d, num, den) in enumerate(demands):
        if state is None:
            choices = [
                [(ids[frozenset((a, b))], a, b) for a, b in zip(p, p[1:])]
                for p in nx.all_simple_paths(network, s, d)
            ]
        else:
            choices = [p for p, _ in paths(state, s, "spray", d)]
        for p in choices:
            columns.append((i, num / den, Counter(p)))
    eq = np.zeros((len(demands), len(columns) + 1))
    ub = np.zeros((len(edges), len(columns) + 1))
    for col, (pair, demand, uses) in enumerate(columns):
        eq[pair, col] = 1
        for row, e in enumerate(edges):
            ub[row, col] = uses[e] * demand
    ub[:, -1] = -np.array(caps)
    c = np.zeros(len(columns) + 1)
    c[-1] = 1
    r = linprog(
        c,
        A_eq=eq,
        b_eq=np.ones(len(demands)),
        A_ub=ub,
        b_ub=np.zeros(len(edges)),
        method="highs-ds",
    )
    assert r.success
    return r.fun


class AllocationBoundTests(unittest.TestCase):
    def test_line_and_full_duplex(self):
        g = graph(3, [(0, 1, 2), (1, 2, 1)])
        self.assertAlmostEqual(optimum(g, [(0, 2, 3, 1), (2, 0, 2, 1)]), 3)

    def test_diamond_capacity_weighted_splitting(self):
        g = graph(4, [(0, 1, 1), (1, 3, 1), (0, 2, 3), (2, 3, 3)])
        d = [(0, 3, 4, 1)]
        self.assertAlmostEqual(optimum(g, d), 1)
        self.assertAlmostEqual(optimum(g, d, fib(g, [3])), 1)
        restricted = fib(g, [3], {(0, "spray", 3): [1]})
        self.assertAlmostEqual(optimum(g, d, restricted), 4)

    def test_contexts_cannot_be_recombined(self):
        g = graph(4, [(0, 1, 10), (1, 2, 1), (2, 3, 1), (1, 3, 10)])
        d = [(0, 3, 1, 1), (1, 3, 1, 1)]
        state = fib(g, [3], {(1, "pointing", 3): [2]})
        self.assertAlmostEqual(optimum(g, d, state), 1)
        self.assertAlmostEqual(optimum(g, d), 2 / 11)
        self.assertAlmostEqual(optimum(g, d, state), path_lp(g, d, state))

    def test_shared_capacity_across_destinations(self):
        g = graph(4, [(0, 1, 1), (1, 2, 10), (1, 3, 10)])
        self.assertAlmostEqual(optimum(g, [(0, 2, 2, 1), (0, 3, 3, 1)]), 5)

    def test_invalid_and_failed_forwarding(self):
        g = graph(3, [(0, 1, 1), (1, 2, 1), (0, 2, 1)])
        d = [(0, 2, 1, 1)]
        for kind in ["loop", "wrong", "unreachable", "edge", "missing", "weight"]:
            state = (
                fib(
                    g,
                    [2],
                    {
                        (0, "spray", 2): [1],
                        (1, "pointing", 2): [0],
                        (0, "pointing", 2): [1],
                    },
                )
                if kind == "loop"
                else fib(g, [2])
            )
            f = state["routers"]["0"]
            a = f["spray"]["2"]["action"]
            if kind == "wrong":
                a.update(kind="deliver", host=2)
            elif kind == "unreachable":
                a["kind"] = "unreachable"
            elif kind == "missing":
                del f["spray"]["2"]
            elif kind in ["edge", "weight"]:
                f["groups"][str(a["id"])][0]["link" if kind == "edge" else "weight"] = (
                    999 if kind == "edge" else 0
                )
            with self.subTest(kind=kind), self.assertRaises(bound.ModelError):
                bound.build_model(g, d, state)
        state = fib(g, [2])
        g["edges"][2]["up"] = False
        with self.assertRaisesRegex(bound.ModelError, "invalid_or_failed"):
            bound.build_model(g, d, state)
        self.assertAlmostEqual(optimum(g, d), 1)
        g["nodes"][1]["up"] = False
        with self.assertRaisesRegex(bound.ModelError, "physical_unreachable"):
            bound.build_model(g, d)

    def test_seeded_tiny_graphs_against_path_lp(self):
        rng = random.Random(712)
        for n in range(3, 7):
            for seed in range(3):
                links = [
                    (a, b, rng.randint(1, 5))
                    for a in range(n)
                    for b in range(a + 1, n)
                    if b == a + 1 or rng.random() < 0.45
                ]
                g = graph(n, links)
                d = [
                    (s, t, rng.randint(1, 9), 7)
                    for s in range(n)
                    for t in range(n)
                    if s != t
                ]
                state = fib(g, range(n))
                for f in [None, state]:
                    with self.subTest(n=n, seed=seed, restricted=f is not None):
                        self.assertAlmostEqual(
                            optimum(g, d, f), path_lp(g, d, f), places=7
                        )

    def test_scaling_canonicalization_replay_and_certificate(self):
        g = graph(3, [(0, 1, 2), (1, 2, 3), (0, 2, 1)])
        d = [(0, 2, 2, 1)]
        model = bound.build_model(g, d)
        first = bound.solve(model)
        self.assertEqual(bound.encoded(first), bound.encoded(bound.solve(model)))
        shuffled = copy.deepcopy(g)
        shuffled["nodes"].reverse()
        shuffled["edges"].reverse()
        self.assertEqual(
            bound.digest(model), bound.digest(bound.build_model(shuffled, d))
        )
        self.assertAlmostEqual(optimum(g, [(0, 2, 6, 1)]), 3 * optimum(g, d))
        for edge in shuffled["edges"]:
            edge["capacity"] *= 5
        self.assertAlmostEqual(optimum(shuffled, d), optimum(g, d) / 5)
        broken = copy.deepcopy(first["certificate"])
        broken["x"][-1] = 0
        with self.assertRaisesRegex(ValueError, "certificate rejected"):
            bound.certificate_checks(model, broken)


if __name__ == "__main__":
    unittest.main()
