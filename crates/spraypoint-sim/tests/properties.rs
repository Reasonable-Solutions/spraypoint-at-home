use proptest::{
    prelude::*,
    test_runner::{Config, RngSeed, TestError, TestRunner},
};
use spraypoint_core::Strategy;
use spraypoint_core::*;
use spraypoint_sim::*;
use std::{
    cell::Cell,
    collections::{BTreeMap, BTreeSet},
};

type Input = (u32, u64, Vec<(u8, u8)>, Vec<(bool, u8, bool)>);
fn scenario(input: &Input) -> Scenario {
    let (n, seed, extra, failures) = input;
    let mut edges: BTreeSet<_> = (1..*n).map(|i| (i - 1, i)).collect();
    for &(a, b) in extra {
        let a = a as u32 % n;
        let b = b as u32 % n;
        if a != b {
            edges.insert((a.min(b), a.max(b)));
        }
    }
    let (topology, mut hosts) = topology_from_edges(*n, &edges.into_iter().collect::<Vec<_>>());
    // Vary host placement without making destinations or event references invalid during shrinking.
    hosts.retain(|h| h.id == 0 || hash(*seed, &[h.id as u64, 0x484f5354]) & 1 == 0);
    let mut s = Scenario {
        version: 1,
        seed: *seed,
        flows: traffic_matrix(
            &hosts,
            2,
            *seed,
            ["all-pairs", "permutation", "hub", "clique"][(*seed % 4) as usize],
        )
        .unwrap(),
        hosts,
        topology,
        strategy: Strategy::Spraypoint {
            params: Params {
                p: 1,
                h: 2,
                levels: Some(1),
                design_degree: 4,
            },
        },
        events: vec![
            Event {
                time: 0,
                sequence: 0,
                action: EventAction::Reconcile { router: None },
            },
            Event {
                time: 0,
                sequence: 1,
                action: EventAction::TrafficStart { flow_ids: None },
            },
        ],
    };
    for (i, &(router, index, up)) in failures.iter().enumerate() {
        let time = i as u64 + 1;
        let action = if router {
            EventAction::RouterState {
                router: index as u32 % n,
                up,
            }
        } else {
            EventAction::LinkState {
                link: index as u32 % s.topology.links.len() as u32,
                up,
            }
        };
        s.events.push(Event {
            time,
            sequence: 0,
            action,
        });
        s.events.push(Event {
            time,
            sequence: 1,
            action: EventAction::ObserveTopology,
        });
        s.events.push(Event {
            time,
            sequence: 2,
            action: EventAction::Reconcile { router: None },
        });
    }
    let time = failures.len() as u64 + 1;
    let mut sequence = 0;
    let changed_routers: BTreeSet<_> = failures
        .iter()
        .filter(|(r, _, _)| *r)
        .map(|(_, i, _)| *i as u32 % n)
        .collect();
    let changed_links: BTreeSet<_> = failures
        .iter()
        .filter(|(r, _, _)| !*r)
        .map(|(_, i, _)| *i as u32 % s.topology.links.len() as u32)
        .collect();
    for router in changed_routers {
        s.events.push(Event {
            time,
            sequence,
            action: EventAction::RouterState { router, up: true },
        });
        sequence += 1;
    }
    for link in changed_links {
        s.events.push(Event {
            time,
            sequence,
            action: EventAction::LinkState { link, up: true },
        });
        sequence += 1;
    }
    s.events.push(Event {
        time,
        sequence,
        action: EventAction::ObserveTopology,
    });
    s.events.push(Event {
        time,
        sequence: sequence + 1,
        action: EventAction::Reconcile { router: None },
    });
    for flow in &mut s.flows {
        flow.demand = 1 + hash(*seed, &[0x44454d414e44, flow.flow_id]) % 8;
    }
    s
}
fn check(s: &Scenario) -> Result<bool, TestCaseError> {
    let r = run(s).map_err(|e| TestCaseError::fail(e.to_string()))?;
    let demands: BTreeMap<_, _> = s.flows.iter().map(|f| (f.flow_id, f.demand)).collect();
    for fail in &r.failures {
        prop_assert!(
            matches!(fail.error, CalculationError::Unsupported { .. }),
            "unexpected calculation failure {:?}",
            fail
        );
    }
    for snap in &r.timeline {
        if snap.reconciled && snap.topology_synchronized {
            for f in &snap.flow_results {
                prop_assert!(
                    !f.physically_reachable || f.outcome == Outcome::Delivered,
                    "reachable flow failed: {:?}",
                    f
                );
            }
        }
        prop_assert_eq!(
            snap.metrics.offered_demand,
            snap.metrics.delivered_demand
                + snap.metrics.dropped_demand
                + snap.metrics.looped_demand
        );
        let mut expected = BTreeMap::new();
        for f in &snap.flow_results {
            for h in &f.path {
                *expected.entry((h.link, h.router, h.next)).or_insert(0u64) += demands[&f.flow_id];
            }
        }
        for l in &snap.link_utilization {
            prop_assert_eq!(
                l.demand,
                *expected.get(&(l.link, l.from, l.to)).unwrap_or(&0)
            );
        }
    }
    if let Ok(initial) = calculate(&s.topology, &s.hosts, s.seed, &s.strategy) {
        prop_assert_eq!(&r.final_forwarding_state, &initial.forwarding);
    }
    let replay = run(s).unwrap();
    prop_assert_eq!(canonical(&r).unwrap(), canonical(&replay).unwrap());
    Ok(r.failures.is_empty())
}
fn save(s: &Scenario, invariant: &str) {
    let r = run(s).unwrap();
    let artifact = FailureArtifact {
        scenario: s.clone(),
        invariant: invariant.into(),
        expected_result_digest: r.digest().unwrap(),
    };
    let dir =
        std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../../target/spraypoint-failures");
    std::fs::create_dir_all(&dir).unwrap();
    let path = dir.join(format!("{}.json", r.scenario_digest));
    std::fs::write(&path, canonical(&artifact).unwrap()).unwrap();
    eprintln!(
        "replay artifact: {}\n{}",
        path.display(),
        String::from_utf8(canonical(&artifact).unwrap()).unwrap()
    );
}

