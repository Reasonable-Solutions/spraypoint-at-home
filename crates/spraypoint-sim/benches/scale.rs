//! Wall-clock measurement belongs only in this external benchmark harness.
use spraypoint_core::*;
use spraypoint_sim::*;
use std::time::Instant;

fn main() {
    println!("routers,degree,p,h,seed,calculation_us,simulation_us,state_bytes,flows,accepted");
    for (n, d, p, h) in [
        (8, 4, 1, 1),
        (8, 6, 1, 1),
        (16, 4, 2, 2),
        (16, 6, 2, 2),
        (100, 4, 2, 2),
        (100, 6, 2, 2),
        (1000, 4, 2, 2),
        (1000, 6, 2, 2),
        (1000, 64, 4, 2),
    ] {
        let seed = 42;
        let (topology, hosts) = regular_graph(n, d, seed).unwrap();
        let params = Params {
            p,
            h,
            levels: if p == 1 { Some(1) } else { None },
            design_degree: d as usize,
        };
        let mut flows = vec![];
        // Fixed permutation plus hub traffic, O(n), with 16 flow IDs per pair.
        for src in 0..n {
            for dst in [(src + 1) % n, 0] {
                if src == dst {
                    continue;
                }
                for _ in 0..16 {
                    flows.push(Flow {
                        src,
                        dst,
                        demand: 1,
                        flow_id: flows.len() as u64,
                    });
                }
            }
        }
        let s = Scenario {
            version: 1,
            seed,
            topology,
            hosts,
            flows,
            strategy: Strategy::Spraypoint { params },
            events: vec![
                Event {
                    time: 0,
                    sequence: 0,
                    action: EventAction::Reconcile { router: None },
                },
                Event {
                    time: 1,
                    sequence: 0,
                    action: EventAction::TrafficStart { flow_ids: None },
                },
            ],
        };
        let start = Instant::now();
        let c = calculate(&s.topology, &s.hosts, seed, &s.strategy);
        let calc_time = start.elapsed().as_micros();
        let bytes = c
            .as_ref()
            .map(|c| canonical(&c.forwarding).unwrap().len())
            .unwrap_or(0);
        let start = Instant::now();
        let r = run(&s).unwrap();
        let simulation_time = start.elapsed().as_micros();
        if r.failures.is_empty() {
            assert!(r
                .flow_results
                .iter()
                .all(|f| f.outcome == Outcome::Delivered));
        }
        println!(
            "{n},{d},{p},{h},{seed},{calc_time},{simulation_time},{bytes},{},{}",
            s.flows.len(),
            r.failures.is_empty()
        );
        // Every requested scale also executes a routable baseline, even on a rejected SprayPoint graph.
        let mut baseline = s;
        baseline.strategy = Strategy::SpfEcmp;
        let start = Instant::now();
        let r = run(&baseline).unwrap();
        assert!(r.failures.is_empty());
        assert!(r
            .flow_results
            .iter()
            .all(|f| f.outcome == Outcome::Delivered));
        println!(
            "{n},{d},0,0,{seed},0,{},{},{},{}",
            start.elapsed().as_micros(),
            canonical(&r.final_forwarding_state).unwrap().len(),
            baseline.flows.len(),
            r.failures.is_empty()
        );
    }
}
