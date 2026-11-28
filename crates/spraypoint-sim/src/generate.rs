use crate::*;
use spraypoint_core::*;
use std::collections::BTreeSet;

pub fn topology_from_edges(n: Id, edges: &[(Id, Id)]) -> (Topology, Vec<Host>) {
    let all_hosts: Vec<Id> = (0..n).collect();
    topology_from_edges_with_hosts(n, &all_hosts, edges)
}

pub fn topology_from_edges_with_hosts(
    n: Id,
    host_routers: &[Id],
    edges: &[(Id, Id)],
) -> (Topology, Vec<Host>) {
    let routers = (0..n).map(|id| Router { id, up: true }).collect();
    let mut interfaces: Vec<_> = host_routers
        .iter()
        .enumerate()
        .map(|(idx, &router)| Interface {
            id: idx as Id,
            router,
            context: Context::Spray,
            up: true,
        })
        .collect();
    let hosts = host_routers
        .iter()
        .enumerate()
        .map(|(idx, &router)| {
            let id = idx as Id;
            Host {
                id,
                router,
                interface: id,
                prefix: Prefix {
                    network: 0x0a000000 + id * 256,
                    length: 24,
                },
                address: 0x0a000001 + id * 256,
            }
        })
        .collect();
    let base_if = host_routers.len() as Id;
    let mut sorted = edges.to_vec();
    for (a, b) in &mut sorted {
        if *a > *b {
            std::mem::swap(a, b)
        }
    }
    sorted.sort();
    let links = sorted
        .iter()
        .enumerate()
        .map(|(idx, &(a, b))| {
            let id = idx as Id;
            let ia = base_if + id * 2;
            let ib = ia + 1;
            interfaces.push(Interface {
                id: ia,
                router: a,
                context: Context::Pointing,
                up: true,
            });
            interfaces.push(Interface {
                id: ib,
                router: b,
                context: Context::Pointing,
                up: true,
            });
            Link {
                id,
                a: ia,
                b: ib,
                capacity: 1000,
                latency: 1,
                up: true,
            }
        })
        .collect();
    (
        Topology {
            routers,
            interfaces,
            links,
        },
        hosts,
    )
}

/// 2-tier Leaf-Spine (Clos) fabric: `leaves` host-bearing ToR switches connected
/// to `spines` transit-only spine switches.
pub fn clos_scenario(leaves: Id, spines: Id, seed: u64, ids: u32) -> Result<Scenario, String> {
    if leaves < 2 || spines == 0 {
        return Err("clos requires leaves >= 2 and spines >= 1".into());
    }
    let n = leaves
        .checked_add(spines)
        .ok_or("clos router count overflow")?;
    let host_routers: Vec<Id> = (0..leaves).collect();
    let mut edges = Vec::with_capacity((leaves * spines) as usize);
    for a in 0..leaves {
        for b in leaves..n {
            edges.push((a, b));
        }
    }
    let (topology, hosts) = topology_from_edges_with_hosts(n, &host_routers, &edges);
    let flows = traffic_matrix(&hosts, ids, seed, "all-pairs")?;
    Ok(Scenario {
        version: 1,
        seed,
        topology,
        hosts,
        flows,
        strategy: Strategy::SpfEcmp,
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
    })
}

/// 3-tier k-ary Fat-Tree fabric: hosts attach to the `k*k/2` edge (ToR) switches,
/// while aggregation and core switches are transit-only.
pub fn fat_tree_scenario(k: Id, seed: u64, ids: u32) -> Result<Scenario, String> {
    if k < 2 || !k.is_multiple_of(2) {
        return Err("fat-tree requires even k >= 2".into());
    }
    let half = k / 2;
    let core = half * half;
    let n = k
        .checked_mul(k)
        .and_then(|v| v.checked_mul(5))
        .map(|v| v / 4)
        .ok_or("fat-tree router count overflow")?;
    let mut host_routers = Vec::with_capacity((k * half) as usize);
    let mut edges = Vec::new();
    for pod in 0..k {
        for a in 0..half {
            host_routers.push(core + pod * k + a);
            for b in 0..half {
                edges.push((core + pod * k + a, core + pod * k + half + b));
                edges.push((core + pod * k + half + a, a * half + b));
            }
        }
    }
    let (topology, hosts) = topology_from_edges_with_hosts(n, &host_routers, &edges);
    let flows = traffic_matrix(&hosts, ids, seed, "all-pairs")?;
    Ok(Scenario {
        version: 1,
        seed,
        topology,
        hosts,
        flows,
        strategy: Strategy::SpfEcmp,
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
    })
}

/// Connected regular fixtures produced by seeded degree-preserving edge swaps.
/// This generator does not claim a uniform distribution over regular graphs.
pub fn regular_graph(n: Id, d: Id, seed: u64) -> Result<(Topology, Vec<Host>), String> {
    if !(2..=10000).contains(&n) || d < 2 || d >= n || !(n as u64 * d as u64).is_multiple_of(2) {
        return Err("require 2<=routers<=10000, 2<=degree<routers, and even routers*degree".into());
    }
    let edge = |a: Id, b: Id| (a.min(b), a.max(b));
    let mut base = BTreeSet::new();
    for a in 0..n {
        for k in 1..=d / 2 {
            base.insert(edge(a, (a + k) % n));
        }
        if d % 2 == 1 {
            base.insert(edge(a, (a + n / 2) % n));
        }
    }
    for attempt in 0..16 {
        let mut edges: Vec<_> = base.iter().copied().collect();
        let mut set = base.clone();
        let mut rng = hash(seed, &[0x47454e, attempt]);
        for _ in 0..edges.len() * 8 {
            rng = mix(rng);
            let i = (rng % edges.len() as u64) as usize;
            rng = mix(rng);
            let j = (rng % edges.len() as u64) as usize;
            if i == j {
                continue;
            }
            let (a, b) = edges[i];
            let (mut c, mut e) = edges[j];
            rng = mix(rng);
            if rng & 1 == 1 {
                std::mem::swap(&mut c, &mut e)
            }
            let x = edge(a, c);
            let y = edge(b, e);
            if a == c || b == e || x == y || set.contains(&x) || set.contains(&y) {
                continue;
            }
            set.remove(&edges[i]);
            set.remove(&edges[j]);
            set.insert(x);
            set.insert(y);
            edges[i] = x;
            edges[j] = y;
        }
        let pair = topology_from_edges(n, &set.into_iter().collect::<Vec<_>>());
        if pair.0.graph().distances([0]).len() == n as usize {
            return Ok(pair);
        }
    }
    Err("connected regular graph generation exhausted deterministic attempts".into())
}

