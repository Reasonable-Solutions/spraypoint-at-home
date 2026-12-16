use proptest::prelude::*;
use spraypoint_core::*;
use spraypoint_sim::*;
use std::collections::{BTreeMap, BTreeSet};

fn failure(error: impl std::fmt::Display) -> TestCaseError {
    TestCaseError::fail(error.to_string())
}

fn recover(
    actual: &ForwardingState,
    target: &ForwardingState,
    seed: u64,
) -> Result<(), TestCaseError> {
    let plan = ReconcilePlan::between(actual, target);
    let mut cuts: BTreeSet<_> = [
        0,
        plan.operations.len(),
        (seed as usize) % (plan.operations.len() + 1),
    ]
    .into();
    if plan.operations.len() <= 16 {
        cuts.extend(0..=plan.operations.len());
    }
    let before = canonical(actual).unwrap();
    for cut in cuts {
        let mut interrupted = actual.clone();
        for operation in &plan.operations[..cut] {
            interrupted.apply(operation).map_err(failure)?;
        }
        ReconcilePlan::between(&interrupted, target)
            .apply(&mut interrupted)
            .map_err(failure)?;
        prop_assert_eq!(&interrupted, target, "recovery after operation {}", cut);
        prop_assert!(ReconcilePlan::between(&interrupted, target)
            .operations
            .is_empty());
        prop_assert_eq!(
            &canonical(actual).unwrap(),
            &before,
            "mutation leaked to prior FIB"
        );
    }
    Ok(())
}

