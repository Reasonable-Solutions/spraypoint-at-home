use spraypoint_core::*;
use spraypoint_sim::*;
use std::collections::{BTreeMap, BTreeSet};

#[test]
fn committed_scenario_matches_golden_digest() {
    let scenario: Scenario =
        serde_json::from_str(include_str!("../../../scenarios/cube.json")).unwrap();
    let golden: serde_json::Value =
        serde_json::from_str(include_str!("../../../scenarios/cube.golden.json")).unwrap();
    assert_eq!(scenario, cube_scenario(72555, 1));
    assert_eq!(
        run(&scenario).unwrap().digest().unwrap(),
        golden["result_digest"].as_str().unwrap()
    );
}

#[test]
fn explicit_multilevel_waypoints_and_multihop_outer_ring() {
    let (t, mut hosts) = topology_from_edges(7, &[(0, 1), (1, 2), (2, 3), (3, 4), (4, 5), (5, 6)]);
    hosts.retain(|h| h.id == 0);
    let c = calculate_spraypoint(
        &t,
        &hosts,
        0,
        Params {
            p: 1,
            h: 2,
            levels: Some(2),
            design_degree: 2,
        },
    )
    .unwrap();
    assert_eq!(c.levels[0].waypoints, vec![vec![1], vec![2], vec![3]]);
    assert_eq!(c.levels[0].inner, vec![4]);
    assert_eq!(c.levels[0].outer, vec![5, 6]);
    for router in 1..7 {
        let f = &c.forwarding.routers[&router];
        let Action::Group { id } = f.pointing[&0].action else {
            panic!()
        };
        assert_eq!(f.groups[&id][0].neighbor, router - 1);
    }
}

#[test]
fn point_to_all_selected_previous_level_neighbors_not_only_selecting_parent() {
    let (t, mut hosts) = topology_from_edges(4, &[(0, 1), (0, 2), (1, 3), (2, 3)]);
    hosts.retain(|h| h.id == 0);
    let c = calculate_spraypoint(
        &t,
        &hosts,
        0,
        Params {
            p: 1,
            h: 2,
            levels: Some(1),
            design_degree: 2,
        },
    )
    .unwrap();
    assert_eq!(c.levels[0].waypoints, vec![vec![1, 2], vec![3]]);
    let f = &c.forwarding.routers[&3];
    let Action::Group { id } = f.pointing[&0].action else {
        panic!()
    };
    assert_eq!(
        f.groups[&id].iter().map(|h| h.neighbor).collect::<Vec<_>>(),
        vec![1, 2]
    );
}

#[test]
fn cube_milestone_and_every_single_failure() {
    let s = cube_scenario(72555, 256);
    let initial = calculate(&s.topology, &s.hosts, s.seed, &s.strategy)
        .unwrap()
        .forwarding;
    let r = run(&s).unwrap();
    assert!(r.failures.is_empty(), "{:?}", r.failures);
    assert_eq!(r.final_forwarding_state, initial);
    assert!(r.timeline.last().unwrap().operations.is_empty());
    assert!(r.timeline[1]
        .metrics
        .diversity
        .iter()
        .all(|d| d.sampled_first_hops == 3));
    assert!(r.timeline[2]
        .flow_results
        .iter()
        .any(|f| matches!(f.outcome, Outcome::Dropped { .. })));
    for snapshot in &r.timeline {
        if snapshot.topology_synchronized && snapshot.reconciled {
            assert!(snapshot
                .flow_results
                .iter()
                .all(|f| !f.physically_reachable || f.outcome == Outcome::Delivered));
        }
    }
    for index in 0..s.topology.links.len() + s.topology.routers.len() {
        let mut t = s.topology.clone();
        if index < t.links.len() {
            t.links[index].up = false;
        } else {
            let i = index - t.links.len();
            t.routers[i].up = false;
        }
        let desired = calculate(&t, &s.hosts, s.seed, &s.strategy)
            .unwrap()
            .forwarding;
        validate_forwarding(&t, &s.hosts, &desired).unwrap();
        let mut actual = initial.clone();
        ReconcilePlan::between(&actual, &desired)
            .apply(&mut actual)
            .unwrap();
        assert_eq!(actual, desired);
        ReconcilePlan::between(&actual, &initial)
            .apply(&mut actual)
            .unwrap();
        assert_eq!(actual, initial);
    }
}

