use spraypoint_core::*;
use spraypoint_graph as graph;
use spraypoint_sim as sim;

fn network_to_topology(net: &graph::Network) -> (Topology, Vec<Host>) {
    let edges: Vec<(Id, Id)> = net.edges.iter().map(|e| (e.a, e.b)).collect();
    sim::topology_from_edges(net.nodes.len() as Id, &edges)
}

fn mean_pointing_fanout(state: &ForwardingState) -> f64 {
    let mut sum = 0usize;
    let mut count = 0usize;
    for fib in state.routers.values() {
        for entry in fib.pointing.values() {
            if let Action::Group { id } = entry.action {
                sum += fib.groups[&id].len();
                count += 1;
            }
        }
    }
    if count == 0 {
        0.0
    } else {
        sum as f64 / count as f64
    }
}

fn run_census() -> Result<(), String> {
    println!("## Experiment A: Exhaustive n = 2..=8 Connected-Graph Census (12,112 graphs)\n");
    let mut total_graphs = 0usize;
    let mut wp_strict_ok = 0usize;
    let mut wp_bounded_ok = 0usize;
    let mut spf_dag_ok = 0usize;
    let mut slack1_ok = 0usize;
    let mut slack1_nd4_ok = 0usize;

    let seed = 1u64;
    let nd4 = SprayWeights::NormalizedHopDecay {
        max_weight: 252,
        decay: 4,
        prune_subquantum: false,
    };

    println!("| n | Connected Graphs | WaypointRings Strict (p=1,h=1,l=1) | WaypointRings Bounded (p=2,h=2,l=1) | ShortestPathDag | Slack1Dag | Slack1Dag + nd4 |");
    println!("| ---: | ---: | ---: | ---: | ---: | ---: | ---: |");

    for n in 2..=8u32 {
        let nets = graph::census(n, None, None, None)?;
        let count = nets.len();
        let mut ws = 0usize;
        let mut wb = 0usize;
        let mut sd = 0usize;
        let mut sl = 0usize;
        let mut sln = 0usize;

        for net in &nets {
            let (topo, hosts) = network_to_topology(net);
            let deg = net.edges.len().mul_ceil_or_min(n as usize);
            let p1 = Params {
                p: 1,
                h: 1,
                levels: Some(1),
                design_degree: deg,
            };
            let p2 = Params {
                p: 2,
                h: 2,
                levels: Some(1),
                design_degree: deg,
            };
            if calculate_with_policy(
                &topo,
                &hosts,
                seed,
                &Strategy::Spraypoint { params: p1 },
                ConstructionPolicy::Strict,
            )
            .is_ok()
            {
                ws += 1;
            }
            if calculate_with_policy(
                &topo,
                &hosts,
                seed,
                &Strategy::Spraypoint { params: p2 },
                ConstructionPolicy::BoundedSmallV1,
            )
            .is_ok()
            {
                wb += 1;
            }
            if calculate(
                &topo,
                &hosts,
                seed,
                &Strategy::SprayDag {
                    dag: PointingDag::ShortestPathDag { max_fanout: None },
                    weights: SprayWeights::Uniform,
                },
            )
            .is_ok()
            {
                sd += 1;
            }
            if calculate(
                &topo,
                &hosts,
                seed,
                &Strategy::SprayDag {
                    dag: PointingDag::Slack1Dag { max_fanout: None },
                    weights: SprayWeights::Uniform,
                },
            )
            .is_ok()
            {
                sl += 1;
            }
            if calculate(
                &topo,
                &hosts,
                seed,
                &Strategy::SprayDag {
                    dag: PointingDag::Slack1Dag { max_fanout: None },
                    weights: nd4,
                },
            )
            .is_ok()
            {
                sln += 1;
            }
        }
        total_graphs += count;
        wp_strict_ok += ws;
        wp_bounded_ok += wb;
        spf_dag_ok += sd;
        slack1_ok += sl;
        slack1_nd4_ok += sln;
        println!(
            "| {n} | {count} | {ws} ({:.2}%) | {wb} ({:.2}%) | {sd} ({:.2}%) | {sl} ({:.2}%) | {sln} ({:.2}%) |",
            100.0 * ws as f64 / count as f64,
            100.0 * wb as f64 / count as f64,
            100.0 * sd as f64 / count as f64,
            100.0 * sl as f64 / count as f64,
            100.0 * sln as f64 / count as f64,
        );
    }
    println!(
        "| **Total** | **{total_graphs}** | **{wp_strict_ok} ({:.2}%)** | **{wp_bounded_ok} ({:.2}%)** | **{spf_dag_ok} ({:.2}%)** | **{slack1_ok} ({:.2}%)** | **{slack1_nd4_ok} ({:.2}%)** |\n",
        100.0 * wp_strict_ok as f64 / total_graphs as f64,
        100.0 * wp_bounded_ok as f64 / total_graphs as f64,
        100.0 * spf_dag_ok as f64 / total_graphs as f64,
        100.0 * slack1_ok as f64 / total_graphs as f64,
        100.0 * slack1_nd4_ok as f64 / total_graphs as f64,
    );
    Ok(())
}

