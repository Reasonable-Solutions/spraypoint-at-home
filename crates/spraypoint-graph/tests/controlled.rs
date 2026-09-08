use spraypoint_graph::*;

#[test]
fn controlled_invariants_and_replay() {
    for (n, d) in [(8, 3), (12, 4), (16, 6), (24, 8)] {
        for seed in 0..8 {
            let rows = controlled_graphs(n, d, seed).unwrap();
            assert_eq!(
                json(&rows).unwrap(),
                json(&controlled_graphs(n, d, seed).unwrap()).unwrap()
            );
            assert_eq!(rows.len(), 4);
            for row in rows {
                let g = row.graph.unwrap();
                assert_eq!(g.nodes.len(), n as usize);
                assert_eq!(g.edges.len(), (n * d / 2) as usize);
                assert!(g.active().connected());
                assert!(g.active().adjacency.iter().all(|a| a.len() == d as usize));
                if row.family.ends_with("modular") {
                    let crossing = g
                        .edges
                        .iter()
                        .filter(|e| (e.a < n / 2) != (e.b < n / 2))
                        .count();
                    assert_eq!(
                        crossing,
                        if row.family == "weakly-modular" {
                            2
                        } else {
                            2.max(2 * (n * d).div_ceil(32)) as usize
                        }
                    );
                }
            }
        }
    }
}

#[test]
fn invalid_halves_and_degenerate_alias_are_explicit() {
    let rows = controlled_graphs(8, 6, 1).unwrap();
    assert!(rows[..2].iter().all(|r| r.graph.is_ok()));
    assert!(rows[2..].iter().all(|r| r.graph.is_err()));
    let rows = controlled_graphs(8, 3, 1).unwrap();
    assert_eq!(rows[2].graph, rows[3].graph);
    assert!(controlled_graphs(7, 3, 0).is_err());
    assert!(controlled_graphs(8, 8, 0).is_err());
}