// Reference event interpreter deliberately recalculates every desired FIB,
// applies individual backend operations, rebuilds physical graphs and performs
// linear route lookup. It shares no observation/calculation/prefix caches.
pub fn check(scenario: &Scenario) -> Result<(), TestCaseError> {
    let s = scenario.normalized().map_err(failure)?;
    let result = run(&s).map_err(failure)?;
    let mut physical = s.topology.clone();
    let mut known = physical.clone();
    let mut installed = ForwardingState::default();
    let mut desired = ForwardingState::default();
    let mut successful_view = None;
    let mut active = BTreeSet::new();
    let mut failures = Vec::new();
    let hosts: BTreeMap<_, _> = s.hosts.iter().map(|h| (h.id, h.clone())).collect();
    let mut snapshots = result.timeline.iter();
    for event in &s.events {
        let mut expected_plans = vec![ReconcilePlan::default()];
        match &event.action {
            EventAction::LinkState { link, up } => {
                physical
                    .links
                    .iter_mut()
                    .find(|l| l.id == *link)
                    .unwrap()
                    .up = *up
            }
            EventAction::InterfaceState { interface, up } => {
                physical
                    .interfaces
                    .iter_mut()
                    .find(|i| i.id == *interface)
                    .unwrap()
                    .up = *up
            }
            EventAction::RouterState { router, up } => {
                physical
                    .routers
                    .iter_mut()
                    .find(|r| r.id == *router)
                    .unwrap()
                    .up = *up;
                if !up {
                    installed.routers.remove(router);
                }
            }
            EventAction::ObserveTopology => known = physical.clone(),
            EventAction::TopologyUpdate { topology } => known = topology.clone(),
            EventAction::TrafficStart { flow_ids } => {
                active.extend(
                    flow_ids
                        .clone()
                        .unwrap_or_else(|| s.flows.iter().map(|f| f.flow_id).collect()),
                );
            }
            EventAction::TrafficStop { flow_ids } => match flow_ids {
                None => active.clear(),
                Some(ids) => active.retain(|id| !ids.contains(id)),
            },
            EventAction::Reconcile { router } => {
                match calculate(&known, &s.hosts, s.seed, &s.strategy) {
                    Ok(calculation) => {
                        desired = calculation.forwarding;
                        successful_view = Some(known.clone());
                        let mut target = installed.clone();
                        match router {
                            None => target = desired.clone(),
                            Some(router) => match desired.routers.get(router) {
                                Some(fib) => {
                                    target.routers.insert(*router, fib.clone());
                                }
                                None => {
                                    target.routers.remove(router);
                                }
                            },
                        }
                        recover(
                            &installed,
                            &target,
                            hash(s.seed, &[event.time, event.sequence]),
                        )?;
                        expected_plans = vec![ReconcilePlan::between(&installed, &target)];
                    }
                    Err(error) => {
                        prop_assert!(
                            matches!(s.strategy, spraypoint_core::Strategy::Spraypoint { .. }),
                            "SPF rejected a valid generated scenario: {:?}",
                            error
                        );
                        prop_assert!(
                            matches!(error, CalculationError::Unsupported { .. }),
                            "unexpected calculation failure: {:?}",
                            error
                        );
                        failures.push(Failure {
                            time: event.time,
                            sequence: event.sequence,
                            error,
                        });
                    }
                }
            }
            EventAction::ReconcileStaged => {
                match calculate(&known, &s.hosts, s.seed, &s.strategy) {
                    Ok(calculation) => {
                        desired = calculation.forwarding;
                        successful_view = Some(known.clone());
                        let waves = ReconcilePlan::staged_between(&installed, &desired);
                        if !waves.is_empty() {
                            expected_plans = waves;
                        }
                    }
                    Err(error) => {
                        prop_assert!(
                            matches!(s.strategy, spraypoint_core::Strategy::Spraypoint { .. }),
                            "SPF rejected a valid generated scenario: {:?}",
                            error
                        );
                        prop_assert!(
                            matches!(error, CalculationError::Unsupported { .. }),
                            "unexpected calculation failure: {:?}",
                            error
                        );
                        failures.push(Failure {
                            time: event.time,
                            sequence: event.sequence,
                            error,
                        });
                    }
                }
            }
        }
        for expected_plan in expected_plans {
            expected_plan.apply(&mut installed).map_err(failure)?;
            let snapshot = snapshots
                .next()
                .ok_or_else(|| failure("missing timeline snapshot"))?;
            prop_assert_eq!(
                (snapshot.time, snapshot.sequence),
                (event.time, event.sequence)
            );
            prop_assert_eq!(&snapshot.operations, &expected_plan.operations);
            prop_assert_eq!(
                &snapshot.forwarding_digest,
                &digest("forwarding-v1", &installed).unwrap()
            );
            prop_assert_eq!(snapshot.topology_synchronized, known == physical);
            prop_assert_eq!(
                snapshot.reconciled,
                successful_view.as_ref() == Some(&known) && installed == desired
            );

            let graph = physical.graph();
            let active_flows: Vec<_> = s
                .flows
                .iter()
                .filter(|f| active.contains(&f.flow_id))
                .collect();
            let expected_flows: Vec<_> = active_flows
                .iter()
                .map(|flow| {
                    let src = &hosts[&flow.src];
                    let dst = &hosts[&flow.dst];
                    let reachable = graph.host_up(src)
                        && graph.host_up(dst)
                        && graph.distances([src.router]).contains_key(&dst.router);
                    trace_flow(&graph, &hosts, &installed, s.seed, flow, reachable)
                })
                .collect();
            prop_assert_eq!(&*snapshot.flow_results, &expected_flows);
            let mut loads = BTreeMap::new();
            for link in &physical.links {
                let a = graph.interfaces[&link.a].router;
                let b = graph.interfaces[&link.b].router;
                for (from, to) in [(a, b), (b, a)] {
                    loads.insert((link.id, from, to), (0u64, link.capacity));
                }
            }
            let mut offered = 0;
            let mut delivered = 0;
            let mut dropped = 0;
            let mut looped = 0;
            let mut delivered_hops = Vec::new();
            for (flow, traced) in active_flows.iter().zip(&expected_flows) {
                offered += flow.demand;
                match traced.outcome {
                    Outcome::Delivered => {
                        delivered += flow.demand;
                        delivered_hops.push(traced.hop_count);
                    }
                    Outcome::Looped { .. } => looped += flow.demand,
                    _ => dropped += flow.demand,
                }
                if snapshot.reconciled && snapshot.topology_synchronized {
                    prop_assert!(
                        !traced.physically_reachable || traced.outcome == Outcome::Delivered
                    );
                }
                for hop in &traced.path {
                    loads.get_mut(&(hop.link, hop.router, hop.next)).unwrap().0 += flow.demand;
                }
            }
            prop_assert_eq!(snapshot.link_utilization.len(), loads.len());
            for load in &snapshot.link_utilization {
                prop_assert_eq!(
                    (load.demand, load.capacity),
                    loads[&(load.link, load.from, load.to)]
                );
            }
            let metrics = &snapshot.metrics;
            prop_assert_eq!(
                (
                    metrics.offered_demand,
                    metrics.delivered_demand,
                    metrics.dropped_demand,
                    metrics.looped_demand
                ),
                (offered, delivered, dropped, looped)
            );
            delivered_hops.sort_unstable();
            prop_assert_eq!(&metrics.delivered_hops, &delivered_hops);
            let pairs: BTreeSet<_> = active_flows.iter().map(|f| (f.src, f.dst)).collect();
            prop_assert_eq!(metrics.diversity.len(), pairs.len());
            for (&(src, dst), diversity) in pairs.iter().zip(&metrics.diversity) {
                let paths: BTreeSet<Vec<_>> = active_flows
                    .iter()
                    .zip(&expected_flows)
                    .filter(|(f, r)| {
                        (f.src, f.dst) == (src, dst) && r.outcome == Outcome::Delivered
                    })
                    .map(|(_, r)| r.path.iter().map(|h| (h.link, h.router, h.next)).collect())
                    .collect();
                let first_hops: BTreeSet<_> = paths.iter().filter_map(|p| p.first()).collect();
                let exposed = match installed.routers.get(&hosts[&src].router) {
                    Some(fib) => match fib.lookup(Context::Spray, hosts[&dst].address) {
                        Some(Entry {
                            action: Action::Group { id },
                            ..
                        }) => fib.groups.get(id).map_or(0, |group| group.len()),
                        _ => 0,
                    },
                    None => 0,
                };
                prop_assert_eq!(
                    diversity,
                    &Diversity {
                        src,
                        dst,
                        sampled_paths: paths.len(),
                        sampled_first_hops: first_hops.len(),
                        exposed_first_hops: exposed,
                    }
                );
            }
            let ratio = &metrics.max_link_utilization;
            prop_assert!(ratio.denominator > 0);
            prop_assert!(loads
                .values()
                .all(|&(d, c)| d as u128 * ratio.denominator as u128
                    <= ratio.numerator as u128 * c as u128));
            prop_assert!(
                ratio.numerator == 0
                    || loads
                        .values()
                        .any(|&(d, c)| d as u128 * ratio.denominator as u128
                            == ratio.numerator as u128 * c as u128)
            );
        }
    }
    prop_assert!(snapshots.next().is_none());
    prop_assert_eq!(&result.failures, &failures);
    prop_assert_eq!(&result.final_topology, &physical);
    prop_assert_eq!(&result.final_known_topology, &known);
    prop_assert_eq!(&result.final_forwarding_state, &installed);
    prop_assert_eq!(&result.final_desired_state, &desired);
    if let Some(last) = result.timeline.last() {
        prop_assert_eq!(&result.flow_results, &last.flow_results);
        prop_assert_eq!(&result.link_utilization, &last.link_utilization);
        prop_assert_eq!(&result.metrics, &last.metrics);
    }

    let bytes = canonical(&result).unwrap();
    let decoded: SimulationResult = serde_json::from_slice(&bytes).map_err(failure)?;
    prop_assert_eq!(&decoded, &result);
    prop_assert_eq!(&canonical(&decoded).unwrap(), &bytes);
    prop_assert_eq!(decoded.digest().unwrap(), result.digest().unwrap());
    let scenario_bytes = canonical(&s).unwrap();
    prop_assert_eq!(
        serde_json::from_slice::<Scenario>(&scenario_bytes).map_err(failure)?,
        s.clone()
    );

    let mut reordered = s.clone();
    for topology in
        std::iter::once(&mut reordered.topology).chain(reordered.events.iter_mut().filter_map(
            |event| match &mut event.action {
                EventAction::TopologyUpdate { topology } => Some(topology),
                _ => None,
            },
        ))
    {
        topology.routers.reverse();
        topology.links.reverse();
        topology.interfaces.reverse();
    }
    reordered.hosts.reverse();
    reordered.flows.reverse();
    reordered.events.reverse();
    prop_assert_eq!(
        &canonical(&run(&reordered).map_err(failure)?).unwrap(),
        &bytes
    );
    let mut edited = result.clone();
    edited.metrics.offered_demand = u64::MAX;
    edited.flow_results.clear();
    if let Some(snapshot) = edited.timeline.last_mut() {
        snapshot.link_utilization.clear();
    }
    if let Some(fib) = edited.final_forwarding_state.routers.values_mut().next() {
        if let Some(group) = fib.groups.values_mut().next() {
            group[0].weight += 1;
        }
        fib.spray.clear();
    }
    prop_assert_eq!(
        canonical(&result).unwrap(),
        bytes,
        "mutating a cloned result affected its source"
    );
    Ok(())
}
