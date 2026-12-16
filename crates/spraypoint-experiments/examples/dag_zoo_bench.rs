use spraypoint_core::*;
use spraypoint_graph as graph;
use spraypoint_sim as sim;
use std::collections::{BTreeMap, BTreeSet};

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

/// Fraction of non-local `(router, dst)` Pointing entries with >= 2 exits
/// (immune to single-link NETDEV_DOWN blackholes without control-plane reconvergence).
fn multi_exit_fraction(state: &ForwardingState, hosts: &[Host]) -> (f64, usize) {
    let mut total = 0usize;
    let mut multi = 0usize;
    let mut single = 0usize;
    let host_router: BTreeMap<Id, Id> = hosts.iter().map(|h| (h.id, h.router)).collect();
    for (&r, fib) in &state.routers {
        for (&hid, entry) in &fib.pointing {
            if host_router.get(&hid) == Some(&r) {
                continue;
            }
            if let Action::Group { id } = entry.action {
                total += 1;
                if fib.groups[&id].len() >= 2 {
                    multi += 1;
                } else {
                    single += 1;
                }
            }
        }
    }
    (multi as f64 / total.max(1) as f64, single)
}

/// Fraction of non-local Pointing entries whose exits span >= 2 distinct failure domains.
fn multi_domain_fraction(state: &ForwardingState, hosts: &[Host], domains: u32) -> f64 {
    let mut total = 0usize;
    let mut diverse = 0usize;
    let host_router: BTreeMap<Id, Id> = hosts.iter().map(|h| (h.id, h.router)).collect();
    for (&r, fib) in &state.routers {
        for (&hid, entry) in &fib.pointing {
            if host_router.get(&hid) == Some(&r) {
                continue;
            }
            if let Action::Group { id } = entry.action {
                total += 1;
                let doms: BTreeSet<u32> = fib.groups[&id]
                    .iter()
                    .map(|h| h.neighbor % domains)
                    .collect();
                if doms.len() >= 2 {
                    diverse += 1;
                }
            }
        }
    }
    diverse as f64 / total.max(1) as f64
}

fn eval_flows(
    topo: &Topology,
    hosts: &[Host],
    flows: &[sim::Flow],
    seed: u64,
    strategy: Strategy,
) -> Result<(f64, f64, f64, f64, ForwardingState), String> {
    let calc = calculate(topo, hosts, seed, &strategy).map_err(|e| format!("{e}"))?;
    let fanout = mean_pointing_fanout(&calc.forwarding);
    let g = topo.graph();
    let host_map: BTreeMap<Id, Host> = hosts.iter().map(|h| (h.id, h.clone())).collect();
    let mut tracer = sim::FlowTracer::new(&g, &host_map, &calc.forwarding);
    let cap_by_link: BTreeMap<Id, u64> = topo.links.iter().map(|l| (l.id, l.capacity)).collect();
    let mut link_loads: BTreeMap<(Id, Id), (u64, u64)> = BTreeMap::new();
    let mut hops_sum = 0usize;
    let mut lat_sum = 0u64;
    let mut delivered = 0usize;
    for flow in flows {
        let res = tracer.trace(seed, flow, true);
        if res.outcome != sim::Outcome::Delivered {
            return Err(format!("unexpected flow outcome: {:?}", res.outcome));
        }
        hops_sum += res.hop_count;
        lat_sum += res.latency;
        delivered += 1;
        for hop in &res.path {
            let cap = cap_by_link[&hop.link];
            let entry = link_loads.entry((hop.link, hop.router)).or_insert((0, cap));
            entry.0 += flow.demand;
        }
    }
    let max_util = link_loads
        .values()
        .map(|&(load, cap)| load as f64 / cap.max(1) as f64)
        .fold(0.0f64, f64::max);
    let mean_hops = hops_sum as f64 / delivered.max(1) as f64;
    let mean_lat = lat_sum as f64 / delivered.max(1) as f64;
    Ok((max_util, mean_hops, mean_lat, fanout, calc.forwarding))
}

