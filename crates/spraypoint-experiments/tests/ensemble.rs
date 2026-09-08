use proptest::prelude::*;
use spraypoint_core as core;
use spraypoint_experiments::{allocation, ensemble::*, *};
use spraypoint_graph as graph;
use std::collections::BTreeMap;

fn case(network: graph::Network) -> Case {
    let req = allocation::Request {
        version: 1,
        graph: network,
        routing_seeds: vec![42],
        traffic_seeds: vec![909],
        flow_seeds: vec![271828],
        flow_counts: vec![1],
        include_construction: false,
    };
    let task = allocation::Treatment {
        routing: Routing::SpfEcmp,
        h: 1,
        routing_seed: 42,
        traffic: "all-pairs".into(),
        traffic_seed: 909,
        flow_seed: 271828,
        flow_ids: 1,
    };
    allocation::case(&req, &task).unwrap()
}
fn close(a: f64, b: f64) {
    assert!(
        (a - b).abs() < 1e-9 * (1.0 + a.abs() + b.abs()),
        "{a} != {b}"
    );
}
fn edge(p: &Profile, a: u32, b: u32) -> f64 {
    p.edges
        .iter()
        .find(|e| e.from == a && e.to == b)
        .unwrap()
        .expected_demand
}

#[test]
fn weighted_choices_not_uniform_complete_paths() {
    let c = case(
        graph::Network::from_edges(5, &[(0, 1), (1, 4), (0, 2), (2, 3), (3, 4), (2, 4)]).unwrap(),
    );
    let mut state = calculate(&c, &c.graph).unwrap().forwarding;
    let (topology, _) = adapt(&c.graph).unwrap();
    let g = topology.graph();
    let mut install = |router, context, neighbors: Vec<(u32, u32)>| {
        let fib = state.routers.get_mut(&router).unwrap();
        let hops: Vec<_> = neighbors
            .into_iter()
            .map(|(neighbor, weight)| {
                let mut hop = g.adj[&router]
                    .iter()
                    .find(|h| h.neighbor == neighbor)
                    .unwrap()
                    .clone();
                hop.weight = weight;
                hop
            })
            .collect();
        fib.groups.insert(999, hops.into());
        fib.table_mut(context).get_mut(&4).unwrap().action = core::Action::Group { id: 999 };
    };
    install(0, core::Context::Spray, vec![(1, 1), (2, 1)]);
    install(2, core::Context::Pointing, vec![(4, 1), (3, 3)]);
    let mut ensemble = Ensemble::new(&c, &state).unwrap();
    let p = ensemble.profile(&BTreeMap::from([((0, 4), 1.0)])).unwrap();
    close(edge(&p, 0, 1), 0.5);
    close(edge(&p, 0, 2), 0.5);
    close(edge(&p, 2, 4), 0.125);
    close(edge(&p, 2, 3), 0.375);
    close(p.total_link_demand, 2.375);
    close(
        p.peak_expected_utilization,
        p.capacity_weighted_mean_utilization * p.peak_to_mean,
    );
    let again = ensemble.profile(&BTreeMap::from([((0, 4), 1.0)])).unwrap();
    assert_eq!(graph::json(&p).unwrap(), graph::json(&again).unwrap());
}

#[test]
fn competing_pairs_and_directionality_are_explicit() {
    let c = case(graph::Network::from_edges(3, &[(0, 1), (1, 2)]).unwrap());
    let calc = calculate(&c, &c.graph).unwrap();
    let p = Ensemble::new(&c, &calc.forwarding)
        .unwrap()
        .profile(&BTreeMap::from([((0, 2), 2.0), ((1, 2), 1.0)]))
        .unwrap();
    close(edge(&p, 1, 2), 3.0);
    close(edge(&p, 2, 1), 0.0);
    close(p.total_link_demand, 5.0);
    let e = p.edges.iter().find(|e| e.from == 1 && e.to == 2).unwrap();
    close(e.effective_pairs.unwrap(), 9.0 / 5.0);
    close(e.cross_pair_products, 2e-6);
    close(e.top_contributors[0].share, 2.0 / 3.0);
    for e in &p.edges {
        close(
            e.utilization.powi(2),
            e.pair_utilization_squares + 2.0 * e.cross_pair_products,
        );
    }
}