trait CeilDeg {
    fn mul_ceil_or_min(self, n: usize) -> usize;
}
impl CeilDeg for usize {
    fn mul_ceil_or_min(self, n: usize) -> usize {
        ((2 * self) / n.max(1)).max(1)
    }
}

fn run_damaged_and_structured() -> Result<(), String> {
    println!("## Experiment B: Damaged 128-Router Fabrics + Clos & Fat-Tree Admissibility\n");
    println!("| Fixture Set | Trials | WaypointRings (Strict) | ShortestPathDag | Slack1Dag |");
    println!("| :--- | ---: | ---: | ---: | ---: |");

    // 1. Damaged regular(128, 8) with 2 adjacent links at router 0 failed (Part 2 failure mode).
    for (label, n, d, p, h) in [
        (
            "regular(128, 8), 2 adj. links down",
            128u32,
            8u32,
            4usize,
            2usize,
        ),
        (
            "regular(128, 6), 2 adj. links down",
            128u32,
            6u32,
            2usize,
            2usize,
        ),
    ] {
        let mut wp_ok = 0usize;
        let mut spf_ok = 0usize;
        let mut sl_ok = 0usize;
        let trials = 20usize;
        for seed in 1..=(trials as u64) {
            let (mut topo, hosts) = sim::regular_graph(n, d, seed)?;
            let mut down = 0usize;
            for link in &mut topo.links {
                let ra = topo
                    .interfaces
                    .iter()
                    .find(|i| i.id == link.a)
                    .unwrap()
                    .router;
                let rb = topo
                    .interfaces
                    .iter()
                    .find(|i| i.id == link.b)
                    .unwrap()
                    .router;
                if ra == 0 || rb == 0 {
                    link.up = false;
                    down += 1;
                    if down == 2 {
                        break;
                    }
                }
            }
            let params = Params {
                p,
                h,
                levels: Some(1),
                design_degree: d as usize,
            };
            if calculate(&topo, &hosts, seed, &Strategy::Spraypoint { params }).is_ok() {
                wp_ok += 1;
            }
            if calculate(
                &topo,
                &hosts,
                seed,
                &Strategy::SprayDag {
                    dag: PointingDag::ShortestPathDag { max_fanout: None },
                    weights: SprayWeights::Uniform,
                },
            )
            .is_ok()
            {
                spf_ok += 1;
            }
            if calculate(
                &topo,
                &hosts,
                seed,
                &Strategy::SprayDag {
                    dag: PointingDag::Slack1Dag { max_fanout: None },
                    weights: SprayWeights::Uniform,
                },
            )
            .is_ok()
            {
                sl_ok += 1;
            }
        }
        println!(
            "| {label} | {trials} | {wp_ok}/{trials} | {spf_ok}/{trials} | {sl_ok}/{trials} |"
        );
    }

    // 2. Structured Clos & Fat-Tree topologies.
    let structured: Vec<(&str, sim::Scenario, Params)> = vec![
        (
            "clos(16, 4)",
            sim::clos_scenario(16, 4, 1, 1)?,
            Params {
                p: 2,
                h: 2,
                levels: Some(1),
                design_degree: 4,
            },
        ),
        (
            "clos(32, 6)",
            sim::clos_scenario(32, 6, 1, 1)?,
            Params {
                p: 2,
                h: 2,
                levels: Some(1),
                design_degree: 6,
            },
        ),
        (
            "fat-tree k=4",
            sim::fat_tree_scenario(4, 1, 1)?,
            Params {
                p: 2,
                h: 2,
                levels: Some(1),
                design_degree: 4,
            },
        ),
        (
            "fat-tree k=6",
            sim::fat_tree_scenario(6, 1, 1)?,
            Params {
                p: 2,
                h: 2,
                levels: Some(1),
                design_degree: 6,
            },
        ),
    ];
    for (label, sc, params) in structured {
        let wp_ok = usize::from(
            calculate(&sc.topology, &sc.hosts, 1, &Strategy::Spraypoint { params }).is_ok(),
        );
        let spf_ok = usize::from(
            calculate(
                &sc.topology,
                &sc.hosts,
                1,
                &Strategy::SprayDag {
                    dag: PointingDag::ShortestPathDag { max_fanout: None },
                    weights: SprayWeights::Uniform,
                },
            )
            .is_ok(),
        );
        let sl_ok = usize::from(
            calculate(
                &sc.topology,
                &sc.hosts,
                1,
                &Strategy::SprayDag {
                    dag: PointingDag::Slack1Dag { max_fanout: None },
                    weights: SprayWeights::Uniform,
                },
            )
            .is_ok(),
        );
        println!("| {label} | 1 | {wp_ok}/1 | {spf_ok}/1 | {sl_ok}/1 |");
    }
    println!();
    Ok(())
}

