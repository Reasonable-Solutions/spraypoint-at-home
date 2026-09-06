//! Isolated costs on an accepted fixture. Timings are exploratory, not CI thresholds.
use spraypoint_core::*;
use spraypoint_sim::*;
use std::{collections::BTreeMap, hint::black_box, time::Instant};

fn measure<T>(phase: &str, f: impl FnOnce() -> T) -> T {
    let start = Instant::now();
    let value = f();
    println!("{phase},{}", start.elapsed().as_micros());
    value
}

fn main() {
    let mut scenario = generated_with_traffic(1000, 64, 42, 16, "permutation").unwrap();
    scenario.strategy = Strategy::Spraypoint {
        params: Params {
            p: 4,
            h: 2,
            levels: None,
            design_degree: 64,
        },
    };
    println!("phase,microseconds");
    let calculation = measure("calculate_including_verify", || {
        calculate(
            &scenario.topology,
            &scenario.hosts,
            scenario.seed,
            &scenario.strategy,
        )
        .unwrap()
    });
    let state = &calculation.forwarding;
    measure("verify", || {
        validate_forwarding(&scenario.topology, &scenario.hosts, state).unwrap()
    });
    measure("digest", || {
        black_box(digest("forwarding-v1", state).unwrap())
    });
    let bytes = measure("canonical_json", || canonical(state).unwrap());
    eprintln!(
        "routers=1000 degree=64 flows={} state_bytes={}",
        scenario.flows.len(),
        bytes.len()
    );
    drop(bytes);
    let graph = scenario.topology.graph();
    let hosts: BTreeMap<_, _> = scenario.hosts.iter().map(|h| (h.id, h.clone())).collect();
    let reference: Vec<_> = measure("trace_linear", || {
        scenario
            .flows
            .iter()
            .map(|flow| trace_flow(&graph, &hosts, state, scenario.seed, flow, true))
            .collect()
    });
    assert!(reference
        .iter()
        .all(|flow| flow.outcome == Outcome::Delivered));
    let mut tracer = FlowTracer::new(&graph, &hosts, state);
    for phase in ["trace_indexed_cold", "trace_indexed_warm"] {
        let results: Vec<_> = measure(phase, || {
            scenario
                .flows
                .iter()
                .map(|flow| tracer.trace(scenario.seed, flow, true))
                .collect()
        });
        assert_eq!(results, reference);
    }
    measure("unchanged_reconcile", || {
        assert!(ReconcilePlan::between(state, state).operations.is_empty());
    });
    measure("unchanged_single_router_reconcile", || {
        assert!(ReconcilePlan::for_router(state, state, 0)
            .operations
            .is_empty());
    });
    // Event-heavy fixtures distinguish reuse across observations from fast
    // one-off tracing. Output still includes every requested snapshot.
    for changing in [false, true] {
        let mut repeated = generated_with_traffic(100, 6, 42, 16, "permutation").unwrap();
        for time in 1..=64 {
            let action = if changing {
                if time % 2 == 0 {
                    EventAction::TrafficStart {
                        flow_ids: Some(vec![0, 1, 2, 3]),
                    }
                } else {
                    EventAction::TrafficStop {
                        flow_ids: Some(vec![0, 1, 2, 3]),
                    }
                }
            } else {
                EventAction::ObserveTopology
            };
            repeated.events.push(Event {
                time,
                sequence: 0,
                action,
            });
        }
        let phase = if changing {
            "changing_traffic_66_events"
        } else {
            "steady_traffic_66_events"
        };
        let result = measure(phase, || run(&repeated).unwrap());
        assert!(result.failures.is_empty());
        assert_eq!(result.timeline.len(), 66);
        assert!(result
            .flow_results
            .iter()
            .all(|flow| flow.outcome == Outcome::Delivered));
    }
}
