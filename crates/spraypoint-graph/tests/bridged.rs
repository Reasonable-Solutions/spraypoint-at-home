use spraypoint_graph::*;

#[test]
fn bridged_regular_is_reproducible_with_one_crossing() {
    for n in [16, 32, 64] {
        let fixture = generate("bridged-regular", n, 4, 42).unwrap();
        assert_eq!(fixture, generate("bridged-regular", n, 4, 42).unwrap());
        assert_eq!(fixture.graph.nodes.len(), n as usize);
        assert_eq!(fixture.graph.edges.len(), (n * 2 + 1) as usize);
        let crossing: Vec<_> = fixture
            .graph
            .edges
            .iter()
            .filter(|e| (e.a < n / 2) != (e.b < n / 2))
            .collect();
        assert_eq!(crossing.len(), 1);
        let mut degree = vec![0; n as usize];
        for e in &fixture.graph.edges {
            degree[e.a as usize] += 1;
            degree[e.b as usize] += 1;
        }
        assert_eq!(degree.iter().filter(|&&d| d == 5).count(), 2);
        assert!(degree.iter().all(|&d| d == 4 || d == 5));
    }
    assert!(generate("bridged-regular", 15, 4, 42).is_err());
    let fixture = generate("bridged-regular", 16, 4, 42).unwrap();
    let scores = score(
        &fixture.graph,
        &Budget {
            subsets_max_n: 0,
            ..Default::default()
        },
    )
    .unwrap();
    assert!(scores.connected);
    assert_eq!(scores.edge_connectivity, Score::Exact(1));
    assert_eq!(scores.vertex_connectivity, Score::Exact(1));
}