#[test]
fn local_flow_contributions_are_not_variance_and_respect_splitting() {
    let mut c = case(graph::Network::from_edges(3, &[(0, 1), (1, 2)]).unwrap());
    c.demand_scale = graph::Rational::new(1, 1);
    c.flows = serde_json::from_value(serde_json::json!([
        {"src":0,"dst":2,"flow_id":0,"demand":3},
        {"src":1,"dst":2,"flow_id":1,"demand":1}
    ]))
    .unwrap();
    let calc = calculate(&c, &c.graph).unwrap();
    let mut e = Ensemble::new(&c, &calc.forwarding).unwrap();
    let p = e.local_concentration(&c).unwrap();
    assert_eq!((p.peak_from, p.peak_to), (1, 2));
    close(p.peak_expected_utilization, 0.004);
    close(p.peak_flow_contribution_squares, 10e-6);
    close(p.peak_effective_flows, 1.6);
    close(p.load_weighted_root_hhi, (19.0_f64 / 25.0).sqrt());
    // Deterministic paths have zero routing-choice variance, but nonzero HHI.
    assert!(p.peak_root_hhi > 0.0);
    let v = e.routing_variance(&c).unwrap();
    close(v.sum_edge_variances, 0.0);
    close(v.peak_cv, 0.0);
    close(v.competition_score, 0.0);
    c.demand_scale = graph::Rational::new(7, 1);
    close(
        e.local_concentration(&c).unwrap().peak_root_hhi,
        p.peak_root_hhi,
    );
    c.flows = serde_json::from_value(serde_json::json!([
        {"src":0,"dst":2,"flow_id":0,"demand":1},
        {"src":0,"dst":2,"flow_id":2,"demand":1},
        {"src":0,"dst":2,"flow_id":3,"demand":1},
        {"src":1,"dst":2,"flow_id":1,"demand":1}
    ]))
    .unwrap();
    close(e.local_concentration(&c).unwrap().peak_effective_flows, 4.0);
    c.flows.clear();
    assert!(e.local_concentration(&c).is_err());
    assert!(e.routing_variance(&c).is_err());
}

#[test]
fn variance_split_scaling_and_competing_branches() {
    let mut c = case(graph::Network::from_edges(4, &[(0, 1), (0, 2), (1, 3), (2, 3)]).unwrap());
    c.demand_scale = graph::Rational::new(1, 1);
    c.flows = serde_json::from_value(serde_json::json!([
        {"src":0,"dst":3,"flow_id":0,"demand":4}
    ]))
    .unwrap();
    let calc = calculate(&c, &c.graph).unwrap();
    let mut e = Ensemble::new(&c, &calc.forwarding).unwrap();
    let p = e.routing_variance(&c).unwrap();
    close(p.peak_expected_utilization, 0.002);
    close(p.peak_variance, 4e-6);
    close(p.sum_edge_variances, 16e-6);
    close(p.peak_cv, 1.0);
    close(p.competition_score, 3.0);
    assert_eq!(p.near_peak_90_edges, 4);
    close(p.one_sigma_envelope_uplift, 1.0);
    c.demand_scale = graph::Rational::new(3, 1);
    let scaled = e.routing_variance(&c).unwrap();
    close(scaled.peak_variance, 9.0 * p.peak_variance);
    close(scaled.peak_cv, p.peak_cv);
    close(scaled.competition_score, p.competition_score);
    c.demand_scale = graph::Rational::new(1, 1);
    c.flows[0].demand = 1;
    for id in 1..4 {
        let mut f = c.flows[0].clone();
        f.flow_id = id;
        c.flows.push(f);
    }
    let split = e.routing_variance(&c).unwrap();
    close(split.peak_expected_utilization, p.peak_expected_utilization);
    close(split.peak_variance, p.peak_variance / 4.0);
    close(split.peak_cv, 0.5);

    // A deterministic shared bottleneck can have stochastic competing branches.
    let mut c =
        case(graph::Network::from_edges(5, &[(0, 1), (0, 2), (1, 3), (2, 3), (3, 4)]).unwrap());
    c.demand_scale = graph::Rational::new(1, 1);
    c.flows = serde_json::from_value(serde_json::json!([
        {"src":0,"dst":4,"flow_id":0,"demand":4}
    ]))
    .unwrap();
    let calc = calculate(&c, &c.graph).unwrap();
    let p = Ensemble::new(&c, &calc.forwarding)
        .unwrap()
        .routing_variance(&c)
        .unwrap();
    close(p.peak_cv, 0.0);
    close(p.competition_score, 2.0);
    close(p.sum_edge_variances, 16e-6);
    assert_eq!(p.near_peak_90_edges, 1);
    close(p.one_sigma_envelope_uplift, 0.0);
    // Seven equal branches cause rounding in sum(1/7); the common edge is
    // still deterministic, not a tiny-noise competitor.
    let edges: Vec<_> = (1..8)
        .flat_map(|i| [(0, i), (i, 8)])
        .chain([(8, 9)])
        .collect();
    let mut c = case(graph::Network::from_edges(10, &edges).unwrap());
    c.flows = serde_json::from_value(serde_json::json!([
        {"src":0,"dst":9,"flow_id":0,"demand":1}
    ]))
    .unwrap();
    let calc = calculate(&c, &c.graph).unwrap();
    let p = Ensemble::new(&c, &calc.forwarding)
        .unwrap()
        .routing_variance(&c)
        .unwrap();
    assert_eq!(p.peak_cv, 0.0);
}

