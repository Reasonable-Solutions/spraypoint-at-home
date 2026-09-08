use proptest::prelude::*;
use spraypoint_graph::*;
use std::collections::BTreeSet;

fn scores(family: &str, n: u32) -> Scores {
    score(
        &generate(family, n, 3, 42).unwrap().graph,
        &Budget {
            witnesses: true,
            ..Default::default()
        },
    )
    .unwrap()
}
#[test]
fn known_tiny_scores() {
    let path = scores("path", 4);
    assert_eq!(path.diameter, Score::Exact(3));
    assert_eq!(path.mean_finite_distance, Score::Exact(Rational::new(5, 3)));
    assert_eq!(path.edge_connectivity, Score::Exact(1));
    assert_eq!(path.vertex_connectivity, Score::Exact(1));
    assert_eq!(path.edge_expansion, Score::Exact(Rational::new(1, 2)));
    assert_eq!(path.conductance, Score::Exact(Rational::new(1, 3)));
    if let Score::Exact(nodes) = path.node_betweenness {
        assert_eq!(nodes[&1], Rational::new(2, 1));
        assert_eq!(nodes[&0], Rational::new(0, 1));
    } else {
        panic!();
    }
    for n in 2..9 {
        let complete = scores("complete", n);
        assert_eq!(complete.edge_connectivity, Score::Exact((n - 1) as usize));
        assert_eq!(complete.vertex_connectivity, Score::Exact((n - 1) as usize));
        assert_eq!(
            complete.edge_expansion,
            Score::Exact(Rational::new(n.div_ceil(2) as u128, 1))
        );
        assert!(
            (complete.spectrum.unwrap().normalized_laplacian_lambda2 - n as f64 / (n - 1) as f64)
                .abs()
                < 1e-10
        );
    }
    let ring = scores("ring", 4);
    assert_eq!(ring.edge_connectivity, Score::Exact(2));
    assert_eq!(ring.vertex_connectivity, Score::Exact(2));
    assert_eq!(ring.edge_expansion, Score::Exact(Rational::new(1, 1)));
    assert_eq!(scores("routing-diamond", 4).m, 4);
    assert_eq!(scores("diamond-k4-minus-edge", 4).m, 5);
    assert_eq!(scores("bottleneck", 8).edge_connectivity, Score::Exact(1));
    let mut isolated = generate("path", 3, 0, 0).unwrap().graph;
    isolated.nodes.push(Node { id: 99, up: true });
    let s = score(&isolated, &Budget::default()).unwrap();
    assert!(!s.connected);
    assert_eq!(s.unreachable_pairs, 3);
    assert_eq!(s.edge_expansion, Score::Exact(Rational::new(0, 1)));
    assert_eq!(s.vertex_connectivity, Score::Exact(0));
    assert!(matches!(
        score(&Network::from_edges(1, &[]).unwrap(), &Budget::default())
            .unwrap()
            .edge_connectivity,
        Score::Unavailable(_)
    ));
}
#[test]
fn codecs_known_examples_and_rejections() {
    let graph = Network::from_edges(5, &[(0, 2), (0, 4), (1, 3), (3, 4)]).unwrap();
    assert_eq!(to_graph6(&graph).unwrap(), "DQc");
    assert_eq!(from_graph6("DQc").unwrap(), graph);
    let sparse = Network::from_edges(7, &[(0, 1), (0, 2), (1, 2), (5, 6)]).unwrap();
    assert_eq!(from_compact(":Fa@x^").unwrap(), sparse);
    assert_eq!(to_sparse6(&sparse).unwrap(), ":Fa@x^");
    assert!(Network::from_edges(2, &[(0, 1), (1, 0)]).is_err());
    assert!(Network::from_edges(2, &[(0, 0)]).is_err());
    assert!(from_graph6("D").is_err());
    assert!(from_compact(";a").is_err());
    for n in [0, 1, 2, 4, 8, 16, 63, 64, 128, 256] {
        let g = Network::from_edges(
            n,
            &(1..n.saturating_sub(1))
                .map(|i| (i - 1, i))
                .collect::<Vec<_>>(),
        )
        .unwrap();
        assert_eq!(from_compact(&to_sparse6(&g).unwrap()).unwrap(), g);
        assert_eq!(from_graph6(&to_graph6(&g).unwrap()).unwrap(), g);
    }
}
#[test]
fn pinned_nauty_census_and_canonical_labels() {
    // Explicitly part of the Nix development/test environment, not optional.
    for (n, expected) in [
        (2, 1),
        (3, 2),
        (4, 6),
        (5, 21),
        (6, 112),
        (7, 853),
        (8, 11117),
    ] {
        let graphs = census(n, None, None, None).unwrap();
        assert_eq!(graphs.len(), expected);
        let shapes = canonical_shapes(&graphs).unwrap();
        assert_eq!(shapes.iter().collect::<BTreeSet<_>>().len(), expected);
        for graph in graphs {
            assert_eq!(from_compact(&to_sparse6(&graph).unwrap()).unwrap(), graph);
        }
    }
    let g = generate("cube", 8, 3, 0).unwrap().graph;
    let mut relabeled = g.clone();
    for node in &mut relabeled.nodes {
        node.id = 7 - node.id;
    }
    for e in &mut relabeled.edges {
        e.a = 7 - e.a;
        e.b = 7 - e.b;
    }
    let shapes = canonical_shapes(&[g, relabeled]).unwrap();
    assert_eq!(shapes[0], shapes[1]);
}
fn check_witnesses(g: &Network, pairs: &[PairDiversity]) {
    let edges: BTreeSet<_> = g
        .edges
        .iter()
        .filter(|e| e.up)
        .map(|e| (e.a.min(e.b), e.a.max(e.b)))
        .collect();
    for pair in pairs {
        for (paths, vertex, count) in [
            (&pair.edge_paths, false, pair.edge_disjoint),
            (&pair.vertex_paths, true, pair.vertex_disjoint),
        ] {
            assert_eq!(paths.len(), count);
            let mut used_edges = BTreeSet::new();
            let mut used_nodes = BTreeSet::new();
            for path in paths {
                assert_eq!(path.first(), Some(&pair.a));
                assert_eq!(path.last(), Some(&pair.b));
                assert_eq!(path.iter().collect::<BTreeSet<_>>().len(), path.len());
                for p in path.windows(2) {
                    let e = (p[0].min(p[1]), p[0].max(p[1]));
                    assert!(edges.contains(&e));
                    assert!(used_edges.insert(e));
                }
                if vertex {
                    for node in &path[1..path.len() - 1] {
                        assert!(used_nodes.insert(node));
                    }
                }
            }
        }
    }
}
proptest! {
    #![proptest_config(ProptestConfig::with_cases(80))]
    #[test]
    fn scores_relabel_failures_and_valid_witnesses(n in 2u32..10,seed in any::<u64>(),removed in any::<usize>()) {
        let g=generate("connected-random",n,3.min(n-1),seed).unwrap().graph; let s=score(&g,&Budget { witnesses:true,..Default::default() }).unwrap();
        if let Score::Exact(pairs)=&s.pair_diversity { check_witnesses(&g,pairs); }
        let mut relabeled=g.clone(); for node in &mut relabeled.nodes { node.id=n-1-node.id; } for e in &mut relabeled.edges { e.a=n-1-e.a; e.b=n-1-e.b; }
        let r=score(&relabeled,&Budget::default()).unwrap(); prop_assert_eq!(s.edge_expansion,r.edge_expansion); prop_assert_eq!(s.conductance,r.conductance); prop_assert_eq!(&s.edge_connectivity,&r.edge_connectivity); prop_assert_eq!(s.vertex_connectivity,r.vertex_connectivity); prop_assert_eq!(s.distance_histogram,r.distance_histogram);
        let failed=g.fail(&[Failure::Edge(g.edges[removed%g.edges.len()].id)]).unwrap(); let f=score(&failed,&Budget::default()).unwrap();
        if let (Score::Exact(a),Score::Exact(b))=(s.edge_connectivity,f.edge_connectivity) { prop_assert!(b<=a); }
        prop_assert_eq!(g.digest().unwrap(),g.fail(&[]).unwrap().digest().unwrap());
    }
}
