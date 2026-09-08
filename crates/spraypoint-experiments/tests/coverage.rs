use proptest::prelude::*;
use spraypoint_experiments::{campaign, obstruction::*};
use spraypoint_graph as graph;
use std::collections::BTreeSet;

fn profiles(text: &str) -> Vec<graph::NeighborhoodProfile> {
    let row: campaign::CatalogRow = serde_json::from_str(text).unwrap();
    graph::neighborhood_profiles(&row.graph).unwrap()
}

#[test]
fn forced_path_components_are_not_avoidable_but_witness_traps_are() {
    let path = profiles(include_str!(
        "../../../docs/sweeps/small-v1/obstruction/risk_without_observed_failure-catalog.json"
    ));
    assert!(path.iter().any(|p| risk(p).shallow_choice_risk));
    assert!(!path
        .iter()
        .any(|p| coverage_risk(p).avoidable_component_risk));
    let center = coverage_risk(path.iter().find(|p| p.router == 2).unwrap());
    assert_eq!(center.omissions.len(), 2);
    assert!(center
        .omissions
        .iter()
        .all(|o| o.blocking_parents.len() == 1 && o.minimum_choice_slack == Some(-1)));
    let low = profiles(include_str!(
        "../../../docs/sweeps/small-v1/witnesses/low-catalog.json"
    ));
    for destination in [6, 7] {
        assert!(
            coverage_risk(low.iter().find(|p| p.router == destination).unwrap())
                .avoidable_component_risk
        );
    }
}

// Independent small finite-set reference, not a dataplane or routing strategy.
// Enumerate every one-candidate-per-active-parent union, without hash choices.
fn possible_unions(profile: &graph::NeighborhoodProfile) -> BTreeSet<BTreeSet<u32>> {
    let mut sets = BTreeSet::from([BTreeSet::new()]);
    for choices in profile
        .boundary_neighbors
        .values()
        .filter(|v| !v.is_empty())
    {
        sets = sets
            .iter()
            .flat_map(|set| {
                choices.iter().map(move |v| {
                    let mut selected = set.clone();
                    selected.insert(*v);
                    selected
                })
            })
            .collect();
    }
    sets
}

proptest! {
    #![proptest_config(ProptestConfig::with_cases(64))]
    #[test]
    fn refinement_is_necessary_for_every_small_candidate_union(n in 2u32..8, seed in any::<u64>()) {
        let network = graph::generate("connected-random", n, 3.min(n-1), seed).unwrap().graph;
        for profile in graph::neighborhood_profiles(&network).unwrap() {
            let refined = coverage_risk(&profile);
            prop_assert!(!refined.avoidable_component_risk || refined.shallow_choice_risk);
            let residual: BTreeSet<_> = profile.residual_components.iter().flat_map(|c| c.nodes.iter().copied()).collect();
            for selected in possible_unions(&profile) {
                if selected.is_empty() || selected == residual { continue; }
                let whole_components = profile.residual_components.iter().all(|c| {
                    let count = c.nodes.iter().filter(|v| selected.contains(v)).count();
                    count == 0 || count == c.nodes.len()
                });
                if whole_components {
                    prop_assert!(refined.avoidable_component_risk, "{profile:?}");
                }
            }
            // Reordering a serialized profile does not change decision or blockers.
            let mut reordered = profile.clone();
            for neighbors in reordered.boundary_neighbors.values_mut() { neighbors.reverse(); }
            prop_assert_eq!(coverage_risk(&reordered), refined);
        }
    }
}