struct ScaleCase {
    label: &'static str,
    n: u32,
    d: u32,
    p: usize,
    h: usize,
    levels: Option<usize>,
    pattern: &'static str,
    flows_per_pair: u32,
    seeds: &'static [u64],
}

fn eval_one(base: &sim::Scenario, strategy: Strategy) -> Result<(f64, f64, f64), String> {
    let calc =
        calculate(&base.topology, &base.hosts, base.seed, &strategy).map_err(|e| format!("{e}"))?;
    let fanout = mean_pointing_fanout(&calc.forwarding);
    let g = base.topology.graph();
    let host_map: std::collections::BTreeMap<Id, Host> =
        base.hosts.iter().map(|h| (h.id, h.clone())).collect();
    let mut tracer = sim::FlowTracer::new(&g, &host_map, &calc.forwarding);
    let mut link_loads: std::collections::BTreeMap<(Id, Id), (u64, u64)> =
        std::collections::BTreeMap::new();
    let mut cap_by_link: std::collections::BTreeMap<Id, u64> = std::collections::BTreeMap::new();
    for l in &base.topology.links {
        cap_by_link.insert(l.id, l.capacity);
    }
    let mut hops_sum = 0usize;
    let mut delivered = 0usize;
    for flow in &base.flows {
        let res = tracer.trace(base.seed, flow, true);
        if res.outcome != sim::Outcome::Delivered {
            return Err(format!("unexpected flow outcome: {:?}", res.outcome));
        }
        hops_sum += res.hop_count;
        delivered += 1;
        for hop in &res.path {
            let cap = cap_by_link[&hop.link];
            let entry = link_loads.entry((hop.link, hop.router)).or_insert((0, cap));
            entry.0 += flow.demand;
        }
    }
    let mut max_util = 0.0f64;
    for &(load, cap) in link_loads.values() {
        let u = load as f64 / cap.max(1) as f64;
        if u > max_util {
            max_util = u;
        }
    }
    let mean_hops = hops_sum as f64 / delivered.max(1) as f64;
    Ok((max_util, mean_hops, fanout))
}

