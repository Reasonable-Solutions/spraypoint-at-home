//! Deterministic exploratory sweeps; no timing thresholds or production changes.
mod measure;
use measure::*;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use spraypoint_core::*;
use spraypoint_sim::*;
use std::{
    collections::BTreeMap,
    fs::File,
    io::{BufRead, BufReader, BufWriter, Write},
    path::Path,
};

const N: u32 = 128;
const GRAPHS: [u64; 4] = [0, 1, 42, 72555];
const ROUTES: [u64; 5] = [0, 1, 42, 72555, 20260907];
const FAULTS: [&str; 5] = [
    "healthy",
    "link",
    "router",
    "random_two_links",
    "adjacent_two_links",
];

#[derive(Clone, Copy, Debug, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
struct Config {
    degree: u32,
    p: usize,
    h: usize,
    levels: Option<usize>,
}
impl Config {
    fn strategy(self) -> Strategy {
        Strategy::Spraypoint {
            params: Params {
                p: self.p,
                h: self.h,
                levels: self.levels,
                design_degree: self.degree as usize,
            },
        }
    }
    fn actual_levels(self) -> usize {
        let Strategy::Spraypoint { params } = self.strategy() else {
            unreachable!()
        };
        params.level_count(N as usize).unwrap()
    }
}
fn configs(degree: u32) -> Vec<Config> {
    let mut out = vec![];
    for p in [1, 2, 4] {
        for h in [1, 2, 4] {
            for levels in [Some(1), Some(2), None] {
                if p != 1 || levels.is_some() {
                    out.push(Config {
                        degree,
                        p,
                        h,
                        levels,
                    });
                }
            }
        }
    }
    out
}
fn emit(out: &mut impl Write, row: &Value) {
    serde_json::to_writer(&mut *out, row).unwrap();
    writeln!(out).unwrap();
}
fn rows(path: &str) -> Vec<Value> {
    BufReader::new(File::open(path).unwrap())
        .lines()
        .map(|line| serde_json::from_str(&line.unwrap()).unwrap())
        .collect()
}
fn config(row: &Value) -> Config {
    serde_json::from_value(row["config"].clone()).unwrap()
}
fn router_order(physical: &Topology, seed: u64, order: &str) -> Vec<Id> {
    let mut routers: Vec<_> = physical
        .routers
        .iter()
        .filter(|r| r.up)
        .map(|r| r.id)
        .collect();
    match order {
        "ascending" => {}
        "descending" => routers.reverse(),
        "hashed" => routers.sort_by_key(|r| (hash(seed, &[0x4f52444552, *r as u64]), *r)),
        _ => panic!("unknown order"),
    }
    routers
}