#[test]
fn source_revisit_is_not_a_loop_but_pointing_cycle_is() {
    let s = cube_scenario(72555, 8);
    let r = run(&s).unwrap();
    assert!(r.flow_results.iter().any(|f| f
        .path
        .iter()
        .skip(1)
        .any(|h| h.router == f.path[0].router)
        && f.outcome == Outcome::Delivered));
    let mut state = r.final_forwarding_state;
    let g = s.topology.graph();
    let a = g.adj[&0].iter().find(|h| h.neighbor == 1).unwrap().clone();
    let b = g.adj[&1].iter().find(|h| h.neighbor == 0).unwrap().clone();
    for (router, hop) in [(0, a), (1, b)] {
        let f = state.routers.get_mut(&router).unwrap();
        f.groups.insert(999, vec![hop].into());
        f.pointing.get_mut(&7).unwrap().action = Action::Group { id: 999 };
        f.spray.get_mut(&7).unwrap().action = Action::Group { id: 999 };
    }
    let hosts = s.hosts.iter().map(|h| (h.id, h.clone())).collect();
    let result = trace_flow(
        &g,
        &hosts,
        &state,
        0,
        &Flow {
            src: 0,
            dst: 7,
            demand: 1,
            flow_id: 0,
        },
        true,
    );
    assert!(matches!(result.outcome, Outcome::Looped { .. }));
    assert_eq!(result.path.len(), 3);
}

#[test]
fn determinism_100_runs_and_input_order_independence() {
    let s = cube_scenario(72555, 1);
    let first = run(&s).unwrap();
    let bytes = canonical(&first).unwrap();
    let digest = first.digest().unwrap();
    for _ in 0..100 {
        let r = run(&s).unwrap();
        assert_eq!(r.digest().unwrap(), digest);
        assert_eq!(canonical(&r).unwrap(), bytes);
    }
    let mut shuffled = s;
    shuffled.topology.routers.reverse();
    shuffled.topology.interfaces.reverse();
    shuffled.topology.links.reverse();
    shuffled.hosts.reverse();
    shuffled.flows.reverse();
    shuffled.events.reverse();
    assert_eq!(canonical(&run(&shuffled).unwrap()).unwrap(), bytes);
}

#[test]
fn dropped_traffic_counts_traversed_links_and_time_is_snapshot_based() {
    let mut s = cube_scenario(72555, 16);
    s.events.truncate(2);
    s.events.push(Event {
        time: 2,
        sequence: 0,
        action: EventAction::InterfaceState {
            interface: 0,
            up: false,
        },
    });
    // Fail a fabric link while retaining stale FIB; paths can traverse earlier links before dropping.
    s.events.push(Event {
        time: 3,
        sequence: 0,
        action: EventAction::LinkState { link: 0, up: false },
    });
    let r = run(&s).unwrap();
    let flows: BTreeMap<_, _> = s.flows.iter().map(|f| (f.flow_id, f)).collect();
    let mut expected = BTreeMap::new();
    for f in &r.flow_results {
        for h in &f.path {
            *expected.entry((h.link, h.router, h.next)).or_insert(0) += flows[&f.flow_id].demand;
        }
    }
    for l in &r.link_utilization {
        assert_eq!(
            l.demand,
            *expected.get(&(l.link, l.from, l.to)).unwrap_or(&0)
        );
    }
    assert!(r
        .flow_results
        .iter()
        .any(|f| !f.path.is_empty() && matches!(f.outcome, Outcome::Dropped { .. })));
}

#[test]
fn partitions_failures_and_event_order_are_explicit() {
    let mut s = cube_scenario(72555, 1);
    s.strategy = Strategy::SpfEcmp;
    s.events.truncate(2);
    for link in &s.topology.links {
        s.events.push(Event {
            time: 2,
            sequence: link.id as u64,
            action: EventAction::LinkState {
                link: link.id,
                up: false,
            },
        });
    }
    s.events.push(Event {
        time: 3,
        sequence: 0,
        action: EventAction::ObserveTopology,
    });
    s.events.push(Event {
        time: 3,
        sequence: 1,
        action: EventAction::Reconcile { router: None },
    });
    let r = run(&s).unwrap();
    assert!(r.failures.is_empty());
    assert!(r
        .flow_results
        .iter()
        .all(|f| matches!(f.outcome, Outcome::PhysicalUnreachable { .. })));
    s.events.push(s.events[0].clone());
    assert!(run(&s).unwrap_err().contains("duplicate virtual-time"));
}