fn run_scale_ablation() -> Result<(), String> {
    println!("## Experiment C: Multi-Scale Expander Ablation (n = 16 -> 32 -> 128 -> 1,000)\n");
    let cases = [
        ScaleCase {
            label: "regular(16,6) perm-16",
            n: 16,
            d: 6,
            p: 2,
            h: 2,
            levels: Some(1),
            pattern: "permutation",
            flows_per_pair: 16,
            seeds: &[1, 2, 3, 4, 5],
        },
        ScaleCase {
            label: "regular(16,6) all-pairs-4",
            n: 16,
            d: 6,
            p: 2,
            h: 2,
            levels: Some(1),
            pattern: "all-pairs",
            flows_per_pair: 4,
            seeds: &[1, 2, 3, 4, 5],
        },
        ScaleCase {
            label: "regular(32,6) perm-16",
            n: 32,
            d: 6,
            p: 2,
            h: 2,
            levels: Some(1),
            pattern: "permutation",
            flows_per_pair: 16,
            seeds: &[1, 2, 3, 4, 5],
        },
        ScaleCase {
            label: "regular(32,6) all-pairs-4",
            n: 32,
            d: 6,
            p: 2,
            h: 2,
            levels: Some(1),
            pattern: "all-pairs",
            flows_per_pair: 4,
            seeds: &[1, 2, 3, 4, 5],
        },
        ScaleCase {
            label: "regular(32,8) perm-16",
            n: 32,
            d: 8,
            p: 2,
            h: 2,
            levels: Some(1),
            pattern: "permutation",
            flows_per_pair: 16,
            seeds: &[1, 2, 3, 4, 5],
        },
        ScaleCase {
            label: "regular(128,8) perm-16",
            n: 128,
            d: 8,
            p: 4,
            h: 2,
            levels: Some(1),
            pattern: "permutation",
            flows_per_pair: 16,
            seeds: &[1, 2, 3, 4, 5],
        },
        ScaleCase {
            label: "regular(128,8) hub-16",
            n: 128,
            d: 8,
            p: 4,
            h: 2,
            levels: Some(1),
            pattern: "hub",
            flows_per_pair: 16,
            seeds: &[1, 2, 3, 4, 5],
        },
        ScaleCase {
            label: "regular(128,16) perm-16",
            n: 128,
            d: 16,
            p: 4,
            h: 4,
            levels: Some(1),
            pattern: "permutation",
            flows_per_pair: 16,
            seeds: &[1, 2, 3, 4, 5],
        },
        ScaleCase {
            label: "regular(128,16) hub-16",
            n: 128,
            d: 16,
            p: 4,
            h: 4,
            levels: Some(1),
            pattern: "hub",
            flows_per_pair: 16,
            seeds: &[1, 2, 3, 4, 5],
        },
        ScaleCase {
            label: "regular(1000,64) perm-16",
            n: 1000,
            d: 64,
            p: 4,
            h: 2,
            levels: None,
            pattern: "permutation",
            flows_per_pair: 16,
            seeds: &[42],
        },
        ScaleCase {
            label: "regular(1000,64) hub-16",
            n: 1000,
            d: 64,
            p: 4,
            h: 2,
            levels: None,
            pattern: "hub",
            flows_per_pair: 16,
            seeds: &[42],
        },
    ];

    let nd4 = SprayWeights::NormalizedHopDecay {
        max_weight: 252,
        decay: 4,
        prune_subquantum: true,
    };

    println!("| Case (mean over seeds) | `spf_ecmp` peak (hops) | `wp_uni` rel (hops, fan) | `spf_dag_uni` rel (hops, fan) | `slack1_uni` rel (hops, fan) | `wp_nd4` rel (hops) | `spf_dag_nd4` rel (hops) | `slack1_nd4` rel (hops) |");
    println!("| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |");

    for case in &cases {
        let params = Params {
            p: case.p,
            h: case.h,
            levels: case.levels,
            design_degree: case.d as usize,
        };
        let strats = [
            Strategy::SpfEcmp,
            Strategy::Spraypoint { params },
            Strategy::SprayDag {
                dag: PointingDag::ShortestPathDag { max_fanout: None },
                weights: SprayWeights::Uniform,
            },
            Strategy::SprayDag {
                dag: PointingDag::Slack1Dag { max_fanout: None },
                weights: SprayWeights::Uniform,
            },
            Strategy::SpraypointWeighted {
                params,
                weights: nd4,
            },
            Strategy::SprayDag {
                dag: PointingDag::ShortestPathDag { max_fanout: None },
                weights: nd4,
            },
            Strategy::SprayDag {
                dag: PointingDag::Slack1Dag { max_fanout: None },
                weights: nd4,
            },
        ];
        let mut sums = [(0.0f64, 0.0f64, 0.0f64); 7];
        let mut rel_sums = [0.0f64; 7];
        let mut valid_seeds = 0usize;
        for &seed in case.seeds {
            let base = sim::generated_with_traffic(
                case.n,
                case.d,
                seed,
                case.flows_per_pair,
                case.pattern,
            )?;
            let mut row = [(0.0, 0.0, 0.0); 7];
            let mut ok = true;
            for (idx, strat) in strats.iter().enumerate() {
                match eval_one(&base, strat.clone()) {
                    Ok(v) => row[idx] = v,
                    Err(e) => {
                        eprintln!("WARN {} seed={} strat={}: {}", case.label, seed, idx, e);
                        ok = false;
                        break;
                    }
                }
            }
            if !ok {
                continue;
            }
            valid_seeds += 1;
            let spf_peak = row[0].0.max(1e-12);
            for idx in 0..7 {
                sums[idx].0 += row[idx].0;
                sums[idx].1 += row[idx].1;
                sums[idx].2 += row[idx].2;
                rel_sums[idx] += row[idx].0 / spf_peak;
            }
        }
        let k = valid_seeds.max(1) as f64;
        println!(
            "| {} ({}/{}) | {:.4} ({:.2}h) | {:.3}x ({:.2}h, {:.2}) | {:.3}x ({:.2}h, {:.2}) | {:.3}x ({:.2}h, {:.2}) | {:.3}x ({:.2}h) | {:.3}x ({:.2}h) | {:.3}x ({:.2}h) |",
            case.label,
            valid_seeds,
            case.seeds.len(),
            sums[0].0 / k, sums[0].1 / k,
            rel_sums[1] / k, sums[1].1 / k, sums[1].2 / k,
            rel_sums[2] / k, sums[2].1 / k, sums[2].2 / k,
            rel_sums[3] / k, sums[3].1 / k, sums[3].2 / k,
            rel_sums[4] / k, sums[4].1 / k,
            rel_sums[5] / k, sums[5].1 / k,
            rel_sums[6] / k, sums[6].1 / k,
        );
    }
    Ok(())
}

