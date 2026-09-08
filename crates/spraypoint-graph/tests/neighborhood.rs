use proptest::prelude::*;
use spraypoint_graph::*;

#[test]
fn hand_checked_closed_neighborhood_deletion() {
    let path = Network::from_edges(5, &[(0, 1), (1, 2), (2, 3), (3, 4)]).unwrap();
    let profiles = neighborhood_profiles(&path).unwrap();
    let center = &profiles[2];
    assert_eq!(
        center
            .residual_components
            .iter()
            .map(|c| c.nodes.clone())
            .collect::<Vec<_>>(),
        vec![vec![0], vec![4]]
    );
    assert_eq!(center.boundary_neighbors[&1], vec![0]);
    assert_eq!(center.boundary_neighbors[&3], vec![4]);
    assert_eq!(profiles[0].residual_components[0].nodes, vec![2, 3, 4]);
    let complete = generate("complete", 5, 4, 0).unwrap().graph;
    assert!(neighborhood_profiles(&complete)
        .unwrap()
        .iter()
        .all(|p| p.residual_components.is_empty()));
    let disconnected = path.fail(&[Failure::Node(2)]).unwrap();
    assert!(neighborhood_profiles(&disconnected)
        .unwrap()
        .iter()
        .all(|p| p.residual_components.is_empty()));
}

fn signature(p: &NeighborhoodProfile) -> Vec<u8> {
    let mut sizes: Vec<_> = p.boundary_neighbors.values().map(Vec::len).collect();
    sizes.sort();
    let mut components: Vec<_> = p
        .residual_components
        .iter()
        .map(|c| (c.nodes.len(), c.distance_histogram.clone()))
        .collect();
    components.sort();
    json(&(&p.distance_histogram, sizes, components)).unwrap()
}

proptest! {
    #![proptest_config(ProptestConfig::with_cases(64))]
    #[test]
    fn profiles_preserve_relabeling_and_match_physical_deletion(n in 2u32..12, seed in any::<u64>()) {
        let graph = generate("connected-random", n, 3.min(n-1), seed).unwrap().graph;
        let mut renamed = graph.clone();
        let rename = |id| 1000 + 3 * (n - 1 - id);
        for node in &mut renamed.nodes { node.id = rename(node.id); }
        for edge in &mut renamed.edges { edge.a = rename(edge.a); edge.b = rename(edge.b); }
        let before = neighborhood_profiles(&graph).unwrap();
        let after = neighborhood_profiles(&renamed).unwrap();
        for p in before {
            let q = after.iter().find(|q| q.router == rename(p.router)).unwrap();
            prop_assert_eq!(signature(&p), signature(q));
            let failures: Vec<_> = std::iter::once(p.router).chain(p.boundary_neighbors.keys().copied()).map(Failure::Node).collect();
            let deleted = graph.fail(&failures).unwrap().active();
            let actual: std::collections::BTreeSet<_> = p.residual_components.iter().flat_map(|c| c.nodes.iter().copied()).collect();
            prop_assert_eq!(actual, deleted.ids.iter().copied().collect());
            for c in p.residual_components {
                let index = deleted.ids.iter().position(|id| *id == c.nodes[0]).unwrap();
                let reachable: Vec<_> = deleted.distances(index).iter().enumerate().filter(|(_,d)| d.is_some()).map(|(i,_)| deleted.ids[i]).collect();
                prop_assert_eq!(c.nodes, reachable);
            }
        }
    }
}