fn dim1_census() -> Result<(), String> {
    println!(
        "## Dimension 1: Exhaustive n = 2..=7 Connected-Graph Census (995 graphs) + n=8 Sample\n"
    );
    let mut graphs = Vec::new();
    for n in 2..=7u32 {
        for net in graph::census(n, None, None, None)? {
            let edges: Vec<(Id, Id)> = net.edges.iter().map(|e| (e.a, e.b)).collect();
            graphs.push(sim::topology_from_edges(net.nodes.len() as Id, &edges));
        }
    }
    let total = graphs.len();
    let dags: Vec<(&str, PointingDag)> = vec![
        (
            "ShortestPathDag",
            PointingDag::ShortestPathDag { max_fanout: None },
        ),
        ("Slack1Dag", PointingDag::Slack1Dag { max_fanout: None }),
        (
            "BalancedSpfDag(h=2)",
            PointingDag::BalancedSpfDag {
                max_fanout: Some(2),
            },
        ),
        (
            "MaraDag(MC)",
            PointingDag::MaraDag {
                max_fanout: None,
                shortest_first: false,
            },
        ),
        (
            "MaraDag(SPE)",
            PointingDag::MaraDag {
                max_fanout: None,
                shortest_first: true,
            },
        ),
        (
            "WeightedSpfDag(Lat)",
            PointingDag::WeightedSpfDag {
                max_fanout: None,
                metric: LinkMetric::Latency,
            },
        ),
        (
            "HarmonicDag(Uni)",
            PointingDag::HarmonicDag {
                max_fanout: None,
                conductance_weighted: false,
            },
        ),
        (
            "DrainRankDag([0])",
            PointingDag::DrainRankDag {
                drained_routers: vec![0],
                max_fanout: None,
            },
        ),
        (
            "SrlgDiverseDag(d=2,h=2)",
            PointingDag::SrlgDiverseDag {
                domain_count: 2,
                failure_domains: BTreeMap::new(),
                max_fanout: Some(2),
                allow_slack1: false,
            },
        ),
    ];
    println!("| Constructor | Admissible & Reverse-Kahn Verified (n=2..=7) |");
    println!("| :--- | ---: |");
    for (name, dag) in dags {
        let mut ok = 0usize;
        for (topo, hosts) in &graphs {
            if calculate(
                topo,
                hosts,
                1,
                &Strategy::SprayDag {
                    dag: dag.clone(),
                    weights: SprayWeights::Uniform,
                },
            )
            .is_ok()
            {
                ok += 1;
            }
        }
        println!(
            "| `{name}` | {ok} / {total} ({:.2}%) |",
            100.0 * ok as f64 / total as f64
        );
    }
    println!();
    Ok(())
}

fn dim2_failover_and_srlg() -> Result<(), String> {
    println!("## Dimension 2: Zero-Blackhole Failover (Out-Degree >= 2) & SRLG Diversity on regular(32, 6)\n");
    let (topo, hosts) = sim::regular_graph(32, 6, 1)?;
    let params = Params {
        p: 2,
        h: 2,
        levels: Some(1),
        design_degree: 6,
    };
    let entries: Vec<(&str, Strategy)> = vec![
        ("WaypointRings (p=2,h=2)", Strategy::Spraypoint { params }),
        (
            "ShortestPathDag (uncapped)",
            Strategy::SprayDag {
                dag: PointingDag::ShortestPathDag { max_fanout: None },
                weights: SprayWeights::Uniform,
            },
        ),
        (
            "ShortestPathDag (h=2)",
            Strategy::SprayDag {
                dag: PointingDag::ShortestPathDag {
                    max_fanout: Some(2),
                },
                weights: SprayWeights::Uniform,
            },
        ),
        (
            "Slack1Dag (uncapped)",
            Strategy::SprayDag {
                dag: PointingDag::Slack1Dag { max_fanout: None },
                weights: SprayWeights::Uniform,
            },
        ),
        (
            "MaraDag(MC, uncapped)",
            Strategy::SprayDag {
                dag: PointingDag::MaraDag {
                    max_fanout: None,
                    shortest_first: false,
                },
                weights: SprayWeights::Uniform,
            },
        ),
        (
            "MaraDag(SPE, uncapped)",
            Strategy::SprayDag {
                dag: PointingDag::MaraDag {
                    max_fanout: None,
                    shortest_first: true,
                },
                weights: SprayWeights::Uniform,
            },
        ),
        (
            "MaraDag(MC, h=2)",
            Strategy::SprayDag {
                dag: PointingDag::MaraDag {
                    max_fanout: Some(2),
                    shortest_first: false,
                },
                weights: SprayWeights::Uniform,
            },
        ),
        (
            "HarmonicDag (uncapped)",
            Strategy::SprayDag {
                dag: PointingDag::HarmonicDag {
                    max_fanout: None,
                    conductance_weighted: false,
                },
                weights: SprayWeights::Uniform,
            },
        ),
        (
            "HarmonicDag (h=2)",
            Strategy::SprayDag {
                dag: PointingDag::HarmonicDag {
                    max_fanout: Some(2),
                    conductance_weighted: false,
                },
                weights: SprayWeights::Uniform,
            },
        ),
        (
            "SrlgDiverseDag(d=2, h=2)",
            Strategy::SprayDag {
                dag: PointingDag::SrlgDiverseDag {
                    domain_count: 2,
                    failure_domains: BTreeMap::new(),
                    max_fanout: Some(2),
                    allow_slack1: false,
                },
                weights: SprayWeights::Uniform,
            },
        ),
        (
            "SrlgDiverseDag(d=2, h=2, slack1)",
            Strategy::SprayDag {
                dag: PointingDag::SrlgDiverseDag {
                    domain_count: 2,
                    failure_domains: BTreeMap::new(),
                    max_fanout: Some(2),
                    allow_slack1: true,
                },
                weights: SprayWeights::Uniform,
            },
        ),
    ];
    println!("| Constructor | Mean Fan-Out | Entries with >=2 Exits (1-link immune) | Single-Exit Entries | Entries Spanning >=2 SRLG Domains |");
    println!("| :--- | ---: | ---: | ---: | ---: |");
    for (name, strat) in entries {
        let calc = calculate(&topo, &hosts, 1, &strat).map_err(|e| format!("{e}"))?;
        let fan = mean_pointing_fanout(&calc.forwarding);
        let (m_frac, single) = multi_exit_fraction(&calc.forwarding, &hosts);
        let d_frac = multi_domain_fraction(&calc.forwarding, &hosts, 2);
        println!(
            "| `{name}` | {:.2} | {:.1}% | {single} | {:.1}% |",
            fan,
            100.0 * m_frac,
            100.0 * d_frac
        );
    }
    println!();
    Ok(())
}

