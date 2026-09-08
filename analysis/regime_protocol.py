"""Frozen factorial design. No routing, measurement or outcome-based selection."""

import copy
import hashlib
import itertools
from collections import Counter

import networkx as nx

from joint_maximum_campaign import encoded

FAMILIES = ["short-switch", "long-switch", "weakly-modular", "moderately-modular"]
STATES = ["intact", "edge-after", "node-before", "node-after"]
CONTROLS = ["uniform", "derangement", "sixteen", "elephant80"]


def digest(value):
    return hashlib.sha256(encoded(value)).hexdigest()


def seed(config, *labels):
    return int.from_bytes(
        hashlib.sha256(encoded(["regime-v1", config["master_seed"], *labels])).digest()[
            :8
        ],
        "little",
    )


def validate(config):
    keys = {
        "version",
        "profile",
        "master_seed",
        "sizes",
        "degrees",
        "discovery_lineages",
        "validation_lineages",
        "routing_seeds",
        "workloads",
        "draws_per_mode",
        "bootstrap_replicates",
        "practical_ratio",
        "workers",
    }
    if (
        set(config) != keys
        or config["version"] != 1
        or config["profile"] not in ["full", "smoke"]
    ):
        raise ValueError("invalid regime protocol")
    for name, low, high in [("sizes", 8, 256), ("degrees", 3, 8)]:
        values = config[name]
        if (
            not values
            or values != sorted(set(values))
            or any(type(x) is not int or not low <= x <= high for x in values)
        ):
            raise ValueError(f"invalid {name}")
    for name, maximum in [
        ("discovery_lineages", 16),
        ("validation_lineages", 16),
        ("routing_seeds", 16),
        ("workloads", 16),
        ("draws_per_mode", 4096),
        ("bootstrap_replicates", 10000),
        ("workers", 16),
    ]:
        if type(config[name]) is not int or not 1 <= config[name] <= maximum:
            raise ValueError(f"invalid {name}")
    if (
        type(config["master_seed"]) is not int
        or not 0 <= config["master_seed"] < 2**64
        or config["practical_ratio"] != 0.95
    ):
        raise ValueError("invalid seed or practical margin")


def smoke(config):
    return config | {
        "profile": "smoke",
        "sizes": [8],
        "degrees": [3],
        "discovery_lineages": 1,
        "validation_lineages": 1,
        "routing_seeds": 2,
        "workloads": 2,
        "draws_per_mode": 4,
        "bootstrap_replicates": 50,
    }


def parameters(config, degree):
    if config["profile"] == "smoke":
        return [(1, 1, 0), (2, 2, 1)]
    values = sorted({1, 2, min(4, degree), degree})
    return [
        (p, h, ell)
        for p, h in itertools.product(values, repeat=2)
        for ell in [0, 1, 2, 3, None]
        if ell is not None or p >= 2
    ]


def param_key(params):
    return f"p{params[0]}-h{params[1]}-l{'auto' if params[2] is None else params[2]}"


def sampling(config, cohort):
    return [
        {
            "mode": mode,
            "master_seed": 0
            if mode == "hash"
            else seed(config, cohort, "reference-master"),
            "seeds": sorted(
                seed(config, cohort, mode, i) for i in range(config["draws_per_mode"])
            ),
        }
        for mode in ["hash", "independent"]
    ]


def network(graph):
    g = nx.Graph()
    g.add_nodes_from(n["id"] for n in graph["nodes"])
    for e in graph["edges"]:
        if (
            not e["up"]
            or e["a"] == e["b"]
            or g.has_edge(e["a"], e["b"])
            or e["capacity"] != 1000
            or e["cost"] != 1
        ):
            raise ValueError("regime requires intact simple uniform graph")
        g.add_edge(e["a"], e["b"], id=e["id"])
    if any(not n["up"] for n in graph["nodes"]) or not nx.is_connected(g):
        raise ValueError("invalid regime graph")
    return g


def failures(graph, failure_seed):
    g = network(graph)
    result = {}
    for kind, items in [("edge", graph["edges"]), ("node", graph["nodes"])]:
        eligible, excluded = [], []
        for item in items:
            survivor = g.copy()
            if kind == "node":
                survivor.remove_node(item["id"])
            else:
                survivor.remove_edge(item["a"], item["b"])
            (
                eligible
                if len(survivor) > 1 and nx.is_connected(survivor)
                else excluded
            ).append(item["id"])
        chosen = (
            min(eligible, key=lambda i: (digest([failure_seed, kind, i]), i))
            if eligible
            else None
        )
        result[kind] = {
            "selected": chosen,
            "eligible": sorted(eligible),
            "excluded_disconnecting": sorted(excluded),
        }
    return result


def materialize(case, state, failure):
    c = copy.deepcopy(case)
    if state == "intact":
        return c
    kind = "edge" if state == "edge-after" else "node"
    target = failure[kind]["selected"]
    if target is None:
        return None
    if kind == "node":
        c["endpoints"] = [n for n in c["endpoints"] if n != target]
        c["flows"] = [
            f for f in c["flows"] if f["src"] != target and f["dst"] != target
        ]
    if state == "node-after":
        c["graph"]["nodes"] = [n for n in c["graph"]["nodes"] if n["id"] != target]
        c["graph"]["edges"] = [
            e for e in c["graph"]["edges"] if e["a"] != target and e["b"] != target
        ]
    elif state == "edge-after":
        c["graph"]["edges"] = [e for e in c["graph"]["edges"] if e["id"] != target]
    return c


def traffic_request(config, graph, cohort, index, profile="primary"):
    if profile not in ["primary", *CONTROLS]:
        raise ValueError("unknown traffic profile")
    return {
        "version": 1,
        "graph": graph,
        "pattern": "permutation-derangement-v1"
        if profile == "derangement"
        else "permutation",
        "traffic_seed": seed(config, cohort, "mapping", index),
        "pair_seed": None
        if profile == "uniform"
        else seed(config, cohort, "placement", index),
        "size_seed": seed(config, cohort, "elephant", index),
        "flow_ids": 16 if profile == "sixteen" else 4,
        "sizes": "elephant80" if profile == "elephant80" else "equal",
    }


def validate_traffic(case, request):
    flows = case["flows"]
    pairs = Counter((f["src"], f["dst"]) for f in flows)
    ids = {n["id"] for n in request["graph"]["nodes"]}
    if (
        case["graph"] != request["graph"]
        or len(pairs) != len(ids)
        or set(a for a, _ in pairs) != ids
        or set(b for _, b in pairs) != ids
    ):
        raise ValueError("traffic is not an all-host permutation")
    if any(a == b or count != request["flow_ids"] for (a, b), count in pairs.items()):
        raise ValueError("self flow or wrong flow count")
    if len({f["flow_id"] for f in flows}) != len(flows) or any(
        f["demand"] <= 0 for f in flows
    ):
        raise ValueError("invalid flow identities/demands")
    if (
        sum(f["demand"] for f in flows) * case["demand_scale"]["numerator"]
        != len(ids) * case["demand_scale"]["denominator"]
    ):
        raise ValueError("incorrect offered-demand normalization")
