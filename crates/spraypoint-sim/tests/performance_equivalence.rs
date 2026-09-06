use spraypoint_core::*;
use spraypoint_sim::*;
use std::collections::BTreeMap;

#[test]
fn retained_snapshots_operations_and_desired_state_are_isolated_from_mutations() {
    let mut s = cube_scenario(72555, 4);
    s.events = [
        EventAction::Reconcile { router: None },
        EventAction::TrafficStart { flow_ids: None },
        EventAction::ObserveTopology,
    ]
    .into_iter()
    .enumerate()
    .map(|(time, action)| Event {
        time: time as u64,
        sequence: 0,
        action,
    })
    .collect();
    let mut result = run(&s).unwrap();
    let original = canonical(&result.final_desired_state).unwrap();
    let last = result.timeline.last().unwrap();
    assert!(std::ptr::eq(&*result.flow_results, &*last.flow_results));
    assert!(std::ptr::eq(
        &*result.final_forwarding_state.routers[&0],
        &*result.final_desired_state.routers[&0]
    ));
    let desired = result.final_desired_state.clone();
    let timeline = result.timeline.clone();
    result
        .final_forwarding_state
        .routers
        .get_mut(&0)
        .unwrap()
        .groups
        .get_mut(&0)
        .unwrap()[0]
        .weight += 1;
    result.flow_results[0].path.clear();
    result.link_utilization[0].demand += 1;
    result.metrics.offered_demand += 1;
    assert_eq!(result.final_desired_state, desired);
    assert_eq!(result.timeline, timeline);
    let restored: ForwardingState = serde_json::from_slice(&original).unwrap();
    assert_eq!(canonical(&restored).unwrap(), original);
    assert_eq!(restored, desired);
}

#[test]
fn batch_tracing_matches_one_off_on_stale_and_incomplete_fibs() {
    let mut s = cube_scenario(72555, 4);
    let state = calculate(&s.topology, &s.hosts, s.seed, &s.strategy)
        .unwrap()
        .forwarding;
    let mut broken = state.clone();
    broken.routers.get_mut(&0).unwrap().groups.clear();
    broken.routers.get_mut(&1).unwrap().pointing.insert(
        u32::MAX,
        Entry {
            prefix: Prefix {
                network: s.hosts[2].address,
                length: 32,
            },
            action: Action::Deliver {
                host: 999,
                interface: 1,
            },
        },
    );
    let hosts: BTreeMap<_, _> = s.hosts.iter().map(|h| (h.id, h.clone())).collect();
    for failed in [false, true] {
        s.topology.links[0].up = !failed;
        let graph = s.topology.graph();
        for installed in [&ForwardingState::default(), &state, &broken] {
            let mut tracer = FlowTracer::new(&graph, &hosts, installed);
            for flow in &s.flows {
                assert_eq!(
                    tracer.trace(s.seed, flow, true),
                    trace_flow(&graph, &hosts, installed, s.seed, flow, true)
                );
            }
        }
    }
}

#[test]
fn cached_snapshots_match_independent_recalculation_and_reconciliation() {
    let mut s = cube_scenario(72555, 1);
    s.events = [
        EventAction::Reconcile { router: None },
        EventAction::TrafficStart { flow_ids: None },
        EventAction::Reconcile { router: Some(0) },
        EventAction::RouterState {
            router: 0,
            up: false,
        },
        // Reuse the supplied view even though physical state changed.
        EventAction::Reconcile { router: Some(0) },
        EventAction::ObserveTopology,
        EventAction::Reconcile { router: None },
        EventAction::RouterState {
            router: 0,
            up: true,
        },
        EventAction::Reconcile { router: Some(0) },
        EventAction::ObserveTopology,
        EventAction::Reconcile { router: Some(0) },
        EventAction::Reconcile { router: None },
        EventAction::TrafficStop { flow_ids: None },
    ]
    .into_iter()
    .enumerate()
    .map(|(time, action)| Event {
        time: time as u64,
        sequence: 0,
        action,
    })
    .collect();
    let result = run(&s).unwrap();
    let mut physical = s.topology.clone();
    let mut known = physical.clone();
    let mut installed = ForwardingState::default();
    for (event, snapshot) in s.events.iter().zip(&result.timeline) {
        let mut expected = ReconcilePlan::default();
        match event.action {
            EventAction::RouterState { router, up } => {
                physical
                    .routers
                    .iter_mut()
                    .find(|r| r.id == router)
                    .unwrap()
                    .up = up;
                if !up {
                    installed.routers.remove(&router);
                }
            }
            EventAction::ObserveTopology => known = physical.clone(),
            EventAction::Reconcile { router } => {
                let desired = calculate(&known, &s.hosts, s.seed, &s.strategy)
                    .unwrap()
                    .forwarding;
                let mut target = desired.clone();
                if let Some(router) = router {
                    target = installed.clone();
                    match desired.routers.get(&router) {
                        Some(fib) => {
                            target.routers.insert(router, fib.clone());
                        }
                        None => {
                            target.routers.remove(&router);
                        }
                    }
                }
                expected = ReconcilePlan::between(&installed, &target);
                expected.apply(&mut installed).unwrap();
            }
            _ => {}
        }
        assert_eq!(snapshot.operations, expected.operations);
        assert_eq!(
            snapshot.forwarding_digest,
            digest("forwarding-v1", &installed).unwrap()
        );
    }
    assert_eq!(result.final_forwarding_state, installed);
    let last = result.timeline.last().unwrap();
    assert_eq!(result.flow_results, last.flow_results);
    assert_eq!(result.metrics, last.metrics);
    assert_eq!(result.link_utilization, last.link_utilization);
}

#[test]
fn unsuccessful_calculations_still_emit_each_failure() {
    let mut s = cube_scenario(0, 1);
    let (topology, hosts) = topology_from_edges(3, &[(0, 1), (1, 2), (0, 2)]);
    s.topology = topology;
    s.hosts = hosts;
    s.flows = all_pairs(&s.hosts, 1);
    s.events = (0..3)
        .map(|time| Event {
            time,
            sequence: 0,
            action: EventAction::Reconcile { router: None },
        })
        .collect();
    let result = run(&s).unwrap();
    assert_eq!(result.failures.len(), 3);
    assert!(result
        .timeline
        .iter()
        .all(|s| s.operations.is_empty() && !s.reconciled));
    s.events.clear();
    let empty = run(&s).unwrap();
    assert!(empty.timeline.is_empty());
    assert_eq!(empty.metrics.offered_demand, 0);
}