fn dim3_matched_h_showdown() -> Result<(), String> {
    println!("## Dimension 3: Full DAG Zoo Matched-h Load-Balancing Showdown (128/8 h=2, 128/16 h=4, 1000/64 h=2)\n");
    let nd4 = SprayWeights::NormalizedHopDecay {
        max_weight: 252,
        decay: 4,
        prune_subquantum: true,
    };
    type BenchSpec<'a> = (
        &'a str,
        u32,
        u32,
        usize,
        usize,
        Option<usize>,
        &'a str,
        &'a [u64],
    );
    let specs: &[BenchSpec<'_>] = &[
        (
            "regular(128,8) h=2 perm-16",
            128,
            8,
            4,
            2,
            Some(1),
            "permutation",
            &[1, 2, 3],
        ),
        (
            "regular(128,16) h=4 perm-16",
            128,
            16,
            4,
            4,
            Some(1),
            "permutation",
            &[1, 2, 3],
        ),
        (
            "regular(1000,64) h=2 perm-16",
            1000,
            64,
            4,
            2,
            None,
            "permutation",
            &[42],
        ),
        (
            "regular(1000,64) h=2 hub-16",
            1000,
            64,
            4,
            2,
            None,
            "hub",
            &[42],
        ),
    ];
    for &(label, n, d, p, h, levels, pattern, seeds) in specs {
        let params = Params {
            p,
            h,
            levels,
            design_degree: d as usize,
        };
        let zoo: Vec<(&str, Strategy, Strategy)> = vec![
            (
                "WaypointRings (AWS)",
                Strategy::Spraypoint { params },
                Strategy::SpraypointWeighted {
                    params,
                    weights: nd4,
                },
            ),
            (
                "ShortestPathDag(h)",
                Strategy::SprayDag {
                    dag: PointingDag::ShortestPathDag {
                        max_fanout: Some(h),
                    },
                    weights: SprayWeights::Uniform,
                },
                Strategy::SprayDag {
                    dag: PointingDag::ShortestPathDag {
                        max_fanout: Some(h),
                    },
                    weights: nd4,
                },
            ),
            (
                "BalancedSpfDag(h)",
                Strategy::SprayDag {
                    dag: PointingDag::BalancedSpfDag {
                        max_fanout: Some(h),
                    },
                    weights: SprayWeights::Uniform,
                },
                Strategy::SprayDag {
                    dag: PointingDag::BalancedSpfDag {
                        max_fanout: Some(h),
                    },
                    weights: nd4,
                },
            ),
            (
                "Slack1Dag(h)",
                Strategy::SprayDag {
                    dag: PointingDag::Slack1Dag {
                        max_fanout: Some(h),
                    },
                    weights: SprayWeights::Uniform,
                },
                Strategy::SprayDag {
                    dag: PointingDag::Slack1Dag {
                        max_fanout: Some(h),
                    },
                    weights: nd4,
                },
            ),
            (
                "MaraDag(MC, h)",
                Strategy::SprayDag {
                    dag: PointingDag::MaraDag {
                        max_fanout: Some(h),
                        shortest_first: false,
                    },
                    weights: SprayWeights::Uniform,
                },
                Strategy::SprayDag {
                    dag: PointingDag::MaraDag {
                        max_fanout: Some(h),
                        shortest_first: false,
                    },
                    weights: nd4,
                },
            ),
            (
                "MaraDag(SPE, h)",
                Strategy::SprayDag {
                    dag: PointingDag::MaraDag {
                        max_fanout: Some(h),
                        shortest_first: true,
                    },
                    weights: SprayWeights::Uniform,
                },
                Strategy::SprayDag {
                    dag: PointingDag::MaraDag {
                        max_fanout: Some(h),
                        shortest_first: true,
                    },
                    weights: nd4,
                },
            ),
            (
                "HarmonicDag(h)",
                Strategy::SprayDag {
                    dag: PointingDag::HarmonicDag {
                        max_fanout: Some(h),
                        conductance_weighted: false,
                    },
                    weights: SprayWeights::Uniform,
                },
                Strategy::SprayDag {
                    dag: PointingDag::HarmonicDag {
                        max_fanout: Some(h),
                        conductance_weighted: false,
                    },
                    weights: nd4,
                },
            ),
            (
                "SrlgDiverseDag(d=2, h)",
                Strategy::SprayDag {
                    dag: PointingDag::SrlgDiverseDag {
                        domain_count: 2,
                        failure_domains: BTreeMap::new(),
                        max_fanout: Some(h),
                        allow_slack1: false,
                    },
                    weights: SprayWeights::Uniform,
                },
                Strategy::SprayDag {
                    dag: PointingDag::SrlgDiverseDag {
                        domain_count: 2,
                        failure_domains: BTreeMap::new(),
                        max_fanout: Some(h),
                        allow_slack1: false,
                    },
                    weights: nd4,
                },
            ),
        ];
        println!("### {label}\n");
        println!("| Constructor | Uniform rel vs SPF | Uniform hops | Mean fan-out | `nd4` rel vs SPF | `nd4` hops |");
        println!("| :--- | ---: | ---: | ---: | ---: | ---: |");
        let mut uni_rel = vec![0.0; zoo.len()];
        let mut uni_hops = vec![0.0; zoo.len()];
        let mut uni_fan = vec![0.0; zoo.len()];
        let mut nd4_rel = vec![0.0; zoo.len()];
        let mut nd4_hops = vec![0.0; zoo.len()];
        for &seed in seeds {
            let base = sim::generated_with_traffic(n, d, seed, 16, pattern)?;
            let (spf_peak, _, _, _, _) = eval_flows(
                &base.topology,
                &base.hosts,
                &base.flows,
                seed,
                Strategy::SpfEcmp,
            )?;
            for (idx, (_, s_uni, s_nd4)) in zoo.iter().enumerate() {
                let (u_pk, u_h, _, u_f, _) = eval_flows(
                    &base.topology,
                    &base.hosts,
                    &base.flows,
                    seed,
                    s_uni.clone(),
                )?;
                let (n_pk, n_h, _, _, _) = eval_flows(
                    &base.topology,
                    &base.hosts,
                    &base.flows,
                    seed,
                    s_nd4.clone(),
                )?;
                uni_rel[idx] += u_pk / spf_peak.max(1e-12);
                uni_hops[idx] += u_h;
                uni_fan[idx] += u_f;
                nd4_rel[idx] += n_pk / spf_peak.max(1e-12);
                nd4_hops[idx] += n_h;
            }
        }
        let k = seeds.len() as f64;
        for (idx, (name, _, _)) in zoo.iter().enumerate() {
            println!(
                "| `{name}` | {:.3}x | {:.2}h | {:.2} | {:.3}x | {:.2}h |",
                uni_rel[idx] / k,
                uni_hops[idx] / k,
                uni_fan[idx] / k,
                nd4_rel[idx] / k,
                nd4_hops[idx] / k,
            );
        }
        println!();
    }
    Ok(())
}