pub fn all_pairs(hosts: &[Host], ids_per_pair: u32) -> Vec<Flow> {
    let mut flows = vec![];
    for a in hosts {
        for b in hosts {
            if a.id == b.id {
                continue;
            }
            for _ in 0..ids_per_pair {
                flows.push(Flow {
                    flow_id: flows.len() as u64,
                    src: a.id,
                    dst: b.id,
                    demand: 1,
                });
            }
        }
    }
    flows
}
pub fn generated_scenario(n: Id, d: Id, seed: u64, ids: u32) -> Result<Scenario, String> {
    generated_with_traffic(n, d, seed, ids, "all-pairs")
}

/// Finite explicit traffic matrices; the resulting scenario needs no generator to replay.
pub fn traffic_matrix(
    hosts: &[Host],
    ids: u32,
    seed: u64,
    pattern: &str,
) -> Result<Vec<Flow>, String> {
    if ids == 0 {
        return Err("flows-per-pair must be positive".into());
    }
    let mut ordered: Vec<_> = hosts.iter().map(|h| h.id).collect();
    ordered.sort_by_key(|id| (hash(seed, &[0x54524146464943, *id as u64]), *id));
    let mut pairs = BTreeSet::new();
    match pattern {
        "all-pairs" | "clique" => {
            let chosen = if pattern == "clique" {
                &ordered[..ordered.len().div_ceil(2)]
            } else {
                &ordered[..]
            };
            if (chosen.len() as u64)
                .saturating_mul(chosen.len().saturating_sub(1) as u64)
                .saturating_mul(ids as u64)
                > 1_000_000
            {
                return Err("maximum 1,000,000 generated flows".into());
            }
            for &a in chosen {
                for &b in chosen {
                    if a != b {
                        pairs.insert((a, b));
                    }
                }
            }
        }
        "permutation" => {
            if ordered.len() > 1 {
                for i in 0..ordered.len() {
                    pairs.insert((ordered[i], ordered[(i + 1) % ordered.len()]));
                }
            }
        }
        "hub" => {
            if let Some(&hub) = ordered.first() {
                for &other in &ordered[1..] {
                    pairs.insert((hub, other));
                    pairs.insert((other, hub));
                }
            }
        }
        _ => return Err("traffic must be all-pairs, permutation, hub, or clique".into()),
    }
    if pairs.len() as u64 * ids as u64 > 1_000_000 {
        return Err("maximum 1,000,000 generated flows".into());
    }
    let mut flows = vec![];
    for (src, dst) in pairs {
        for _ in 0..ids {
            flows.push(Flow {
                src,
                dst,
                demand: 1,
                flow_id: flows.len() as u64,
            });
        }
    }
    Ok(flows)
}

pub fn generated_with_traffic(
    n: Id,
    d: Id,
    seed: u64,
    ids: u32,
    pattern: &str,
) -> Result<Scenario, String> {
    let (topology, hosts) = regular_graph(n, d, seed)?;
    let flows = traffic_matrix(&hosts, ids, seed, pattern)?;
    Ok(Scenario {
        version: 1,
        seed,
        topology,
        hosts,
        flows,
        strategy: Strategy::Spraypoint {
            params: Params {
                p: 2,
                h: 2,
                levels: None,
                design_degree: d as usize,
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
    })
}

pub fn cube_scenario(seed: u64, ids: u32) -> Scenario {
    let mut edges = vec![];
    for a in 0..8 {
        for bit in [1, 2, 4] {
            let b = a ^ bit;
            if a < b {
                edges.push((a, b));
            }
        }
    }
    let (topology, hosts) = topology_from_edges(8, &edges);
    let flows = all_pairs(&hosts, ids);
    let actions = vec![
        EventAction::Reconcile { router: None },
        EventAction::TrafficStart { flow_ids: None },
        EventAction::LinkState { link: 0, up: false },
        EventAction::ObserveTopology,
        EventAction::Reconcile { router: None },
        EventAction::LinkState { link: 0, up: true },
        EventAction::ObserveTopology,
        EventAction::Reconcile { router: None },
        EventAction::RouterState {
            router: 0,
            up: false,
        },
        EventAction::ObserveTopology,
        EventAction::Reconcile { router: None },
        EventAction::RouterState {
            router: 0,
            up: true,
        },
        EventAction::ObserveTopology,
        EventAction::Reconcile { router: None },
        EventAction::Reconcile { router: None },
    ];
    Scenario {
        version: 1,
        seed,
        topology,
        hosts,
        flows,
        strategy: Strategy::Spraypoint {
            params: Params {
                p: 1,
                h: 1,
                levels: Some(1),
                design_degree: 3,
            },
        },
        events: actions
            .into_iter()
            .enumerate()
            .map(|(i, action)| Event {
                time: i as u64,
                sequence: 0,
                action,
            })
            .collect(),
    }
}