#[test]
fn unfiltered_connected_graphs_and_failure_sequences() {
    // Four reproducible batches; shrinking is iteration-bounded, never wall-clock bounded.
    let accepted = Cell::new(0);
    let rejected = Cell::new(0);
    for seed in [0, 1, 42, 72555] {
        let config = Config {
            cases: 256,
            rng_seed: RngSeed::Fixed(seed),
            failure_persistence: None,
            max_shrink_iters: 4096,
            max_shrink_time: 0,
            ..Config::default()
        };
        let mut runner = TestRunner::new(config);
        let inputs = (
            2u32..14,
            any::<u64>(),
            prop::collection::vec((any::<u8>(), any::<u8>()), 0..25),
            prop::collection::vec((any::<bool>(), any::<u8>(), any::<bool>()), 0..5),
        );
        let result = runner.run(&inputs, |input| {
            let s = scenario(&input);
            if check(&s)? {
                accepted.set(accepted.get() + 1)
            } else {
                rejected.set(rejected.get() + 1)
            }
            let mut spf = s;
            spf.strategy = Strategy::SpfEcmp;
            prop_assert!(check(&spf)?);
            Ok(())
        });
        if let Err(TestError::Fail(reason, input)) = &result {
            save(&scenario(input), &reason.to_string());
        }
        result.unwrap();
    }
    eprintln!(
        "unfiltered scenarios: accepted={}, unsupported={} (no rejected inputs discarded)",
        accepted.get(),
        rejected.get()
    );
    assert!(accepted.get() > 0);
    assert!(rejected.get() > 0);
}

#[test]
fn sparse_regular_and_near_regular_graphs_through_hundreds() {
    for (n, d) in [(8, 3), (16, 4), (32, 6), (100, 4), (200, 8)] {
        for seed in [0, 42] {
            let (t, hosts) = regular_graph(n, d, seed).unwrap();
            for failed in [false, true] {
                let mut topology = t.clone();
                if failed {
                    topology.links[0].up = false;
                    topology.links[1].up = false;
                    topology.routers[1].up = false;
                    topology.routers[2].up = false;
                }
                for strategy in [
                    Strategy::SpfEcmp,
                    Strategy::Spraypoint {
                        params: Params {
                            p: 2,
                            h: 2,
                            levels: None,
                            design_degree: d as usize,
                        },
                    },
                ] {
                    match calculate(&topology, &hosts, seed, &strategy) {
                        Ok(c) => {
                            validate_forwarding(&topology, &hosts, &c.forwarding).unwrap();
                            let mut installed = ForwardingState::default();
                            ReconcilePlan::between(&installed, &c.forwarding)
                                .apply(&mut installed)
                                .unwrap();
                            assert_eq!(installed, c.forwarding);
                        }
                        Err(CalculationError::Unsupported { .. }) => {
                            assert!(matches!(strategy, Strategy::Spraypoint { .. }))
                        }
                        Err(e) => panic!("n={n},d={d},seed={seed},failed={failed}: {e}"),
                    }
                }
            }
        }
    }
}