#[test]
fn unsupported_graph_is_recorded_and_not_reconciled_or_filtered() {
    let (t, h) = topology_from_edges(3, &[(0, 1), (1, 2), (0, 2)]);
    let mut s = cube_scenario(0, 1);
    s.topology = t;
    s.hosts = h;
    s.flows = all_pairs(&s.hosts, 1);
    s.events.truncate(2);
    let r = run(&s).unwrap();
    assert_eq!(r.failures.len(), 1);
    assert!(!r.timeline[0].reconciled);
    assert!(matches!(
        r.failures[0].error,
        CalculationError::Unsupported { .. }
    ));
    let c = compare(&s).unwrap();
    assert!(c.spf_ecmp.failures.is_empty());
    assert!(c
        .spf_ecmp
        .flow_results
        .iter()
        .all(|f| f.outcome == Outcome::Delivered));
}

#[test]
fn per_router_reconciliation_and_stop_events() {
    let mut s = cube_scenario(72555, 1);
    s.events.clear();
    s.events.push(Event {
        time: 0,
        sequence: 0,
        action: EventAction::TrafficStart { flow_ids: None },
    });
    for router in 0..8 {
        s.events.push(Event {
            time: 1,
            sequence: router as u64,
            action: EventAction::Reconcile {
                router: Some(router),
            },
        });
    }
    s.events.push(Event {
        time: 2,
        sequence: 0,
        action: EventAction::TrafficStop { flow_ids: None },
    });
    let r = run(&s).unwrap();
    assert!(!r.timeline[1].reconciled);
    assert!(r.timeline[8].reconciled);
    assert!(r.flow_results.is_empty());
    assert_eq!(r.metrics.offered_demand, 0);
}

#[test]
fn regular_generator_degrees_connectivity_and_seed() {
    for (n, d) in [(8, 3), (16, 4), (100, 6), (1000, 4)] {
        let (t, h) = regular_graph(n, d, 42).unwrap();
        t.validate(&h).unwrap();
        let g = t.graph();
        assert_eq!(g.distances([0]).len(), n as usize);
        assert!(g.adj.values().all(|v| v.len() == d as usize));
        assert_eq!(regular_graph(n, d, 42).unwrap().0, t);
        assert_eq!(
            t.links.iter().map(|l| l.id).collect::<BTreeSet<_>>().len(),
            t.links.len()
        );
    }
}

#[test]
fn deterministic_traffic_matrices_and_comparison_under_failures() {
    let mut s = cube_scenario(72555, 1);
    for pattern in ["all-pairs", "permutation", "hub", "clique"] {
        s.flows = traffic_matrix(&s.hosts, 8, s.seed, pattern).unwrap();
        let mut reversed = s.hosts.clone();
        reversed.reverse();
        assert_eq!(
            s.flows,
            traffic_matrix(&reversed, 8, s.seed, pattern).unwrap()
        );
        let c = compare(&s).unwrap();
        for r in [&c.spraypoint, &c.spf_ecmp] {
            assert!(r.failures.is_empty());
            for snap in &r.timeline {
                if snap.reconciled && snap.topology_synchronized {
                    assert!(snap
                        .flow_results
                        .iter()
                        .all(|f| !f.physically_reachable || f.outcome == Outcome::Delivered));
                }
            }
        }
    }
}

#[test]
fn supplied_topology_does_not_change_physical_state() {
    let mut s = cube_scenario(72555, 1);
    s.strategy = Strategy::SpfEcmp;
    s.events.truncate(2);
    let mut supplied = s.topology.clone();
    supplied.links[0].up = false;
    s.events.push(Event {
        time: 2,
        sequence: 0,
        action: EventAction::TopologyUpdate {
            topology: supplied.clone(),
        },
    });
    s.events.push(Event {
        time: 2,
        sequence: 1,
        action: EventAction::Reconcile { router: None },
    });
    let r = run(&s).unwrap();
    assert_eq!(r.final_topology, s.topology);
    assert_eq!(r.final_known_topology, supplied);
    assert!(!r.timeline.last().unwrap().topology_synchronized);
    assert!(r.timeline.last().unwrap().reconciled);
}