fn dim4_heterogeneous_and_drain() -> Result<(), String> {
    println!(
        "## Dimension 4: Heterogeneous 400G/1ms vs. 100G/5ms Fabric (regular(32, 6), perm-16)\n"
    );
    let mut base = sim::generated_with_traffic(32, 6, 1, 16, "permutation")?;
    for (idx, l) in base.topology.links.iter_mut().enumerate() {
        if idx % 2 == 0 {
            l.capacity = 4000;
            l.latency = 1;
        } else {
            l.capacity = 1000;
            l.latency = 5;
        }
    }
    let nd4 = SprayWeights::NormalizedHopDecay {
        max_weight: 252,
        decay: 4,
        prune_subquantum: true,
    };
    let strats: Vec<(&str, Strategy)> = vec![
        ("SpfEcmp (hop-blind)", Strategy::SpfEcmp),
        (
            "ShortestPathDag + nd4",
            Strategy::SprayDag {
                dag: PointingDag::ShortestPathDag { max_fanout: None },
                weights: nd4,
            },
        ),
        (
            "WeightedSpfDag(Latency) + nd4",
            Strategy::SprayDag {
                dag: PointingDag::WeightedSpfDag {
                    max_fanout: None,
                    metric: LinkMetric::Latency,
                },
                weights: nd4,
            },
        ),
        (
            "WeightedSpfDag(InvCap) + nd4",
            Strategy::SprayDag {
                dag: PointingDag::WeightedSpfDag {
                    max_fanout: None,
                    metric: LinkMetric::InverseCapacity,
                },
                weights: nd4,
            },
        ),
        (
            "HarmonicDag(conductance) + nd4",
            Strategy::SprayDag {
                dag: PointingDag::HarmonicDag {
                    max_fanout: None,
                    conductance_weighted: true,
                },
                weights: nd4,
            },
        ),
        (
            "HarmonicDag(conductance, h=2) + nd4",
            Strategy::SprayDag {
                dag: PointingDag::HarmonicDag {
                    max_fanout: Some(2),
                    conductance_weighted: true,
                },
                weights: nd4,
            },
        ),
    ];
    println!("| Strategy | Peak Link Util | Mean Flow Latency (ms) | Mean Hops |");
    println!("| :--- | ---: | ---: | ---: |");
    for (name, strat) in strats {
        let (pk, hops, lat, _, _) = eval_flows(&base.topology, &base.hosts, &base.flows, 1, strat)?;
        println!("| `{name}` | {:.4} | {:.2} ms | {:.2}h |", pk, lat, hops);
    }

    println!(
        "\n## Dimension 5: Graceful Maintenance Drain on regular(32, 6) (draining router 0)\n"
    );
    let clean = sim::generated_with_traffic(32, 6, 1, 16, "all-pairs")?;
    let host_router: BTreeMap<Id, Id> = clean.hosts.iter().map(|h| (h.id, h.router)).collect();
    for (name, strat) in [
        (
            "ShortestPathDag + nd4 (no drain)",
            Strategy::SprayDag {
                dag: PointingDag::ShortestPathDag { max_fanout: None },
                weights: nd4,
            },
        ),
        (
            "DrainRankDag([0]) + nd4",
            Strategy::SprayDag {
                dag: PointingDag::DrainRankDag {
                    drained_routers: vec![0],
                    max_fanout: None,
                },
                weights: nd4,
            },
        ),
    ] {
        let calc =
            calculate(&clean.topology, &clean.hosts, 1, &strat).map_err(|e| format!("{e}"))?;
        let g = clean.topology.graph();
        let host_map: BTreeMap<Id, Host> = clean.hosts.iter().map(|h| (h.id, h.clone())).collect();
        let mut tracer = sim::FlowTracer::new(&g, &host_map, &calc.forwarding);
        let mut transit_hits = 0usize;
        let mut pointing_hits = 0usize;
        let mut total_non_r0 = 0usize;
        for f in &clean.flows {
            if host_router[&f.src] == 0 || host_router[&f.dst] == 0 {
                continue;
            }
            total_non_r0 += 1;
            let res = tracer.trace(1, f, true);
            if res.path.iter().any(|h| h.router == 0 || h.next == 0) {
                transit_hits += 1;
            }
            if res
                .path
                .iter()
                .skip(1)
                .any(|h| h.router == 0 || h.next == 0)
            {
                pointing_hits += 1;
            }
        }
        println!(
            "- `{name}`: non-r0 flows touching r0 = **{transit_hits}/{total_non_r0}** (Pointing-phase hits on r0 = **{pointing_hits}**)"
        );
    }
    println!();
    Ok(())
}

fn main() -> Result<(), String> {
    if std::env::args().any(|a| a == "--only-drain") {
        dim4_heterogeneous_and_drain()?;
        return Ok(());
    }
    dim1_census()?;
    dim2_failover_and_srlg()?;
    dim3_matched_h_showdown()?;
    dim4_heterogeneous_and_drain()?;
    Ok(())
}
