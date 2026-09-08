"""Independent pinned NetworkX checks; run inside nix develop after Rust build."""

import argparse
import itertools
import json
import math
import subprocess
import tempfile
from pathlib import Path

import networkx as nx


def exact(score):
    assert score["status"] == "exact", score
    value = score["value"]
    if isinstance(value, dict) and "numerator" in value:
        return value["numerator"] / value["denominator"]
    return value


def check(binary, maximum):
    corpus = b"".join(
        subprocess.check_output(["geng", "-cq", str(n)]) for n in range(2, maximum + 1)
    )
    with tempfile.TemporaryDirectory(prefix="spraypoint-reference-") as temp:
        path = Path(temp) / "graphs.g6"
        path.write_bytes(corpus)
        rows = subprocess.check_output([binary, "score", str(path)])
        sparse = subprocess.check_output(["copyg", "-qs", str(path)])
        sparse_path = Path(temp) / "graphs.s6"
        sparse_path.write_bytes(sparse)
        sparse_rows = subprocess.check_output([binary, "score", str(sparse_path)])
        assert rows == sparse_rows, "nauty sparse6 and graph6 import disagree"
        for engine in ("dense", "sparse", "traces"):
            output = subprocess.check_output(
                [binary, "canonicalize", str(sparse_path), "--engine", engine]
            )
            assert len(set(output.splitlines())) == len(corpus.splitlines())
    count = 0
    for line in rows.splitlines():
        encoding, scores = json.loads(line)
        graph = nx.from_graph6_bytes(encoding.encode())
        n = len(graph)
        assert exact(scores["edge_connectivity"]) == nx.edge_connectivity(graph)
        assert exact(scores["vertex_connectivity"]) == nx.node_connectivity(graph)
        assert exact(scores["diameter"]) == nx.diameter(graph)
        assert math.isclose(
            exact(scores["mean_finite_distance"]),
            nx.average_shortest_path_length(graph),
        )
        expansion = math.inf
        conductance = math.inf
        for k in range(1, n // 2 + 1):
            for subset in itertools.combinations(graph, k):
                complement = set(graph) - set(subset)
                cut = nx.cut_size(graph, subset, complement)
                expansion = min(expansion, cut / k)
                conductance = min(
                    conductance,
                    cut / min(nx.volume(graph, subset), nx.volume(graph, complement)),
                )
        assert math.isclose(exact(scores["edge_expansion"]), expansion)
        assert math.isclose(exact(scores["conductance"]), conductance)
        expected_nodes = nx.betweenness_centrality(graph, normalized=False)
        for node, rational in exact(scores["node_betweenness"]).items():
            assert math.isclose(
                rational["numerator"] / rational["denominator"],
                expected_nodes[int(node)],
                abs_tol=1e-12,
            )
        edge_order = sorted((min(a, b), max(a, b)) for a, b in graph.edges())
        expected_edges = nx.edge_betweenness_centrality(graph, normalized=False)
        for index, rational in exact(scores["edge_betweenness"]).items():
            assert math.isclose(
                rational["numerator"] / rational["denominator"],
                expected_edges[edge_order[int(index)]],
                abs_tol=1e-12,
            )
        for pair in exact(scores["pair_diversity"]):
            a, b = pair["a"], pair["b"]
            assert pair["edge_disjoint"] == nx.edge_connectivity(graph, a, b)
            assert pair["vertex_disjoint"] == nx.node_connectivity(graph, a, b)
        count += 1
    print(json.dumps({"graphs_cross_checked": count, "networkx": nx.__version__}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", default="target/debug/spraypoint-experiments")
    parser.add_argument("--max-n", type=int, default=6)
    args = parser.parse_args()
    check(args.binary, args.max_n)
