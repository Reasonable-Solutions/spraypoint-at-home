"""Independent NetworkX check of every archived neighborhood-deletion profile."""

import argparse
import json
from collections import Counter
from pathlib import Path

import networkx as nx


def check(catalog_path, audit_path):
    with catalog_path.open() as source:
        graphs = {row["id"]: row["graph"] for row in map(json.loads, source)}
    checked = 0
    seen = set()
    with audit_path.open() as source:
        for row in map(json.loads, source):
            graph = graphs[row["graph_id"]]
            seen.add(row["graph_id"])
            active = {n["id"] for n in graph["nodes"] if n["up"]}
            g = nx.Graph()
            g.add_nodes_from(sorted(active))
            g.add_edges_from(
                (e["a"], e["b"])
                for e in graph["edges"]
                if e["up"] and e["a"] in active and e["b"] in active
            )
            assert {p["router"] for p in row["profiles"]} == active
            for profile in row["profiles"]:
                t = profile["router"]
                distances = nx.single_source_shortest_path_length(g, t)
                residual = {v for v, d in distances.items() if d >= 2}
                components = sorted(
                    sorted(c) for c in nx.connected_components(g.subgraph(residual))
                )
                assert components == sorted(
                    c["nodes"] for c in profile["residual_components"]
                )
                assert {
                    str(k): v for k, v in Counter(distances.values()).items()
                } == profile["distance_histogram"]
                assert {str(u): sorted(set(g[u]) & residual) for u in g[t]} == profile[
                    "boundary_neighbors"
                ]
                for component in profile["residual_components"]:
                    assert {
                        str(k): v
                        for k, v in Counter(
                            distances[v] for v in component["nodes"]
                        ).items()
                    } == component["distance_histogram"]
                checked += 1
    assert seen == set(graphs)
    return {"graphs": len(seen), "profiles": checked, "networkx": nx.__version__}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog", type=Path)
    parser.add_argument("audit", type=Path)
    args = parser.parse_args()
    print(json.dumps(check(args.catalog, args.audit), sort_keys=True))