fn run_matched_fanout_ablation() -> Result<(), String> {
    println!("## Experiment D: Matched ASIC ECMP Fan-Out (max_fanout = h) Ablation\n");
    let cases = [
        ScaleCase {
            label: "regular(128,8) h=2 perm-16",
            n: 128,
            d: 8,
            p: 4,
            h: 2,
            levels: Some(1),
            pattern: "permutation",
            flows_per_pair: 16,
            seeds: &[1, 2, 3, 4, 5],
        },
        ScaleCase {
            label: "regular(128,8) h=2 hub-16",
            n: 128,
            d: 8,
            p: 4,
            h: 2,
            levels: Some(1),
            pattern: "hub",
            flows_per_pair: 16,
            seeds: &[1, 2, 3, 4, 5],
        },
        ScaleCase {
            label: "regular(128,16) h=4 perm-16",
            n: 128,
            d: 16,
            p: 4,
            h: 4,
            levels: Some(1),
            pattern: "permutation",
            flows_per_pair: 16,
            seeds: &[1, 2, 3, 4, 5],
        },
        ScaleCase {
            label: "regular(128,16) h=4 hub-16",
            n: 128,
            d: 16,
            p: 4,
            h: 4,
            levels: Some(1),
            pattern: "hub",
            flows_per_pair: 16,
            seeds: &[1, 2, 3, 4, 5],
        },
        ScaleCase {
            label: "regular(1000,64) h=2 perm-16",
            n: 1000,
            d: 64,
            p: 4,
            h: 2,
            levels: None,
            pattern: "permutation",
            flows_per_pair: 16,
            seeds: &[42, 43, 44],
        },
        ScaleCase {
            label: "regular(1000,64) h=2 hub-16",
            n: 1000,
            d: 64,
            p: 4,
            h: 2,
            levels: None,
            pattern: "hub",
            flows_per_pair: 16,
            seeds: &[42, 43, 44],
        },
    ];
    let nd4 = SprayWeights::NormalizedHopDecay {
        max_weight: 252,
        decay: 4,
        prune_subquantum: true,
    };

    println!("| Case (mean over seeds) | `spf_ecmp` peak (hops) | `wp_uni` rel (hops, fan) | `spf_dag(h)` rel (hops, fan) | `slack1(h)` rel (hops, fan) | `wp_nd4` rel (hops) | `spf_dag(h)_nd4` rel (hops) | `slack1(h)_nd4` rel (hops) |");
    println!("| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |");

    for case in &cases {
        let params = Params {
            p: case.p,
            h: case.h,
            levels: case.levels,
            design_degree: case.d as usize,
        };
        let strats = [
            Strategy::SpfEcmp,
            Strategy::Spraypoint { params },
            Strategy::SprayDag {
                dag: PointingDag::ShortestPathDag {
                    max_fanout: Some(case.h),
                },
                weights: SprayWeights::Uniform,
            },
            Strategy::SprayDag {
                dag: PointingDag::Slack1Dag {
                    max_fanout: Some(case.h),
                },
                weights: SprayWeights::Uniform,
            },
            Strategy::SpraypointWeighted {
                params,
                weights: nd4,
            },
            Strategy::SprayDag {
                dag: PointingDag::ShortestPathDag {
                    max_fanout: Some(case.h),
                },
                weights: nd4,
            },
            Strategy::SprayDag {
                dag: PointingDag::Slack1Dag {
                    max_fanout: Some(case.h),
                },
                weights: nd4,
            },
        ];
        let mut sums = [(0.0f64, 0.0f64, 0.0f64); 7];
        let mut rel_sums = [0.0f64; 7];
        let mut valid_seeds = 0usize;
        for &seed in case.seeds {
            let base = sim::generated_with_traffic(
                case.n,
                case.d,
                seed,
                case.flows_per_pair,
                case.pattern,
            )?;
            let mut row = [(0.0, 0.0, 0.0); 7];
            let mut ok = true;
            for (idx, strat) in strats.iter().enumerate() {
                match eval_one(&base, strat.clone()) {
                    Ok(v) => row[idx] = v,
                    Err(e) => {
                        eprintln!("WARN {} seed={} strat={}: {}", case.label, seed, idx, e);
                        ok = false;
                        break;
                    }
                }
            }
            if !ok {
                continue;
            }
            valid_seeds += 1;
            let spf_peak = row[0].0.max(1e-12);
            for idx in 0..7 {
                sums[idx].0 += row[idx].0;
                sums[idx].1 += row[idx].1;
                sums[idx].2 += row[idx].2;
                rel_sums[idx] += row[idx].0 / spf_peak;
            }
        }
        let k = valid_seeds.max(1) as f64;
        println!(
            "| {} ({}/{}) | {:.4} ({:.2}h) | {:.3}x ({:.2}h, {:.2}) | {:.3}x ({:.2}h, {:.2}) | {:.3}x ({:.2}h, {:.2}) | {:.3}x ({:.2}h) | {:.3}x ({:.2}h) | {:.3}x ({:.2}h) |",
            case.label,
            valid_seeds,
            case.seeds.len(),
            sums[0].0 / k, sums[0].1 / k,
            rel_sums[1] / k, sums[1].1 / k, sums[1].2 / k,
            rel_sums[2] / k, sums[2].1 / k, sums[2].2 / k,
            rel_sums[3] / k, sums[3].1 / k, sums[3].2 / k,
            rel_sums[4] / k, sums[4].1 / k,
            rel_sums[5] / k, sums[5].1 / k,
            rel_sums[6] / k, sums[6].1 / k,
        );
    }
    Ok(())
}

fn main() -> Result<(), String> {
    let only_matched = std::env::args().any(|a| a == "--only-matched-h");
    if !only_matched {
        run_census()?;
        run_damaged_and_structured()?;
        run_scale_ablation()?;
    }
    run_matched_fanout_ablation()?;
    Ok(())
}