#[test]
fn invalid_physical_state_and_demand_rejected() {
    let mut c = case(graph::Network::from_edges(2, &[(0, 1)]).unwrap());
    let calc = calculate(&c, &c.graph).unwrap();
    let mut e = Ensemble::new(&c, &calc.forwarding).unwrap();
    assert!(e.profile(&BTreeMap::new()).is_err());
    assert!(e.profile(&BTreeMap::from([((0, 1), f64::NAN)])).is_err());
    c.graph.edges[0].up = false;
    assert!(Ensemble::new(&c, &calc.forwarding).is_err());
}

proptest! {
    #![proptest_config(ProptestConfig::with_cases(32))]
    #[test]
    fn conservation_and_scaling(n in 3u32..12,seed in any::<u64>()) {
        let c=case(graph::generate("connected-random",n,3.min(n-1),seed).unwrap().graph);
        let calc=calculate(&c,&c.graph).unwrap();
        let mut ensemble=Ensemble::new(&c,&calc.forwarding).unwrap();
        let p=ensemble.profile(&BTreeMap::from([((0,n-1),1.0)])).unwrap();
        let doubled=ensemble.profile(&BTreeMap::from([((0,n-1),2.0)])).unwrap();
        close(doubled.total_link_demand,2.0*p.total_link_demand);close(doubled.peak_to_mean,p.peak_to_mean);
        for node in 0..n {
            let outgoing:f64=p.edges.iter().filter(|e|e.from==node).map(|e|e.expected_demand).sum();
            let incoming:f64=p.edges.iter().filter(|e|e.to==node).map(|e|e.expected_demand).sum();
            close(outgoing-incoming,if node==0{1.0}else if node==n-1{-1.0}else{0.0});
        }
    }
    #[test]
    fn variance_mean_and_deterministic_baseline(n in 3u32..12,seed in any::<u64>()) {
        let mut c=case(graph::generate("connected-random",n,3.min(n-1),seed).unwrap().graph);
        let calc=calculate(&c,&c.graph).unwrap();
        let mut e=Ensemble::new(&c,&calc.forwarding).unwrap();
        let local=e.local_concentration(&c).unwrap();
        let p=e.routing_variance(&c).unwrap();
        close(p.peak_expected_utilization,local.peak_expected_utilization);
        prop_assert!(p.peak_cv>=0.0 && p.competition_score>=0.0);
        c.routing=Routing::SpfSingle;
        let calc=calculate(&c,&c.graph).unwrap();
        let p=Ensemble::new(&c,&calc.forwarding).unwrap().routing_variance(&c).unwrap();
        close(p.sum_edge_variances,0.0);
        close(p.one_sigma_envelope_uplift,0.0);
    }
}
