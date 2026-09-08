use spraypoint_core as core;
use spraypoint_experiments::{allocation, realization::*, *};
use spraypoint_graph as graph;
use spraypoint_sim::{Flow, FlowTracer, Outcome};
use std::collections::BTreeMap;

fn case(shared: bool, flows: u64) -> Case {
    let mut links = vec![(0, 1), (0, 2), (1, 3), (2, 3)];
    if shared {
        links.push((3, 4));
    }
    let r = allocation::Request {
        version: 1,
        graph: graph::Network::from_edges(if shared { 5 } else { 4 }, &links).unwrap(),
        routing_seeds: vec![42],
        traffic_seeds: vec![909],
        flow_seeds: vec![1],
        flow_counts: vec![1],
        include_construction: false,
    };
    let t = allocation::Treatment {
        routing: Routing::SpfEcmp,
        h: 1,
        routing_seed: 42,
        traffic: "all-pairs".into(),
        traffic_seed: 909,
        flow_seed: 1,
        flow_ids: 1,
    };
    let mut c = allocation::case(&r, &t).unwrap();
    c.demand_scale = graph::Rational::new(1, 1);
    c.flows = (0..flows)
        .map(|i| Flow {
            src: 0,
            dst: if shared { 4 } else { 3 },
            flow_id: i,
            demand: 1,
        })
        .collect();
    c
}
fn request(c: Case) -> Request {
    Request {
        version: 1,
        case: c,
        sampling: vec![
            Sampling {
                mode: Mode::Hash,
                master_seed: 0,
                seeds: (2000000..2000512).collect(),
            },
            Sampling {
                mode: Mode::Independent,
                master_seed: 424242,
                seeds: (0..512).collect(),
            },
        ],
        forwarding: None,
    }
}
fn records(r: &Request) -> Vec<Record> {
    let mut rows = vec![];
    execute(r, |x| {
        rows.push(x);
        Ok(())
    })
    .unwrap();
    rows
}
fn close(a: f64, b: f64) {
    assert!((a - b).abs() < 1e-10, "{a} != {b}");
}

#[test]
fn exhaustive_diamond_moments_covariance_and_maximum() {
    for shared in [false, true] {
        let c = case(shared, 4);
        let calc = calculate(&c, &c.graph).unwrap();
        let (t, hosts) = adapt(&c.graph).unwrap();
        let g = t.graph();
        let hosts = hosts.into_iter().map(|h| (h.id, h)).collect();
        let moments = ensemble::Ensemble::new(&c, &calc.forwarding)
            .unwrap()
            .edge_moments(&c)
            .unwrap();
        let indices: BTreeMap<_, _> = moments
            .iter()
            .enumerate()
            .map(|(i, e)| ((e.link, e.from, e.to), i))
            .collect();
        let mut tracer = FlowTracer::new(&g, &hosts, &calc.forwarding);
        let mut samples = vec![];
        for mask in 0..16u64 {
            let mut load = vec![0.0; moments.len()];
            for f in &c.flows {
                let result = tracer.trace_with_selector(f, true, |router, _, total| {
                    if router == 0 {
                        (mask >> f.flow_id) & 1
                    } else {
                        assert_eq!(total, 1);
                        0
                    }
                });
                assert_eq!(result.outcome, Outcome::Delivered);
                for h in result.path {
                    load[indices[&(h.link, h.router, h.next)]] += 1.0;
                }
            }
            samples.push(load);
        }
        for (i, m) in moments.iter().enumerate() {
            let mean = samples.iter().map(|s| s[i]).sum::<f64>() / 16.0;
            let var = samples.iter().map(|s| (s[i] - mean).powi(2)).sum::<f64>() / 16.0;
            close(mean / 1000.0, m.mean);
            close(var / 1e6, m.variance);
        }
        let a = moments
            .iter()
            .position(|e| e.from == 0 && e.to == 1)
            .unwrap();
        let b = moments
            .iter()
            .position(|e| e.from == 0 && e.to == 2)
            .unwrap();
        close(
            samples
                .iter()
                .map(|s| (s[a] - 2.0) * (s[b] - 2.0))
                .sum::<f64>()
                / 16.0,
            -1.0,
        );
        let peaks: Vec<_> = samples
            .iter()
            .map(|s| s.iter().copied().fold(0.0, f64::max))
            .collect();
        close(
            peaks.iter().sum::<f64>() / 16.0,
            if shared { 4.0 } else { 2.75 },
        );
        assert!(samples.iter().all(|s| s
            .iter()
            .filter(|x| **x == s.iter().copied().fold(0.0, f64::max))
            .count()
            >= if shared { 1 } else { 2 }));
    }
}

