use proptest::prelude::*;
use spraypoint_experiments::{campaign, obstruction};
use spraypoint_graph as graph;

#[test]
fn witness_flags_and_negative_slack_do_not_claim_impossibility() {
    let config = campaign::Config::new(8, "test".into(), "test".into());
    let high: campaign::CatalogRow = serde_json::from_str(include_str!(
        "../../../docs/sweeps/small-v1/witnesses/high-catalog.json"
    ))
    .unwrap();
    let low: campaign::CatalogRow = serde_json::from_str(include_str!(
        "../../../docs/sweeps/small-v1/witnesses/low-catalog.json"
    ))
    .unwrap();
    let high = obstruction::audit(&high, &config).unwrap();
    let low = obstruction::audit(&low, &config).unwrap();
    assert!(!high.risks.iter().any(|r| r.shallow_choice_risk));
    assert!(low.risks.iter().any(|r| r.shallow_choice_risk));
    assert!(high.trials.iter().all(|t| t.error.is_none()));
    assert!(high
        .trials
        .iter()
        .flat_map(|t| &t.slack)
        .any(|s| s.inner_outer_balance < 0 && s.inner_nonempty_margin == Some(0)));
    assert!(high
        .trials
        .iter()
        .flat_map(|t| &t.slack)
        .any(|s| s.waypoint_choice_slack.values().any(|v| *v < 0)));
}

#[test]
fn population_counterexamples_separate_leaves_risk_and_slack() {
    let config = campaign::Config::new(8, "test".into(), "test".into());
    let leafless: campaign::CatalogRow = serde_json::from_str(include_str!(
        "../../../docs/sweeps/small-v1/obstruction/leafless_failure-catalog.json"
    ))
    .unwrap();
    assert!(!leafless.scores.degrees.contains_key(&1));
    assert!(obstruction::audit(&leafless, &config)
        .unwrap()
        .trials
        .iter()
        .any(|t| t.error.is_some()));
    let path: campaign::CatalogRow = serde_json::from_str(include_str!(
        "../../../docs/sweeps/small-v1/obstruction/risk_without_observed_failure-catalog.json"
    ))
    .unwrap();
    let observed = obstruction::audit(&path, &config).unwrap();
    assert!(observed.risks.iter().any(|r| r.shallow_choice_risk));
    assert!(observed.trials.iter().all(|t| t.error.is_none()));
    // On P5 every parent has at most one candidate; there is no seed-dependent
    // choice. Flagged risk here cannot be interpreted as eventual rejection.
    assert!(observed
        .trials
        .iter()
        .flat_map(|t| &t.slack)
        .flat_map(|s| s.waypoint_choice_slack.values())
        .all(|v| *v <= 0));
}

proptest! {
    #![proptest_config(ProptestConfig::with_cases(48))]
    #[test]
    fn necessary_flags_cover_generated_rejections(n in 2u32..11, seed in any::<u64>()) {
        let network = graph::generate("connected-random", n, 3.min(n-1), seed).unwrap().graph;
        let row = campaign::CatalogRow {
            id: network.digest().unwrap(), shape: graph::to_graph6(&network).unwrap(),
            scores: graph::score(&network, &graph::Budget { subsets_max_n: 0, pairwise_max_n: 0, spectral_max_n: 0, witnesses: false }).unwrap(),
            graph: network, origins: vec![], deep: false,
        };
        let mut config = campaign::Config::new(n, "test".into(), "test".into());
        config.routing_seeds = vec![seed];
        let result = obstruction::audit(&row, &config).unwrap();
        prop_assert_eq!(result.trials.len(), 1);
        if result.trials[0].error.is_some() {
            prop_assert!(result.risks.iter().any(|r| r.shallow_choice_risk));
        }
    }
}
