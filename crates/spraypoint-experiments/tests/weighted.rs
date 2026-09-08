use spraypoint_experiments::{allocation, weighted::*, *};
use spraypoint_graph as graph;

fn request() -> Request {
    Request {
        version: 1,
        allocation: allocation::Request {
            version: 1,
            graph: graph::generate("routing-diamond", 4, 2, 0).unwrap().graph,
            routing_seeds: vec![42],
            traffic_seeds: vec![909],
            flow_seeds: vec![271828],
            flow_counts: vec![1, 4, 16],
            include_construction: false,
        },
        size_seeds: vec![12345, 67890],
        pair_seeds: vec![],
        edge_local: false,
        routing_variance: false,
    }
}

#[test]
fn pair_totals_fixed_and_elephant_share_exact() {
    let r = request();
    let tasks = schedule(&r).unwrap();
    let original = case(&r, &tasks[0]).unwrap();
    for t in tasks.iter().filter(|t| t.base.traffic == "all-pairs") {
        let c = case(&r, t).unwrap();
        assert_eq!(pair_demands(&c), pair_demands(&original));
        let weights: Vec<_> = c
            .flows
            .iter()
            .filter(|f| f.src == 0 && f.dst == 1)
            .map(|f| f.demand)
            .collect();
        let k = t.base.flow_ids as f64;
        let effective = if t.sizes == Sizes::Equal || k == 1.0 {
            k
        } else {
            1.0 / (0.64 + 0.04 / (k - 1.0))
        };
        assert!((effective_flows(&c) - effective).abs() < 1e-10);
        if t.sizes == Sizes::Elephant80 && k > 1.0 {
            assert_eq!(
                5 * weights.iter().max().unwrap(),
                4 * weights.iter().sum::<u64>()
            );
        }
    }
}

#[test]
fn cached_runner_matches_full_replay_and_keeps_paths_fixed() {
    let r = request();
    let mut rows = vec![];
    execute(&r, |x| {
        rows.push(x);
        Ok(())
    })
    .unwrap();
    let tasks = schedule(&r).unwrap();
    for (t, row) in tasks.iter().zip(&rows) {
        let c = case(&r, t).unwrap();
        let replay = run(&c).unwrap();
        assert_eq!(row.case_digest, replay.case_digest);
        assert_eq!(row.error, replay.calculation.as_ref().err().cloned());
        if let Some(a) = &row.actual {
            let m = replay.measurement.unwrap();
            assert_eq!(a.peak_utilization, m.max_utilization);
            let work: f64 = m.directional_load.iter().map(|l| l.demand.value()).sum();
            assert_eq!(a.total_link_demand, work);
            assert_eq!(a.demand_weighted_mean_hops, work / m.offered_demand.value());
        }
        for other in &rows {
            if serde_json::to_value(&row.treatment.base).unwrap()
                == serde_json::to_value(&other.treatment.base).unwrap()
            {
                assert_eq!(row.forwarding_digest, other.forwarding_digest);
                assert_eq!(
                    graph::json(&row.expected).unwrap(),
                    graph::json(&other.expected).unwrap()
                );
                assert_eq!(
                    row.actual.as_ref().map(|a| a.mean_sampled_paths),
                    other.actual.as_ref().map(|a| a.mean_sampled_paths)
                );
                if t.base.flow_ids == 1 {
                    assert_eq!(row.flow_digest, other.flow_digest);
                }
            }
        }
    }
    let mut again = vec![];
    execute(&r, |x| {
        again.push(x);
        Ok(())
    })
    .unwrap();
    assert_eq!(graph::json(&rows).unwrap(), graph::json(&again).unwrap());
}

#[test]
fn invalid_seed_schedule_rejected() {
    let mut r = request();
    r.size_seeds.clear();
    assert!(schedule(&r).is_err());
    r.size_seeds = vec![1, 1];
    assert!(schedule(&r).is_err());
}

proptest::proptest! {
    #![proptest_config(proptest::test_runner::Config::with_cases(32))]
    #[test]
    fn pair_and_flow_skew_are_orthogonal(n in 3u32..10, seed in proptest::prelude::any::<u64>()) {
        let mut r=request();
        r.allocation.graph=graph::generate("ring",n,2,0).unwrap().graph;
        r.pair_seeds=vec![seed];
        let tasks=schedule(&r).unwrap();
        let mut seen=std::collections::BTreeMap::new();
        for t in tasks.iter().filter(|t| t.pair_seed.is_some() && t.base.routing==Routing::SpfEcmp) {
            let c=case(&r,t).unwrap();
            let mut raw=std::collections::BTreeMap::new();
            for f in &c.flows { *raw.entry((f.src,f.dst)).or_insert(0u128)+=f.demand as u128; }
            let mut weights:Vec<_>=raw.values().copied().collect();weights.sort();
            let total:u128=weights.iter().sum();let q=(weights.len()/5).max(1);
            let heavy:u128=weights[weights.len()-q..].iter().sum();
            proptest::prop_assert_eq!(5*heavy,4*total);
            proptest::prop_assert_eq!(total*c.demand_scale.numerator,n as u128*c.demand_scale.denominator);
            let key=t.base.traffic.clone();let pairs=pair_demands(&c);
            if let Some(previous)=seen.insert(key,pairs.clone()) {proptest::prop_assert_eq!(previous,pairs);}
        }
    }
}

#[test]
fn skewed_cached_results_match_full_replay_and_effective_count_product() {
    let mut r = request();
    r.pair_seeds = vec![2001];
    r.size_seeds = vec![12345];
    r.allocation.flow_counts = vec![4];
    let mut rows = vec![];
    execute(&r, |x| {
        rows.push(x);
        Ok(())
    })
    .unwrap();
    for (t, row) in schedule(&r).unwrap().iter().zip(rows) {
        assert!(
            (row.effective_flows_total.unwrap()
                - row.effective_pairs.unwrap() * row.effective_flows_per_pair)
                .abs()
                < 1e-9
        );
        let full = run(&case(&r, t).unwrap()).unwrap();
        assert_eq!(row.case_digest, full.case_digest);
        assert_eq!(
            row.actual.as_ref().map(|m| m.peak_utilization),
            full.measurement.map(|m| m.max_utilization)
        );
    }
    r.pair_seeds = vec![1, 1];
    assert!(schedule(&r).is_err());
}