#[test]
fn weighted_tickets_and_invalid_selector_use_shared_checks() {
    let c = case(false, 1);
    let mut calc = calculate(&c, &c.graph).unwrap();
    let fib = calc.forwarding.routers.get_mut(&0).unwrap();
    let core::Action::Group { id } = fib.spray[&3].action else {
        panic!()
    };
    let mut hops = fib.groups[&id].to_vec();
    hops[0].weight = 3;
    hops[1].weight = 1;
    fib.groups.insert(id, hops.into());
    let (t, hosts) = adapt(&c.graph).unwrap();
    let g = t.graph();
    let hosts = hosts.into_iter().map(|h| (h.id, h)).collect();
    let mut tracer = FlowTracer::new(&g, &hosts, &calc.forwarding);
    let choices: Vec<_> = (0..4)
        .map(|ticket| {
            tracer
                .trace_with_selector(
                    &c.flows[0],
                    true,
                    |router, _, _| if router == 0 { ticket } else { 0 },
                )
                .path[0]
                .next
        })
        .collect();
    assert_eq!(choices[0], choices[1]);
    assert_eq!(choices[1], choices[2]);
    assert_ne!(choices[2], choices[3]);
    assert!(matches!(
        tracer
            .trace_with_selector(&c.flows[0], true, |_, _, total| total)
            .outcome,
        Outcome::Dropped { .. }
    ));
    let m = ensemble::Ensemble::new(&c, &calc.forwarding)
        .unwrap()
        .edge_moments(&c)
        .unwrap();
    for e in m.iter().filter(|e| e.from == 0) {
        close(e.variance, 0.1875e-6);
    }
}

#[test]
fn default_compatibility_and_monte_carlo_moments() {
    let c = case(false, 4);
    let r = request(c.clone());
    let rows = records(&r);
    let Record::Header { edges, .. } = &rows[0] else {
        panic!()
    };
    let (t, hosts) = adapt(&c.graph).unwrap();
    let g = t.graph();
    let hosts = hosts.into_iter().map(|h| (h.id, h)).collect();
    let calc = calculate(&c, &c.graph).unwrap();
    let mut tracer = FlowTracer::new(&g, &hosts, &calc.forwarding);
    for seed in [0, 1, 2000000, 2000017] {
        for f in &c.flows {
            let a = tracer.trace(seed, f, true);
            let b = tracer.trace_with_selector(f, true, |router, context, total| {
                core::hash(
                    seed,
                    &[
                        0x464c4f57,
                        f.src as u64,
                        f.dst as u64,
                        f.flow_id,
                        router as u64,
                        context as u64,
                    ],
                ) % total
            });
            assert_eq!(a, b);
        }
    }
    let reference: Vec<_> = rows
        .iter()
        .filter_map(|r| match r {
            Record::Sample {
                mode: Mode::Independent,
                loads,
                ..
            } => Some(loads),
            _ => None,
        })
        .collect();
    for (i, e) in edges.iter().enumerate() {
        let mean = reference.iter().map(|v| v[i] as f64 / 1000.0).sum::<f64>() / 512.0;
        assert!((mean - e.mean).abs() <= 6.0 * (e.variance / 512.0).sqrt() + 1e-12);
        let variance = reference
            .iter()
            .map(|v| (v[i] as f64 / 1000.0 - mean).powi(2))
            .sum::<f64>()
            / 511.0;
        // Conservative, predeclared 25% band for this bounded binomial control.
        assert!((variance - e.variance).abs() <= 0.25 * e.variance + 1e-12);
    }
    let mut reversed = r.clone();
    reversed.case.flows.reverse();
    reversed.sampling.reverse();
    for s in &mut reversed.sampling {
        s.seeds.reverse();
    }
    assert_eq!(
        graph::json(&rows).unwrap(),
        graph::json(&records(&reversed)).unwrap()
    );
    let mut bad = r;
    bad.sampling[0].seeds.push(2000000);
    assert!(execute(&bad, |_| Ok(())).is_err());
}

#[test]
fn sampler_determinism_and_domain_separation() {
    let f = case(false, 1).flows.remove(0);
    let words: Vec<_> = (0..4)
        .map(|i| independent_ticket(424242, i, &f, 0, core::Context::Spray, u64::MAX))
        .collect();
    assert_eq!(
        words
            .iter()
            .collect::<std::collections::BTreeSet<_>>()
            .len(),
        4
    );
    // Determinism and unbiased-ticket bounds, including a high rejection rate.
    for total in [1, 3, 4, (1u64 << 63) + 1, u64::MAX] {
        for i in 0..32 {
            let a = independent_ticket(424242, i, &f, 0, core::Context::Spray, total);
            assert!(a < total);
            assert_eq!(
                a,
                independent_ticket(424242, i, &f, 0, core::Context::Spray, total)
            );
        }
    }
}

fn reweight(state: &mut core::ForwardingState, router: core::Id, dst: core::Id, weights: &[u32]) {
    let fib = state.routers.get_mut(&router).unwrap();
    let core::Action::Group { id } = fib.spray[&dst].action else {
        panic!()
    };
    let mut hops = fib.groups[&id].to_vec();
    assert_eq!(hops.len(), weights.len());
    for (h, w) in hops.iter_mut().zip(weights) {
        h.weight = *w;
    }
    fib.groups.insert(id, hops.into());
}

