mod support;
use proptest::prelude::*;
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
#[test]
fn unfiltered_connected_graphs_and_failure_sequences() {
    let accepted = Cell::new(0);
    let rejected = Cell::new(0);
    for seed in support::runner::seeds() {
        for spf in [false, true] {
            let inputs = (
                2u32..14,
                any::<u64>(),
                prop::collection::vec((any::<u8>(), any::<u8>()), 0..25),
                prop::collection::vec((any::<bool>(), any::<u8>(), any::<bool>()), 0..5),
            );
            let result = support::runner::run_generated(
                support::runner::config(seed, 256),
                &inputs,
                |input| {
                    let mut s = scenario(input);
                    if spf {
                        s.strategy = Strategy::SpfEcmp;
                    }
                    s
                },
                |s| {
                    let success = check(s)?;
                    if spf {
                        prop_assert!(success);
                    } else if success {
                        accepted.set(accepted.get() + 1);
                    } else {
                        rejected.set(rejected.get() + 1);
                    }
                    Ok(())
                },
            );
            support::runner::finish(result);
        }
    }
    eprintln!(
        "unfiltered scenarios: accepted={}, unsupported={} (no rejected inputs discarded)",
        accepted.get(),
        rejected.get()
    );
    // Fixed default batches exercise both outcomes. Tiny diagnostic runs need
    // not happen to include both categories.
    if std::env::var_os("SPRAYPOINT_PROPTEST_CASES").is_none() {
        assert!(accepted.get() > 0);
        assert!(rejected.get() > 0);
    }
}

#[test]
fn generated_graphs_events_recovery_sharing_and_json() {
    use std::cell::RefCell;
    let families = RefCell::new(BTreeSet::new());
    let event_kinds = RefCell::new(BTreeSet::new());
    let largest = Cell::new(0);
    let cases = Cell::new(0);
    for seed in support::runner::seeds() {
        for spf in [false, true] {
            let result = support::runner::run_generated(
                support::runner::config(seed, 64),
                &support::generated::inputs(),
                |input| {
                    families.borrow_mut().insert(input.family);
                    event_kinds
                        .borrow_mut()
                        .extend(input.steps.iter().map(|s| s.0));
                    largest.set(largest.get().max(input.n));
                    cases.set(cases.get() + 1);
                    support::generated::scenario(input, spf)
                },
                support::model::check,
            );
            support::runner::finish(result);
        }
    }
    eprintln!(
        "stateful generated cases={}, graph families={:?}, event kinds={:?}, largest fabric={}",
        cases.get(),
        families.borrow(),
        event_kinds.borrow(),
        largest.get()
    );
    if std::env::var_os("SPRAYPOINT_PROPTEST_CASES").is_none() {
        assert_eq!(*families.borrow(), (0..6).collect());
        assert_eq!(*event_kinds.borrow(), (0..10).collect());
        assert!(largest.get() > 32);
    }
}

#[test]
fn shrinking_preserves_the_failing_spf_strategy_and_cli_replay() {
    let result = support::runner::run_generated(
        proptest::test_runner::Config {
            cases: 32,
            rng_seed: proptest::test_runner::RngSeed::Fixed(42),
            failure_persistence: None,
            max_shrink_iters: 4096,
            max_shrink_time: 0,
            ..proptest::test_runner::Config::default()
        },
        &(0u64..16),
        |seed| {
            let mut s = cube_scenario(*seed, 1);
            s.strategy = Strategy::SpfEcmp;
            s
        },
        |s| {
            if s.strategy == Strategy::SpfEcmp && s.seed >= 3 {
                return Err(TestCaseError::fail("injected SPF-only failure"));
            }
            Ok(())
        },
    );
    let failure = result.unwrap_err();
    let s = failure.scenario.as_ref().unwrap();
    assert_eq!(s.strategy, Strategy::SpfEcmp);
    assert_eq!(s.seed, 3);
    let directory =
        std::env::temp_dir().join(format!("spraypoint-property-replay-{}", std::process::id()));
    support::runner::save(&failure, &directory).unwrap();
    let path = directory.join(format!(
        "{}.json",
        digest("spraypoint-scenario-v1", s).unwrap()
    ));
    let bytes = std::fs::read(&path).unwrap();
    let artifact: FailureArtifact = serde_json::from_slice(&bytes).unwrap();
    assert_eq!(&artifact.scenario, s);
    assert_eq!(artifact.invariant, failure.reason);
    let output = std::process::Command::new(env!("CARGO_BIN_EXE_spraypoint-sim"))
        .arg("replay")
        .arg(&path)
        .output()
        .unwrap();
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    assert_eq!(output.stdout, canonical(&run(s).unwrap()).unwrap());
    std::fs::remove_file(path).unwrap();
    std::fs::remove_dir(directory).unwrap();
}

#[test]
fn simulation_errors_still_produce_a_plain_scenario_reproducer() {
    let mut s = cube_scenario(42, 1);
    s.version = 0;
    let bytes = support::runner::replay_bytes(&s, "simulation returned an error").unwrap();
    assert_eq!(serde_json::from_slice::<Scenario>(&bytes).unwrap(), s);
}

#[test]
fn graph_families_include_stars_branches_and_disconnected_fabrics() {
    use support::generated::{edges, scenario, Input};
    let mut input = Input {
        n: 8,
        family: 0,
        seed: 42,
        sparse: true,
        parents: vec![0, 0, 0, 1, 1, 2, 2, 3],
        extra: vec![],
        attachments: vec![0, 0, 7],
        flows: vec![(0, 2, 1), (1, 2, 3)],
        params: (2, 2, 1, 3, false),
        steps: (0..10).map(|kind| (kind, 0, false)).collect(),
    };
    for family in 0..6 {
        input.family = family;
        let s = scenario(&input, true);
        s.normalized().unwrap();
        support::model::check(&s).unwrap();
        match family {
            1 => assert_eq!(edges(&input), (1..8).map(|id| (0, id)).collect::<Vec<_>>()),
            3 => assert!(edges(&input).is_empty()),
            4 => assert!(edges(&input).iter().all(|&(a, b)| (a < 4) == (b < 4))),
            _ => {}
        }
    }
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
