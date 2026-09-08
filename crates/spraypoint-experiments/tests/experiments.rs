use proptest::prelude::*;
use spraypoint_core::{calculate_with_policy, ConstructionPolicy, Params, Strategy};
use spraypoint_experiments::*;
use spraypoint_graph as graph;

fn case(family: &str, n: u32, p: usize, h: usize, l: usize) -> Case {
    let graph = graph::generate(family, n, 3.min(n - 1), 42).unwrap().graph;
    let (_, hosts) = adapt(&graph).unwrap();
    let flows = spraypoint_sim::all_pairs(&hosts, 16);
    let count = flows.len();
    Case {
        version: 1,
        graph,
        routing: Routing::Spraypoint,
        policy: ConstructionPolicy::BoundedSmallV1,
        params: Params {
            p,
            h,
            levels: Some(l),
            design_degree: 3,
        },
        routing_seed: 42,
        flow_seed: 13,
        endpoints: hosts.iter().map(|h| h.id).collect(),
        flows,
        failures: vec![],
        demand_scale: graph::Rational::new(n as u128, count as u128),
        path_budget: 100000,
        packing_budget: 1000000,
    }
}
#[test]
fn strict_compatibility_and_bounded_endpoints() {
    let tiny = case("two-router", 2, 2, 2, 4);
    let mut tiny = tiny;
    tiny.params.levels = Some(2);
    let result = run(&tiny).unwrap();
    assert!(result.calculation.is_ok());
    assert!(result
        .measurement
        .unwrap()
        .flow_results
        .iter()
        .all(|r| r.hop_count == 1));
    tiny.policy = ConstructionPolicy::Strict;
    assert!(run(&tiny).unwrap().calculation.is_err());
    let complete = run(&case("complete", 8, 7, 7, 7)).unwrap();
    assert!(complete.calculation.is_ok());
    for family in ["ring", "cube", "bottleneck", "complete"] {
        for seed in 0..20 {
            let mut c = case(family, 8, 1, 2, 1);
            c.routing_seed = seed;
            let (topology, hosts) = adapt(&c.graph).unwrap();
            if let Ok(strict) = calculate_with_policy(
                &topology,
                &hosts,
                seed,
                &Strategy::Spraypoint { params: c.params },
                ConstructionPolicy::Strict,
            ) {
                let bounded = calculate(&c, &c.graph).unwrap();
                assert_eq!(strict.forwarding, bounded.forwarding);
            }
        }
    }
}
#[test]
fn failures_recovery_and_determinism() {
    let mut c = case("cube", 8, 2, 2, 1);
    let expected = graph::json(&run(&c).unwrap()).unwrap();
    for _ in 0..100 {
        assert_eq!(graph::json(&run(&c).unwrap()).unwrap(), expected);
    }
    for failures in c
        .graph
        .singles()
        .into_iter()
        .chain(c.graph.doubles(Some(8), 42))
    {
        c.failures = failures;
        let result = run(&c).unwrap();
        if result.calculation.is_ok() {
            assert_eq!(result.restoration_matches, Some(true));
            let m = result.measurement.unwrap();
            assert_eq!(m.reachable_demand, m.delivered_demand);
        }
    }
}
#[test]
fn baselines_and_permitted_vs_sampled() {
    let mut c = case("routing-diamond", 4, 2, 2, 0);
    for routing in [Routing::SpfSingle, Routing::SpfEcmp, Routing::Spraypoint] {
        c.routing = routing.clone();
        let result = run(&c).unwrap();
        let m = result.measurement.unwrap();
        assert!(m
            .pairs
            .iter()
            .all(|p| p.sampled_paths <= p.permitted.path_count));
        if routing == Routing::SpfSingle {
            assert!(m.pairs.iter().all(|p| p.permitted.path_count == 1));
        } else {
            assert!(m.pairs.iter().any(|p| p.sampled_paths > 1));
        }
    }
}

#[test]
fn bounded_policy_can_still_report_unsupported() {
    let mut c = case("path", 7, 1, 1, 1);
    c.graph =
        graph::Network::from_edges(7, &[(0, 1), (0, 2), (1, 3), (2, 4), (1, 5), (5, 6)]).unwrap();
    assert!((0..100).any(|seed| {
        c.routing_seed = seed;
        matches!(
            calculate(&c, &c.graph),
            Err(spraypoint_core::CalculationError::Unsupported { .. })
        )
    }));
}

#[test]
fn cross_process_replay_and_checkpoint_resume() {
    use std::{fs, process::Command};
    let root =
        std::env::temp_dir().join(format!("spraypoint-experiment-test-{}", std::process::id()));
    fs::create_dir(&root).unwrap();
    let c = case("routing-diamond", 4, 2, 2, 0);
    let file = root.join("case.json");
    fs::write(&file, graph::json(&c).unwrap()).unwrap();
    let execute = |command| {
        let output = Command::new(env!("CARGO_BIN_EXE_spraypoint-experiments"))
            .arg(command)
            .arg(&file)
            .output()
            .unwrap();
        assert!(
            output.status.success(),
            "{}",
            String::from_utf8_lossy(&output.stderr)
        );
        output.stdout
    };
    let expected = execute("run");
    assert_eq!(execute("replay"), expected);
    let _: ResultRow = serde_json::from_slice(&expected).unwrap();
    let mut config = campaign::Config::new(3, "test-revision".into(), "test-source".into());
    config.routing_seeds = vec![0];
    config.include_named = false;
    config.graphs_per_stratum = 0;
    let first = root.join("first");
    let second = root.join("second");
    campaign::prepare(&first, &config).unwrap();
    campaign::prepare(&second, &config).unwrap();
    campaign::execute(&first, Some(1)).unwrap();
    campaign::execute(&first, None).unwrap();
    campaign::execute(&second, None).unwrap();
    assert_eq!(
        fs::read(first.join("observations.jsonl")).unwrap(),
        fs::read(second.join("observations.jsonl")).unwrap()
    );
    assert_eq!(
        fs::read(first.join("summary.json")).unwrap(),
        fs::read(second.join("summary.json")).unwrap()
    );
    // Only this test's freshly created directory is removed.
    fs::remove_dir_all(root).unwrap();
}
proptest! {
    #![proptest_config(ProptestConfig::with_cases(60))]
    #[test]
    fn generated_reachable_flows_or_explicit_unsupported(n in 2u32..10,seed in any::<u64>(),failures in prop::collection::vec(0usize..40,0..4)) {
        let mut c=case("path",n,2,2,1); c.graph=graph::generate("connected-random",n,3.min(n-1),seed).unwrap().graph; c.routing_seed=seed;
        c.failures=failures.iter().map(|f| graph::Failure::Edge(c.graph.edges[*f%c.graph.edges.len()].id)).collect();
        let result=run(&c).unwrap(); if let Some(m)=result.measurement { prop_assert_eq!(m.delivered_demand,m.reachable_demand); }
    }
}