#[test]
fn forwarding_override_is_a_checked_reweighting() {
    let c = case(false, 4);
    let plain = request(c.clone());
    let baseline = records(&plain);
    let calc = calculate(&c, &c.graph).unwrap();
    let calculated_digest = core::digest("experiment-fib-v1", &calc.forwarding).unwrap();

    // Identical weights: the same samples, and the header names both digests.
    let mut same = plain.clone();
    same.forwarding = Some(calc.forwarding.clone());
    let rows = records(&same);
    let Record::Header {
        forwarding_digest,
        reweighted_from,
        ..
    } = &rows[0]
    else {
        panic!()
    };
    assert_eq!(
        forwarding_digest.as_deref(),
        Some(calculated_digest.as_str())
    );
    assert_eq!(reweighted_from.as_deref(), Some(calculated_digest.as_str()));
    assert_eq!(
        graph::json(&rows[1..].to_vec()).unwrap(),
        graph::json(&baseline[1..].to_vec()).unwrap()
    );
    let Record::Header {
        reweighted_from: none,
        ..
    } = &baseline[0]
    else {
        panic!()
    };
    assert!(none.is_none());
    assert!(!graph::json(&baseline[0])
        .unwrap()
        .windows(15)
        .any(|w| w == b"reweighted_from"));

    // A 3:1 split changes the expected profile and the realized samples.
    let mut skewed = calc.forwarding.clone();
    reweight(&mut skewed, 0, 3, &[3, 1]);
    let mut request_skewed = plain.clone();
    request_skewed.forwarding = Some(skewed.clone());
    let rows = records(&request_skewed);
    let Record::Header {
        edges,
        forwarding_digest,
        reweighted_from,
        ..
    } = &rows[0]
    else {
        panic!()
    };
    assert_eq!(reweighted_from.as_deref(), Some(calculated_digest.as_str()));
    assert_eq!(
        forwarding_digest.as_deref(),
        Some(core::digest("experiment-fib-v1", &skewed).unwrap().as_str())
    );
    let mean = |to| {
        edges
            .iter()
            .find(|e| e.from == 0 && e.to == to)
            .unwrap()
            .mean
    };
    let (heavy, light) = (mean(1).max(mean(2)), mean(1).min(mean(2)));
    close(heavy, 0.003);
    close(light, 0.001);
    assert_ne!(
        graph::json(&rows[1..].to_vec()).unwrap(),
        graph::json(&baseline[1..].to_vec()).unwrap()
    );
    let total = |r: &Record| match r {
        Record::Sample { loads, .. } => loads.iter().sum::<u128>(),
        _ => unreachable!(),
    };
    assert!(rows[1..].iter().all(|r| total(r) == 8));

    // Regrouping with fresh group identities and unchanged nexthop sets is accepted.
    let mut regrouped = calc.forwarding.clone();
    {
        let fib = regrouped.routers.get_mut(&0).unwrap();
        let core::Action::Group { id } = fib.pointing[&3].action else {
            panic!()
        };
        let fresh = fib.groups.keys().max().unwrap() + 1;
        let mut hops = fib.groups[&id].to_vec();
        hops[0].weight = 5;
        fib.groups.insert(fresh, hops.into());
        fib.pointing.get_mut(&3).unwrap().action = core::Action::Group { id: fresh };
    }
    let mut request_regrouped = plain.clone();
    request_regrouped.forwarding = Some(regrouped);
    assert_eq!(records(&request_regrouped).len(), baseline.len());

    // Rejections: dropped nexthop, zero weight, orphan group, changed action, unsupported case.
    let mut dropped = calc.forwarding.clone();
    {
        let fib = dropped.routers.get_mut(&0).unwrap();
        let core::Action::Group { id } = fib.spray[&3].action else {
            panic!()
        };
        let hops = fib.groups[&id][..1].to_vec();
        fib.groups.insert(id, hops.into());
    }
    let mut zero = calc.forwarding.clone();
    reweight(&mut zero, 0, 3, &[0, 1]);
    let mut orphan = calc.forwarding.clone();
    {
        let fib = orphan.routers.get_mut(&0).unwrap();
        let hops = fib.groups.values().next().unwrap().clone();
        let fresh = fib.groups.keys().max().unwrap() + 1;
        fib.groups.insert(fresh, hops);
    }
    let mut changed = calc.forwarding.clone();
    changed
        .routers
        .get_mut(&0)
        .unwrap()
        .spray
        .get_mut(&3)
        .unwrap()
        .action = core::Action::Unreachable;
    for (label, state) in [
        ("dropped", dropped),
        ("zero", zero),
        ("orphan", orphan),
        ("changed", changed),
    ] {
        let mut bad = plain.clone();
        bad.forwarding = Some(state);
        assert!(execute(&bad, |_| Ok(())).is_err(), "{label} accepted");
    }
}