// Materialize any recorded recipe as a normal CLI scenario. The archived row
// number is one-based. No generator or sweep harness is needed to replay it later.
fn replay_scenario(row: &Value) -> Scenario {
    let cfg = config(row);
    let graph_seed = row["graph_seed"].as_u64().unwrap();
    let route_seed = row["route_seed"].as_u64().unwrap();
    let (topology, hosts) = regular_graph(N, cfg.degree, graph_seed).unwrap();
    let mut s = Scenario {
        version: 1,
        seed: route_seed,
        topology,
        hosts,
        flows: vec![],
        events: vec![],
        strategy: if row["strategy"] == "spf" {
            Strategy::SpfEcmp
        } else {
            cfg.strategy()
        },
    };
    let mut actions = vec![
        EventAction::Reconcile { router: None },
        EventAction::TrafficStart { flow_ids: None },
    ];
    match row["stage"].as_str().unwrap() {
        "screen" => s.topology = failure(&s.topology, graph_seed, row["fault"].as_str().unwrap()).0,
        "traffic" => {
            s.flows = flows(
                &s.hosts,
                row["pattern"].as_str().unwrap(),
                row["flows_per_pair"].as_u64().unwrap() as u32,
                row["elephant"].as_bool().unwrap(),
            )
        }
        "recovery" => {
            s.flows = flows(&s.hosts, "permutation", 4, false);
            let physical = failure(&s.topology, graph_seed, row["fault"].as_str().unwrap()).0;
            for router in physical.routers.iter().filter(|r| !r.up) {
                actions.push(EventAction::RouterState {
                    router: router.id,
                    up: false,
                });
            }
            for link in physical.links.iter().filter(|l| !l.up) {
                actions.push(EventAction::LinkState {
                    link: link.id,
                    up: false,
                });
            }
            actions.push(EventAction::ObserveTopology);
            actions.extend(
                router_order(
                    &physical,
                    route_seed,
                    row["order"].as_str().unwrap_or("ascending"),
                )
                .into_iter()
                .map(|router| EventAction::Reconcile {
                    router: Some(router),
                }),
            );
        }
        _ => panic!("unknown stage"),
    }
    s.events = actions
        .into_iter()
        .enumerate()
        .map(|(i, action)| Event {
            time: i as u64,
            sequence: 0,
            action,
        })
        .collect();
    s.normalized().unwrap()
}
fn failure(topology: &Topology, seed: u64, kind: &str) -> (Topology, u32) {
    let mut t = topology.clone();
    let router = (hash(seed, &[0x4641554c54]) % N as u64) as u32;
    let mut links: Vec<_> = t.links.iter().map(|l| l.id).collect();
    links.sort_by_key(|id| (hash(seed, &[0x4c494e4b, *id as u64]), *id));
    let selected: Vec<_> = match kind {
        "healthy" | "router" => vec![],
        "link" => links[..1].to_vec(),
        "random_two_links" => links[..2].to_vec(),
        "adjacent_two_links" => {
            let graph = t.graph();
            links
                .into_iter()
                .filter(|id| {
                    let l = &graph.links[id];
                    graph.interfaces[&l.a].router == router
                        || graph.interfaces[&l.b].router == router
                })
                .take(2)
                .collect()
        }
        _ => panic!("unknown fault"),
    };
    if kind == "router" {
        t.routers.iter_mut().find(|r| r.id == router).unwrap().up = false;
    }
    for l in &mut t.links {
        if selected.contains(&l.id) {
            l.up = false;
        }
    }
    (t, router)
}
fn screen(out: &mut impl Write) {
    for degree in [4, 8, 16] {
        for graph_seed in GRAPHS {
            let (topology, hosts) = regular_graph(N, degree, graph_seed).unwrap();
            for fault in FAULTS {
                let (physical, _) = failure(&topology, graph_seed, fault);
                // SPF is an unconditional control, including inputs rejected by SprayPoint.
                calculate(&physical, &hosts, 0, &Strategy::SpfEcmp).unwrap();
                let topology_digest = digest("sweep-topology-v1", &physical).unwrap();
                for route_seed in ROUTES {
                    for cfg in configs(degree) {
                        let result = calculate(&physical, &hosts, route_seed, &cfg.strategy());
                        if let Err(error) = &result {
                            assert!(
                                matches!(error, CalculationError::Unsupported { .. }),
                                "{error}"
                            );
                        }
                        emit(
                            out,
                            &json!({"stage":"screen", "config":cfg, "levels":cfg.actual_levels(), "graph_seed":graph_seed,
                    "route_seed":route_seed, "fault":fault, "topology_digest":topology_digest,
                    "accepted":result.is_ok(), "error":result.err()}),
                        );
                    }
                }
            }
            eprintln!("screen degree={degree} graph_seed={graph_seed} complete");
        }
    }
}
fn candidates(screen: &str) -> Vec<Config> {
    let mut counts = BTreeMap::<Config, (usize, usize)>::new();
    for row in rows(screen) {
        let count = counts.entry(config(&row)).or_default();
        count.0 += 1;
        count.1 += usize::from(row["accepted"] == true);
    }
    // Keep every configuration passing all 100 screen cases. Equivalent auto
    // and explicit level settings are represented once, by the explicit setting.
    counts
        .into_iter()
        .filter_map(|(c, (n, passed))| {
            assert_eq!(n, 100, "incomplete screen");
            (n == passed && c.levels.is_some()).then_some(c)
        })
        .collect()
}
fn traffic(out: &mut impl Write, screen_path: &str) {
    let candidates = candidates(screen_path);
    assert!(!candidates.is_empty(), "no robust candidates");
    eprintln!("traffic candidates: {candidates:?}");
    for degree in [4, 8, 16] {
        for graph_seed in GRAPHS {
            let (topology, hosts) = regular_graph(N, degree, graph_seed).unwrap();
            let environment = Environment::new(&topology, &hosts);
            let spf = calculate(&topology, &hosts, 0, &Strategy::SpfEcmp)
                .unwrap()
                .forwarding;
            for route_seed in ROUTES {
                let states: Vec<_> = candidates
                    .iter()
                    .filter(|c| c.degree == degree)
                    .map(|&cfg| {
                        let fib = calculate(&topology, &hosts, route_seed, &cfg.strategy())
                            .unwrap()
                            .forwarding;
                        let bytes = canonical(&fib).unwrap().len();
                        (cfg, fib, bytes)
                    })
                    .collect();
                for pattern in ["permutation", "hub", "clique", "all-pairs"] {
                    let counts: &[u32] = if pattern == "permutation" || pattern == "hub" {
                        &[1, 4, 16, 64]
                    } else {
                        &[1, 4]
                    };
                    for &ids in counts {
                        for elephant in [false, true] {
                            if ids == 1 && elephant {
                                continue;
                            } // Identical to the uniform case.
                            let flows = flows(&hosts, pattern, ids, elephant);
                            let baseline = environment.observe(&spf, route_seed, &flows);
                            assert_eq!(baseline.delivered, baseline.offered);
                            for (cfg, state, bytes) in &states {
                                let measured = environment.observe(state, route_seed, &flows);
                                assert_eq!(measured.delivered, measured.offered);
                                emit(
                                    out,
                                    &json!({"stage":"traffic", "config":cfg, "graph_seed":graph_seed, "route_seed":route_seed,
                            "pattern":pattern, "flows_per_pair":ids, "elephant":elephant, "fib_json_bytes":bytes,
                            "spraypoint":measured, "spf":baseline}),
                                );
                            }
                        }
                    }
                }
            }
            eprintln!("traffic degree={degree} graph_seed={graph_seed} complete");
        }
    }
}
fn winners(path: &str) -> Vec<Config> {
    let mut scores = BTreeMap::<Config, Vec<f64>>::new();
    for row in rows(path) {
        if row["pattern"] == "permutation"
            && row["flows_per_pair"] == 16
            && row["elephant"] == false
        {
            scores.entry(config(&row)).or_default().push(
                row["spraypoint"]["max_utilization"].as_f64().unwrap()
                    / row["spf"]["max_utilization"].as_f64().unwrap(),
            );
        }
    }
    for values in scores.values_mut() {
        assert_eq!(values.len(), 20);
        values.sort_by(f64::total_cmp);
    }
    [4, 8, 16]
        .into_iter()
        .filter_map(|degree| {
            scores
                .iter()
                .filter(|(c, _)| c.degree == degree)
                .min_by(|(ca, a), (cb, b)| {
                    quantile(a, 0.5)
                        .total_cmp(&quantile(b, 0.5))
                        .then(ca.cmp(cb))
                })
                .map(|(&cfg, _)| cfg)
        })
        .collect()
}
fn recovery(out: &mut impl Write, traffic_path: &str) {
    let winners = winners(traffic_path);
    eprintln!("held-out recovery candidates: {winners:?}");
    for cfg in winners {
        for graph_seed in [101, 202] {
            let (topology, hosts) = regular_graph(N, cfg.degree, graph_seed).unwrap();
            let flows = flows(&hosts, "permutation", 4, false);
            for route_seed in [303, 404] {
                for fault in ["link", "router", "adjacent_two_links"] {
                    let (physical, _) = failure(&topology, graph_seed, fault);
                    let environment = Environment::new(&physical, &hosts);
                    for (strategy_name, strategy) in
                        [("spraypoint", cfg.strategy()), ("spf", Strategy::SpfEcmp)]
                    {
                        let original = calculate(&topology, &hosts, route_seed, &strategy);
                        let desired = calculate(&physical, &hosts, route_seed, &strategy);
                        let (original, desired) = match (original, desired) {
                            (Ok(a), Ok(b)) => (a.forwarding, b.forwarding),
                            (a, b) => {
                                let initial_error = a.err();
                                let failure_error = b.err();
                                assert_eq!(strategy_name, "spraypoint");
                                for error in initial_error.iter().chain(&failure_error) {
                                    assert!(matches!(error, CalculationError::Unsupported { .. }));
                                }
                                emit(
                                    out,
                                    &json!({"stage":"recovery", "config":cfg, "graph_seed":graph_seed, "route_seed":route_seed,
                            "fault":fault, "strategy":strategy_name, "accepted":false, "initial_error":initial_error, "failure_error":failure_error}),
                                );
                                continue;
                            }
                        };
                        for order in ["ascending", "descending", "hashed"] {
                            let mut actual = original.clone();
                            for router in physical.routers.iter().filter(|r| !r.up) {
                                actual.routers.remove(&router.id);
                            }
                            let routers = router_order(&physical, route_seed, order);
                            let mut observations =
                                vec![environment.observe(&actual, route_seed, &flows)];
                            let mut operations = 0;
                            let mut changed_routers = 0;
                            for router in routers {
                                let plan = ReconcilePlan::for_router(&actual, &desired, router);
                                if !plan.operations.is_empty() {
                                    changed_routers += 1;
                                }
                                operations += plan.operations.len();
                                plan.apply(&mut actual).unwrap();
                                observations.push(environment.observe(&actual, route_seed, &flows));
                            }
                            assert_eq!(actual, desired);
                            let end = observations.last().unwrap();
                            assert_eq!(end.delivered, end.reachable);
                            let last_bad = observations
                                .iter()
                                .rposition(|m| m.delivered != m.reachable);
                            let worst_lost = observations
                                .iter()
                                .map(|m| m.reachable - m.delivered)
                                .max()
                                .unwrap();
                            let lost_demand_steps: u64 =
                                observations.iter().map(|m| m.reachable - m.delivered).sum();
                            let worst_looped = observations.iter().map(|m| m.looped).max().unwrap();
                            emit(
                                out,
                                &json!({"stage":"recovery", "config":cfg, "graph_seed":graph_seed, "route_seed":route_seed,
                        "fault":fault, "strategy":strategy_name, "accepted":true, "order":order,
                        "operations":operations, "changed_routers":changed_routers, "reachable_demand":end.reachable,
                        "permanently_unreachable_demand":end.offered-end.reachable,
                        "initial_lost_demand":observations[0].reachable-observations[0].delivered,
                        "worst_lost_demand":worst_lost, "lost_demand_steps":lost_demand_steps,
                        "worst_looped_demand":worst_looped, "stable_delivery_step":last_bad.map_or(0, |i| i+1),
                        "steps":observations.len()-1,
                        "lost_by_step":observations.iter().map(|m| m.reachable-m.delivered).collect::<Vec<_>>(),
                        "looped_by_step":observations.iter().map(|m| m.looped).collect::<Vec<_>>()}),
                            );
                        }
                    }
                }
            }
            eprintln!(
                "recovery degree={} graph_seed={graph_seed} complete",
                cfg.degree
            );
        }
    }
}
fn main() {
    let args: Vec<_> = std::env::args().collect();
    if args.get(1).map(String::as_str) == Some("replay") {
        assert_eq!(args.len(), 5, "usage: sweep replay JSONL ROW OUTPUT");
        let row: usize = args[3].parse().unwrap();
        assert!(row > 0);
        let scenario = replay_scenario(rows(&args[2]).get(row - 1).expect("row out of range"));
        let out = File::options()
            .write(true)
            .create_new(true)
            .open(&args[4])
            .unwrap();
        write_canonical(&scenario, out).unwrap();
        return;
    }
    assert!(
        (3..=4).contains(&args.len()),
        "usage: sweep screen OUTPUT | traffic OUTPUT SCREEN | recovery OUTPUT TRAFFIC"
    );
    let output = Path::new(&args[2]);
    // Refuse to overwrite evidence accidentally. Separate phases can be resumed.
    let mut out = BufWriter::new(
        File::options()
            .write(true)
            .create_new(true)
            .open(output)
            .unwrap(),
    );
    match args[1].as_str() {
        "screen" => screen(&mut out),
        "traffic" => traffic(&mut out, args.get(3).expect("screen input required")),
        "recovery" => recovery(&mut out, args.get(3).expect("traffic input required")),
        _ => panic!("unknown phase"),
    }
    out.flush().unwrap();
}
