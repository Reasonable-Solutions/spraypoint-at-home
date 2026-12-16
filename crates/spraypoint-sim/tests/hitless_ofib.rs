use spraypoint_core::*;
use spraypoint_sim::*;
use std::collections::BTreeMap;
use std::path::PathBuf;

fn assert_zero_loops_across_all_ops(
    topology: &Topology,
    hosts: &[Host],
    flows: &[Flow],
    seed: u64,
    from: &ForwardingState,
    to: &ForwardingState,
    require_zero_drops: bool,
) {
    let g = topology.graph();
    let host_map: BTreeMap<Id, Host> = hosts.iter().map(|h| (h.id, h.clone())).collect();
    let plan = ReconcilePlan::hitless_between(from, to);
    assert!(
        !plan.operations.is_empty(),
        "expected non-trivial transition plan"
    );

    let mut cur = from.clone();
    for (step_idx, op) in plan.operations.iter().enumerate() {
        cur.apply(op)
            .unwrap_or_else(|e| panic!("op {step_idx} ({op:?}) failed to apply: {e}"));
        let mut tracer = FlowTracer::new(&g, &host_map, &cur);
        for flow in flows {
            if require_zero_drops && (host_map[&flow.src].router == host_map[&flow.dst].router) {
                continue;
            }
            let res = tracer.trace(seed, flow, true);
            assert!(
                !matches!(res.outcome, Outcome::Looped { .. }),
                "transient loop at op {step_idx}/{} ({op:?}) for flow {:?}: {:?}",
                plan.operations.len(),
                flow,
                res
            );
            if require_zero_drops {
                assert_eq!(
                    res.outcome,
                    Outcome::Delivered,
                    "transient blackhole/drop at op {step_idx}/{} ({op:?}) for flow {:?}: {:?}",
                    plan.operations.len(),
                    flow,
                    res
                );
            }
        }
    }
    assert_eq!(
        &cur, to,
        "hitless_between must converge bit-for-bit to desired ForwardingState"
    );
    assert!(
        ReconcilePlan::between(&cur, to).operations.is_empty(),
        "post-hitless diff must be empty"
    );
}

#[test]
fn part2_transient_loop_fixture_eliminated_by_staged_reverse_kahn() {
    let fixture =
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../docs/sweeps/transient-loop.json");
    let raw = std::fs::read_to_string(&fixture).expect("transient-loop.json exists");
    let orig: Scenario = serde_json::from_str(&raw).expect("valid scenario JSON");

    // 1. Reproduce Part 2's retained router-by-router transient loop (12,288 / 524,288 = 2.34%).
    let orig_res = run(&orig).expect("original scenario runs");
    assert!(orig_res.failures.is_empty());
    let orig_worst_loop = orig_res
        .timeline
        .iter()
        .map(|s| s.metrics.looped_demand)
        .max()
        .unwrap_or(0);
    assert_eq!(
        orig_worst_loop, 12_288,
        "Part 2 transient-loop.json baseline must peak at 12,288 looped demand"
    );

    // 2. Replace the post-failure per-router Reconcile steps with a single ReconcileStaged event.
    let obs_pos = orig
        .events
        .iter()
        .position(|e| matches!(e.action, EventAction::ObserveTopology))
        .expect("ObserveTopology event present");
    let mut staged = orig.clone();
    let obs_time = staged.events[obs_pos].time;
    let obs_seq = staged.events[obs_pos].sequence;
    staged.events.truncate(obs_pos + 1);
    staged.events.push(Event {
        time: obs_time,
        sequence: obs_seq + 1,
        action: EventAction::ReconcileStaged,
    });

    let staged_res = run(&staged).expect("staged scenario runs");
    assert!(staged_res.failures.is_empty());
    assert_eq!(
        staged_res.final_forwarding_state, orig_res.final_forwarding_state,
        "staged reconciliation must converge to the exact same final FIB"
    );

    let wave_snapshots = &staged_res.timeline[(obs_pos + 1)..];
    assert!(
        wave_snapshots.len() >= 2 && wave_snapshots.len() <= 10,
        "expected compact O(diameter) parallel wave count on 128-router expander, got {}",
        wave_snapshots.len()
    );
    let staged_worst_loop = wave_snapshots
        .iter()
        .map(|s| s.metrics.looped_demand)
        .max()
        .unwrap_or(0);
    assert_eq!(
        staged_worst_loop, 0,
        "reverse-Kahn staged waves must achieve ZERO transient loops across all waves"
    );
    assert_eq!(
        wave_snapshots.last().unwrap().metrics.delivered_demand,
        524_288
    );
}

#[test]
fn graceful_drain_restoration_and_dag_swaps_are_hitless_at_every_single_operation() {
    let scenario = cube_scenario(72555, 8);
    let topo = &scenario.topology;
    let hosts = &scenario.hosts;
    let flows = &scenario.flows;
    let seed = scenario.seed;

    let sketches: Vec<FlowSketchSpec> = (0..8u32)
        .map(|r| FlowSketchSpec {
            src_router: r,
            dst_host: (r + 3) % 8,
            sum_d: 100,
            sum_d2: 10_000,
            elastic_streams: 0,
        })
        .collect();

    let strategies = [
        scenario.strategy.clone(),
        Strategy::SprayDag {
            dag: PointingDag::DrainRankDag {
                drained_routers: vec![3],
                max_fanout: None,
            },
            weights: SprayWeights::NormalizedHopDecay {
                max_weight: 252,
                decay: 4,
                prune_subquantum: false,
            },
        },
        Strategy::SprayDag {
            dag: PointingDag::Slack1Dag { max_fanout: None },
            weights: SprayWeights::NormalizedHopDecay {
                max_weight: 252,
                decay: 4,
                prune_subquantum: true,
            },
        },
        Strategy::SprayDag {
            dag: PointingDag::HarmonicDag {
                max_fanout: Some(2),
                conductance_weighted: true,
            },
            weights: SprayWeights::CapacityHopDecay {
                max_weight: 252,
                decay: 4,
                prune_subquantum: false,
            },
        },
        Strategy::ChernoffReweight {
            base: Box::new(Strategy::SprayDag {
                dag: PointingDag::ShortestPathDag { max_fanout: None },
                weights: SprayWeights::CapacityHopDecay {
                    max_weight: 252,
                    decay: 2,
                    prune_subquantum: false,
                },
            }),
            sketches,
            max_weight: 252,
            prune_subquantum: true,
            resolved: vec![],
        },
        Strategy::SpfEcmp,
    ];

    let fibs: Vec<ForwardingState> = strategies
        .iter()
        .map(|st| calculate(topo, hosts, seed, st).unwrap().forwarding)
        .collect();

    // 1. Live DAG migrations & graceful DrainRankDag drain/undrain:
    //    ZERO transient loops AND ZERO packet drops at EVERY single ForwardingOperation!
    for pair in fibs.windows(2) {
        assert_zero_loops_across_all_ops(topo, hosts, flows, seed, &pair[0], &pair[1], true);
    }
    // Also check reverse migration SpfEcmp -> WaypointRings!
    assert_zero_loops_across_all_ops(
        topo,
        hosts,
        flows,
        seed,
        fibs.last().unwrap(),
        &fibs[0],
        true,
    );

    // 2. Unplanned link failure + subsequent link restoration across every single operation:
    //    - Failure recovery: 0 transient loops at every operation!
    //    - Link restoration (physical link already back up): 0 transient loops AND 0 drops at every op!
    let mut failed_topo = topo.clone();
    failed_topo.links[0].up = false;
    for strat in [&strategies[0], &strategies[2], &strategies[5]] {
        let healthy_fib = calculate(topo, hosts, seed, strat).unwrap().forwarding;
        let failed_fib = calculate(&failed_topo, hosts, seed, strat)
            .unwrap()
            .forwarding;
        // Unplanned failure on `failed_topo`: 0 loops at every single op
        assert_zero_loops_across_all_ops(
            &failed_topo,
            hosts,
            flows,
            seed,
            &healthy_fib,
            &failed_fib,
            false,
        );
        // Link restoration on `topo` (link 0 physically up again): 0 loops AND 0 drops at every single op!
        assert_zero_loops_across_all_ops(topo, hosts, flows, seed, &failed_fib, &healthy_fib, true);
    }
}
