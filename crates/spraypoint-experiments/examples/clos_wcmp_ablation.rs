use spraypoint_core::*;
use spraypoint_sim as sim;
use std::collections::{BTreeMap, BTreeSet, VecDeque};

/// Build a true Google WCMP (Zhou et al., EuroSys 2014) forwarding state:
/// strictly valley-free up/down paths weighted by downstream up/down path capacity.
fn build_wcmp_updown(
    topo: &Topology,
    hosts: &[Host],
    tiers: &BTreeMap<Id, u8>,
) -> Result<(ForwardingState, usize, usize), String> {
    let mut iface_router: BTreeMap<Id, Id> = BTreeMap::new();
    let mut router_ingress: BTreeMap<Id, BTreeMap<Id, Context>> = BTreeMap::new();
    for r in &topo.routers {
        router_ingress.insert(r.id, BTreeMap::new());
    }
    for iface in &topo.interfaces {
        iface_router.insert(iface.id, iface.router);
        if iface.up {
            router_ingress
                .entry(iface.router)
                .or_default()
                .insert(iface.id, iface.context);
        }
    }
    let mut adj: BTreeMap<Id, Vec<(Id, Nexthop)>> = BTreeMap::new();
    for r in &topo.routers {
        adj.entry(r.id).or_default();
    }
    for link in &topo.links {
        if !link.up {
            continue;
        }
        let ra = iface_router[&link.a];
        let rb = iface_router[&link.b];
        adj.entry(ra).or_default().push((
            rb,
            Nexthop {
                interface: link.a,
                neighbor: rb,
                link: link.id,
                weight: 1,
            },
        ));
        adj.entry(rb).or_default().push((
            ra,
            Nexthop {
                interface: link.b,
                neighbor: ra,
                link: link.id,
                weight: 1,
            },
        ));
    }

    let max_tier = tiers.values().copied().max().unwrap_or(0);
    let mut raw_routers: BTreeMap<Id, RouterFib> = BTreeMap::new();
    let mut next_group: BTreeMap<Id, u64> = BTreeMap::new();
    let mut group_dedup: BTreeMap<(Id, Vec<Nexthop>), u64> = BTreeMap::new();

    for r in &topo.routers {
        raw_routers.insert(
            r.id,
            RouterFib {
                ingress: router_ingress.remove(&r.id).unwrap_or_default(),
                spray: BTreeMap::new(),
                pointing: BTreeMap::new(),
                groups: BTreeMap::new(),
            },
        );
        next_group.insert(r.id, 1);
    }

    let host_routers: BTreeSet<Id> = hosts.iter().map(|h| h.router).collect();
    let mut dropped_pairs = 0usize;
    let mut total_pairs = 0usize;

    for host in hosts {
        let t = host.router;
        // Step 1: Strictly downward effective capacity to `t` (min-cut / bottleneck-aware).
        // Each edge has capacity 1; node's effective downward capacity = min(node_out_cap, sum_child_cap).
        let mut down_cap: BTreeMap<Id, u64> = BTreeMap::new();
        down_cap.insert(t, u64::MAX / 4);
        for tier in 1..=max_tier {
            for r in &topo.routers {
                if tiers[&r.id] != tier {
                    continue;
                }
                let mut cap = 0u64;
                for (nbr, _) in &adj[&r.id] {
                    if tiers[nbr] < tier {
                        let c = *down_cap.get(nbr).unwrap_or(&0);
                        cap = cap.saturating_add(c.min(1));
                    }
                }
                if cap > 0 {
                    down_cap.insert(r.id, cap);
                }
            }
        }

        // Step 2: Up-then-down capacity (top-down from max_tier down to 0).
        let mut updown_cap: BTreeMap<Id, u64> = BTreeMap::new();
        for tier in (0..=max_tier).rev() {
            for r in &topo.routers {
                if tiers[&r.id] != tier {
                    continue;
                }
                if let Some(&dc) = down_cap.get(&r.id) {
                    updown_cap.insert(r.id, dc);
                } else {
                    let mut cap = 0u64;
                    for (nbr, _) in &adj[&r.id] {
                        if tiers[nbr] > tier {
                            let c = *updown_cap.get(nbr).unwrap_or(&0);
                            cap = cap.saturating_add(c.min(1));
                        }
                    }
                    if cap > 0 {
                        updown_cap.insert(r.id, cap);
                    }
                }
            }
        }

        // Wait: for ToR -> Agg on 3-tier Fat-Tree, Agg's capacity to remote pod = number of working Core links!
        // Because `c.min(1)` on Agg->Core already sums 1 per working Core, `updown_cap[agg]` IS the exact
        // count of working Core paths! And on ToR->Agg, ToR weights each Agg by `updown_cap[agg]` (e.g. 2:3:3)!
        for r in &topo.routers {
            let rid = r.id;
            if rid == t {
                let entry = Entry {
                    prefix: host.prefix,
                    action: Action::Deliver {
                        host: host.id,
                        interface: host.interface,
                    },
                };
                let fib = raw_routers.get_mut(&rid).unwrap();
                fib.spray.insert(host.id, entry.clone());
                fib.pointing.insert(host.id, entry);
                continue;
            }
            if host_routers.contains(&rid) {
                total_pairs += 1;
            }
            let r_tier = tiers[&rid];
            let mut raw_hops: Vec<(Nexthop, u64)> = Vec::new();
            if down_cap.contains_key(&rid) {
                for (nbr, hop) in &adj[&rid] {
                    if tiers[nbr] < r_tier {
                        if let Some(&w) = down_cap.get(nbr) {
                            if w > 0 {
                                raw_hops.push((hop.clone(), w.min(252)));
                            }
                        }
                    }
                }
            } else {
                for (nbr, hop) in &adj[&rid] {
                    if tiers[nbr] > r_tier {
                        if let Some(&w) = updown_cap.get(nbr) {
                            if w > 0 {
                                raw_hops.push((hop.clone(), w));
                            }
                        }
                    }
                }
            }
            let fib = raw_routers.get_mut(&rid).unwrap();
            if raw_hops.is_empty() {
                if host_routers.contains(&rid) {
                    dropped_pairs += 1;
                }
                let entry = Entry {
                    prefix: host.prefix,
                    action: Action::Unreachable,
                };
                fib.spray.insert(host.id, entry.clone());
                fib.pointing.insert(host.id, entry);
                continue;
            }
            let max_raw = raw_hops.iter().map(|(_, w)| *w).max().unwrap_or(1).max(1);
            let mut hops: Vec<Nexthop> = raw_hops
                .into_iter()
                .map(|(mut h, w)| {
                    let scaled = ((w as u128 * 252 + (max_raw as u128 / 2)) / max_raw as u128)
                        .clamp(1, 252) as u32;
                    h.weight = scaled;
                    h
                })
                .collect();
            hops.sort();

            let gid = *group_dedup.entry((rid, hops.clone())).or_insert_with(|| {
                let g = *next_group.get(&rid).unwrap();
                next_group.insert(rid, g + 1);
                fib.groups.insert(g, SharedSlice::from(hops.clone()));
                g
            });
            let entry = Entry {
                prefix: host.prefix,
                action: Action::Group { id: gid },
            };
            fib.spray.insert(host.id, entry.clone());
            fib.pointing.insert(host.id, entry);
        }
    }

    let state = ForwardingState {
        routers: raw_routers
            .into_iter()
            .map(|(id, fib)| (id, Shared::from(fib)))
            .collect(),
    };
    Ok((state, dropped_pairs, total_pairs))
}

/// Build `Spray -> ShortestPathDag` with WCMP-generalized **CapacityHopDecay** weights:
///   - In `POINTING_TABLE`: exact BFS `ShortestPathDag`, with downstream capacity-proportional
///     weights (so every router in the pointing DAG weights its parents by their effective
///     downstream pointing capacity, recovering WCMP at every tier!).
///   - In `SPRAY_TABLE`: hop-1 spray over ALL neighbors `v` weighted by
///     `cap_dag(v, t) * decay^(-delta(v, t))` (with optional valley suppression when decay is high).
///
/// Works on EVERY connected graph (Clos, Fat-Tree, expanders) with ZERO tier metadata!
fn build_spray_spf_capacity_decay(
    topo: &Topology,
    hosts: &[Host],
    decay: f64,
) -> Result<ForwardingState, String> {
    let mut iface_router: BTreeMap<Id, Id> = BTreeMap::new();
    let mut router_ingress: BTreeMap<Id, BTreeMap<Id, Context>> = BTreeMap::new();
    for r in &topo.routers {
        router_ingress.insert(r.id, BTreeMap::new());
    }
    for iface in &topo.interfaces {
        iface_router.insert(iface.id, iface.router);
        if iface.up {
            router_ingress
                .entry(iface.router)
                .or_default()
                .insert(iface.id, iface.context);
        }
    }
    let mut adj: BTreeMap<Id, Vec<(Id, Nexthop)>> = BTreeMap::new();
    for r in &topo.routers {
        adj.entry(r.id).or_default();
    }
    for link in &topo.links {
        if !link.up {
            continue;
        }
        let ra = iface_router[&link.a];
        let rb = iface_router[&link.b];
        adj.entry(ra).or_default().push((
            rb,
            Nexthop {
                interface: link.a,
                neighbor: rb,
                link: link.id,
                weight: 1,
            },
        ));
        adj.entry(rb).or_default().push((
            ra,
            Nexthop {
                interface: link.b,
                neighbor: ra,
                link: link.id,
                weight: 1,
            },
        ));
    }

    let mut raw_routers: BTreeMap<Id, RouterFib> = BTreeMap::new();
    let mut next_group: BTreeMap<Id, u64> = BTreeMap::new();
    let mut group_dedup: BTreeMap<(Id, Vec<Nexthop>), u64> = BTreeMap::new();
    for r in &topo.routers {
        raw_routers.insert(
            r.id,
            RouterFib {
                ingress: router_ingress.remove(&r.id).unwrap_or_default(),
                spray: BTreeMap::new(),
                pointing: BTreeMap::new(),
                groups: BTreeMap::new(),
            },
        );
        next_group.insert(r.id, 1);
    }

    for host in hosts {
        let t = host.router;
        // BFS from t
        let mut dist: BTreeMap<Id, usize> = BTreeMap::new();
        let mut q = VecDeque::new();
        dist.insert(t, 0);
        q.push_back(t);
        let mut bfs_order = Vec::new();
        while let Some(u) = q.pop_front() {
            bfs_order.push(u);
            let du = dist[&u];
            for (v, _) in &adj[&u] {
                if !dist.contains_key(v) {
                    dist.insert(*v, du + 1);
                    q.push_back(*v);
                }
            }
        }
        // Bottom-up effective DAG cut/exit capacity along ShortestPathDag (in BFS shell order):
        // cap(t) = inf; for d >= 1, each edge (u -> v) with dist(v) = d-1 contributes min(1.0, cap(v)).
        // So on a 3-tier Fat-Tree, a Core reaching t has cap=1, an Agg with 2 working Cores has cap=2,
        // an Agg with 3 working Cores has cap=3! Zero tier metadata needed!
        let mut dag_cap: BTreeMap<Id, f64> = BTreeMap::new();
        dag_cap.insert(t, 1e9);
        for &u in bfs_order.iter().skip(1) {
            let du = dist[&u];
            let mut cap = 0.0f64;
            for (v, _) in &adj[&u] {
                if dist.get(v).copied() == Some(du - 1) {
                    cap += dag_cap[v].min(1.0);
                }
            }
            dag_cap.insert(u, cap.max(1e-6));
        }

        let mut make_group =
            |rid: Id, fib: &mut RouterFib, raw_hops: Vec<(Nexthop, f64)>| -> Action {
                let max_w = raw_hops
                    .iter()
                    .map(|(_, w)| *w)
                    .fold(0.0f64, f64::max)
                    .max(1e-12);
                let mut hops: Vec<Nexthop> = raw_hops
                    .into_iter()
                    .map(|(mut h, w)| {
                        let scaled = ((w / max_w) * 252.0).round().clamp(1.0, 252.0) as u32;
                        h.weight = scaled;
                        h
                    })
                    .collect();
                hops.sort();
                let gid = *group_dedup.entry((rid, hops.clone())).or_insert_with(|| {
                    let g = *next_group.get(&rid).unwrap();
                    next_group.insert(rid, g + 1);
                    fib.groups.insert(g, SharedSlice::from(hops.clone()));
                    g
                });
                Action::Group { id: gid }
            };

        for r in &topo.routers {
            let rid = r.id;
            let fib = raw_routers.get_mut(&rid).unwrap();
            if rid == t {
                let entry = Entry {
                    prefix: host.prefix,
                    action: Action::Deliver {
                        host: host.id,
                        interface: host.interface,
                    },
                };
                fib.spray.insert(host.id, entry.clone());
                fib.pointing.insert(host.id, entry);
                continue;
            }
            let Some(&du) = dist.get(&rid) else {
                let entry = Entry {
                    prefix: host.prefix,
                    action: Action::Unreachable,
                };
                fib.spray.insert(host.id, entry.clone());
                fib.pointing.insert(host.id, entry);
                continue;
            };
            // POINTING_TABLE: ShortestPathDag parents weighted by dag_cap[v] (WCMP-weighted pointing!)
            let p_hops: Vec<(Nexthop, f64)> = adj[&rid]
                .iter()
                .filter(|(v, _)| dist.get(v).copied() == Some(du - 1))
                .map(|(v, h)| (h.clone(), dag_cap[v].min(252.0)))
                .collect();
            let p_action = make_group(rid, fib, p_hops);
            fib.pointing.insert(
                host.id,
                Entry {
                    prefix: host.prefix,
                    action: p_action,
                },
            );

            // SPRAY_TABLE: Class-normalized Capacity-Hop-Decay:
            //   - Within each delta class, total weight mass is proportional to
            //     `class_size * decay^(-delta)` (matching NormalizedHopDecay's hop-tax control
            //     so high-fanout valley nodes at delta=2 can NEVER swamp delta=0 direct paths),
            //   - Within a delta class, individual neighbors are weighted proportionally to
            //     `dag_cap[v]` (recovering Google WCMP's exact 2:3:3 Agg weights on 3-tier Fat-Trees!).
            let min_d = adj[&rid]
                .iter()
                .filter_map(|(v, _)| dist.get(v).copied())
                .min()
                .unwrap_or(0);
            let mut class_cap_sum: BTreeMap<usize, (f64, usize)> = BTreeMap::new();
            for (v, _) in &adj[&rid] {
                if let Some(&dv) = dist.get(v) {
                    let delta = dv.saturating_sub(min_d);
                    let entry = class_cap_sum.entry(delta).or_insert((0.0, 0));
                    entry.0 += dag_cap[v];
                    entry.1 += 1;
                }
            }
            let s_hops: Vec<(Nexthop, f64)> = adj[&rid]
                .iter()
                .filter_map(|(v, h)| {
                    let dv = *dist.get(v)?;
                    let delta = dv.saturating_sub(min_d);
                    let (cap_sum, _cnt) = class_cap_sum[&delta];
                    let share_in_class = if cap_sum > 0.0 {
                        dag_cap[v] / cap_sum
                    } else {
                        1.0
                    };
                    // Class total weight = decay^(-delta) (exact NormalizedHopDecay across classes,
                    // WCMP-proportional dag_cap within each class!).
                    let w = share_in_class * decay.powi(-(delta as i32));
                    Some((h.clone(), w))
                })
                .collect();
            let s_action = make_group(rid, fib, s_hops);
            fib.spray.insert(
                host.id,
                Entry {
                    prefix: host.prefix,
                    action: s_action,
                },
            );
        }
    }

    let state = ForwardingState {
        routers: raw_routers
            .into_iter()
            .map(|(id, fib)| (id, Shared::from(fib)))
            .collect(),
    };
    validate_forwarding(topo, hosts, &state).map_err(|e| e.to_string())?;
    Ok(state)
}

struct FluidMetrics {
    peak_util: f64,
    mean_hops: f64,
    valley_frac: f64,
    dropped_demand_frac: f64,
}

/// Exact deterministic fluid-flow (expected load) evaluator — ZERO discrete-flow hash noise!
/// Splits flow demand strictly proportionally to group weights across `SPRAY` (hop 1) and `POINTING` (hops 2+).
fn eval_fluid(
    topo: &Topology,
    hosts: &[Host],
    tiers: &BTreeMap<Id, u8>,
    demands: &[(Id, Id, f64)], // (src_host, dst_host, demand)
    state: &ForwardingState,
) -> FluidMetrics {
    let host_router: BTreeMap<Id, Id> = hosts.iter().map(|h| (h.id, h.router)).collect();
    let cap_by_link: BTreeMap<Id, f64> = topo
        .links
        .iter()
        .map(|l| (l.id, l.capacity.max(1) as f64))
        .collect();

    let mut link_load: BTreeMap<(Id, Id), f64> = BTreeMap::new();
    let mut total_demand = 0.0f64;
    let mut delivered_demand = 0.0f64;
    let mut weighted_hops = 0.0f64;
    let mut valley_demand = 0.0f64;

    // Group demands by destination host for fast DAG propagation
    let mut by_dst: BTreeMap<Id, Vec<(Id, f64)>> = BTreeMap::new();
    for &(s, d, dem) in demands {
        total_demand += dem;
        by_dst.entry(d).or_default().push((s, dem));
    }

    for (dst_host, srcs) in by_dst {
        let dst_r = host_router[&dst_host];
        // State of fluid mass at (router, context, seen_down, is_valley)
        // Since POINTING is acyclic and SPRAY only happens on hop 1, a bounded BFS/relaxation converges in <= N steps!
        // Track mass per (router, seen_down, is_valley) in POINTING after hop-1 SPRAY.
        let mut pointing_mass: BTreeMap<(Id, bool, bool), f64> = BTreeMap::new();

        for (src_host, dem) in srcs {
            let src_r = host_router[&src_host];
            if src_r == dst_r {
                delivered_demand += dem;
                continue;
            }
            let fib = &state.routers[&src_r];
            let Some(entry) = fib.spray.get(&dst_host) else {
                continue;
            };
            match &entry.action {
                Action::Deliver { .. } => {
                    delivered_demand += dem;
                }
                Action::Unreachable => {}
                Action::Group { id } => {
                    let group = &fib.groups[id];
                    let wsum: f64 = group.iter().map(|h| h.weight as f64).sum();
                    if wsum <= 0.0 {
                        continue;
                    }
                    let t_cur = tiers[&src_r];
                    for nh in group.iter() {
                        let frac = dem * (nh.weight as f64 / wsum);
                        *link_load.entry((nh.link, src_r)).or_insert(0.0) += frac;
                        weighted_hops += frac;
                        let t_nxt = tiers[&nh.neighbor];
                        let seen_down = t_nxt < t_cur;
                        if nh.neighbor == dst_r {
                            delivered_demand += frac;
                        } else {
                            *pointing_mass
                                .entry((nh.neighbor, seen_down, false))
                                .or_insert(0.0) += frac;
                        }
                    }
                }
            }
        }

        // Propagate mass in POINTING_TABLE (acyclic DAG -> finishes in <= 20 steps)
        for _step in 0..64 {
            if pointing_mass.is_empty() {
                break;
            }
            let mut next_mass: BTreeMap<(Id, bool, bool), f64> = BTreeMap::new();
            for ((u, seen_down, is_valley), mass) in pointing_mass {
                if mass <= 1e-15 {
                    continue;
                }
                if u == dst_r {
                    delivered_demand += mass;
                    if is_valley {
                        valley_demand += mass;
                    }
                    continue;
                }
                let fib = &state.routers[&u];
                let Some(entry) = fib.pointing.get(&dst_host) else {
                    continue;
                };
                match &entry.action {
                    Action::Deliver { .. } => {
                        delivered_demand += mass;
                        if is_valley {
                            valley_demand += mass;
                        }
                    }
                    Action::Unreachable => {}
                    Action::Group { id } => {
                        let group = &fib.groups[id];
                        let wsum: f64 = group.iter().map(|h| h.weight as f64).sum();
                        if wsum <= 0.0 {
                            continue;
                        }
                        let t_cur = tiers[&u];
                        for nh in group.iter() {
                            let frac = mass * (nh.weight as f64 / wsum);
                            *link_load.entry((nh.link, u)).or_insert(0.0) += frac;
                            weighted_hops += frac;
                            let t_nxt = tiers[&nh.neighbor];
                            let sd = seen_down || (t_nxt < t_cur);
                            let iv = is_valley || (seen_down && t_nxt > t_cur);
                            if nh.neighbor == dst_r {
                                delivered_demand += frac;
                                if iv {
                                    valley_demand += frac;
                                }
                            } else {
                                *next_mass.entry((nh.neighbor, sd, iv)).or_insert(0.0) += frac;
                            }
                        }
                    }
                }
            }
            pointing_mass = next_mass;
        }
    }

    let mut peak_util = 0.0f64;
    for (&(lid, _), &load) in &link_load {
        let u = load / cap_by_link[&lid];
        if u > peak_util {
            peak_util = u;
        }
    }
    FluidMetrics {
        peak_util,
        mean_hops: if delivered_demand > 0.0 {
            weighted_hops / delivered_demand
        } else {
            0.0
        },
        valley_frac: if delivered_demand > 0.0 {
            valley_demand / delivered_demand
        } else {
            0.0
        },
        dropped_demand_frac: if total_demand > 0.0 {
            (total_demand - delivered_demand).max(0.0) / total_demand
        } else {
            0.0
        },
    }
}

fn make_demands(hosts: &[Host], pattern: &str) -> Vec<(Id, Id, f64)> {
    let n = hosts.len();
    match pattern {
        "elephant-4" => (0..(n / 2).min(4))
            .map(|i| (hosts[2 * i].id, hosts[2 * i + 1].id, 100.0))
            .collect(),
        "ring" => (0..n)
            .map(|i| (hosts[i].id, hosts[(i + 1) % n].id, 100.0))
            .collect(),
        "skew-perm" => {
            let heavy = [0, n / 4, n / 2, (3 * n) / 4];
            (0..n)
                .map(|i| {
                    let dem = if heavy.contains(&i) { 80.0 } else { 10.0 };
                    (hosts[i].id, hosts[(i + 2) % n].id, dem)
                })
                .collect()
        }
        "all-pairs" => {
            let mut out = Vec::new();
            for a in hosts {
                for b in hosts {
                    if a.id != b.id {
                        out.push((a.id, b.id, 10.0));
                    }
                }
            }
            out
        }
        _ => panic!("unknown pattern"),
    }
}

fn fail_random_links(
    topo: &mut Topology,
    tiers: &BTreeMap<Id, u8>,
    k: usize,
    seed: u64,
    agg_core_only: bool,
) {
    let iface_router: BTreeMap<Id, Id> = topo.interfaces.iter().map(|i| (i.id, i.router)).collect();
    let mut candidates: Vec<(u64, usize)> = topo
        .links
        .iter()
        .enumerate()
        .filter(|(_, lnk)| {
            if !agg_core_only {
                return true;
            }
            let ta = tiers[&iface_router[&lnk.a]];
            let tb = tiers[&iface_router[&lnk.b]];
            ta.min(tb) >= 1
        })
        .map(|(idx, lnk)| (hash(seed, &[0xc105_fa11, lnk.id as u64]), idx))
        .collect();
    candidates.sort();
    for &(_, idx) in candidates.iter().take(k) {
        topo.links[idx].up = false;
    }
}

fn run_canonical_disjoint() -> Result<(), String> {
    println!("## Experiment 1 (Exact Fluid Load): Canonical Disjoint Failure on `clos(16, 4)`");
    println!("Failed links: `(leaf 0, sp 17)` AND `(sp 16, leaf 1)`.\n");
    let sc = sim::clos_scenario(16, 4, 1, 1)?;
    let mut topo = sc.topology;
    let hosts = sc.hosts;
    let tiers: BTreeMap<Id, u8> = (0..20).map(|r| (r, if r < 16 { 0 } else { 1 })).collect();
    let iface_router: BTreeMap<Id, Id> = topo.interfaces.iter().map(|i| (i.id, i.router)).collect();
    for lnk in &mut topo.links {
        let ra = iface_router[&lnk.a];
        let rb = iface_router[&lnk.b];
        if (ra == 0 && rb == 17)
            || (ra == 17 && rb == 0)
            || (ra == 1 && rb == 16)
            || (ra == 16 && rb == 1)
        {
            lnk.up = false;
        }
    }

    let single_pair = vec![(hosts[0].id, hosts[1].id, 100.0)];
    let (wcmp_st, _, _) = build_wcmp_updown(&topo, &hosts, &tiers)?;
    let spf_st = calculate(&topo, &hosts, 1, &Strategy::SpfEcmp)
        .map_err(|e| format!("{e}"))?
        .forwarding;
    let sp_uni = calculate(
        &topo,
        &hosts,
        1,
        &Strategy::SprayDag {
            dag: PointingDag::ShortestPathDag { max_fanout: None },
            weights: SprayWeights::Uniform,
        },
    )
    .map_err(|e| format!("{e}"))?
    .forwarding;
    let sp_nd2 = calculate(
        &topo,
        &hosts,
        1,
        &Strategy::SprayDag {
            dag: PointingDag::ShortestPathDag { max_fanout: None },
            weights: SprayWeights::NormalizedHopDecay {
                max_weight: 252,
                decay: 2,
                prune_subquantum: false,
            },
        },
    )
    .map_err(|e| format!("{e}"))?
    .forwarding;
    let cap_d2 = build_spray_spf_capacity_decay(&topo, &hosts, 2.0)?;
    let cap_d4 = build_spray_spf_capacity_decay(&topo, &hosts, 4.0)?;

    let wcmp_m = eval_fluid(&topo, &hosts, &tiers, &single_pair, &wcmp_st);
    println!("| Strategy | Peak Util | Rel vs WCMP | Max-Flow Gain | Mean Hops | Valley % |");
    println!("| :--- | ---: | ---: | ---: | ---: | ---: |");
    for (name, st) in [
        ("spf_ecmp", &spf_st),
        ("wcmp_updown", &wcmp_st),
        ("spray_spf_uni (hop-only)", &sp_uni),
        ("spray_spf_nd2 (hop-only)", &sp_nd2),
        ("spray_cap_d2 (WCMP+valley)", &cap_d2),
        ("spray_cap_d4 (WCMP+valley)", &cap_d4),
    ] {
        let m = eval_fluid(&topo, &hosts, &tiers, &single_pair, st);
        let rel = m.peak_util / wcmp_m.peak_util;
        println!(
            "| `{name}` | {:.4} | {:.3}x | {:+.1}% | {:.2}h | {:.1}% |",
            m.peak_util,
            rel,
            (1.0 / rel - 1.0) * 100.0,
            m.mean_hops,
            100.0 * m.valley_frac
        );
    }
    println!();
    Ok(())
}

fn run_fluid_sweep(
    title: &str,
    base_topo: &Topology,
    hosts: &[Host],
    tiers: &BTreeMap<Id, u8>,
    k_values: &[usize],
    agg_core_only: bool,
    trials: usize,
) -> Result<(), String> {
    println!("## {title}\n");
    println!(
        "| `k` | Workload | `spf_ecmp` | `wcmp_updown` (unreach%) | `hop_nd2` (val%) | `hop_nd4` (val%) | `cap_d2` (val%) | `cap_d4` (val%) | `cap_d16` (val%) |"
    );
    println!("| ---: | :--- | ---: | :--- | :--- | :--- | :--- | :--- | :--- |");

    for &k in k_values {
        for wl in ["elephant-4", "skew-perm", "ring", "all-pairs"] {
            let demands = make_demands(hosts, wl);
            let mut r_spf = Vec::new();
            let mut r_h2 = Vec::new();
            let mut r_h4 = Vec::new();
            let mut r_c2 = Vec::new();
            let mut r_c4 = Vec::new();
            let mut r_c16 = Vec::new();
            let mut v_h2 = Vec::new();
            let mut v_h4 = Vec::new();
            let mut v_c2 = Vec::new();
            let mut v_c4 = Vec::new();
            let mut v_c16 = Vec::new();
            let mut wcmp_drops = Vec::new();
            let mut wcmp_peaks = Vec::new();

            let n_trials = if k == 0 { 1 } else { trials };
            for seed in 1..=(n_trials as u64) {
                let mut topo = base_topo.clone();
                if k > 0 {
                    fail_random_links(&mut topo, tiers, k, seed, agg_core_only);
                }
                let spf_st = calculate(&topo, hosts, seed, &Strategy::SpfEcmp)
                    .map_err(|e| format!("{e}"))?
                    .forwarding;
                let spf_m = eval_fluid(&topo, hosts, tiers, &demands, &spf_st);
                if spf_m.dropped_demand_frac > 1e-9 {
                    continue;
                }
                let (wcmp_st, _, _) = build_wcmp_updown(&topo, hosts, tiers)?;
                let wcmp_m = eval_fluid(&topo, hosts, tiers, &demands, &wcmp_st);
                wcmp_drops.push(wcmp_m.dropped_demand_frac);
                if wcmp_m.dropped_demand_frac > 1e-9 {
                    continue;
                }
                let h2_st = calculate(
                    &topo,
                    hosts,
                    seed,
                    &Strategy::SprayDag {
                        dag: PointingDag::ShortestPathDag { max_fanout: None },
                        weights: SprayWeights::NormalizedHopDecay {
                            max_weight: 252,
                            decay: 2,
                            prune_subquantum: false,
                        },
                    },
                )
                .map_err(|e| format!("{e}"))?
                .forwarding;
                let h4_st = calculate(
                    &topo,
                    hosts,
                    seed,
                    &Strategy::SprayDag {
                        dag: PointingDag::ShortestPathDag { max_fanout: None },
                        weights: SprayWeights::NormalizedHopDecay {
                            max_weight: 252,
                            decay: 4,
                            prune_subquantum: false,
                        },
                    },
                )
                .map_err(|e| format!("{e}"))?
                .forwarding;
                let c2_st = build_spray_spf_capacity_decay(&topo, hosts, 2.0)?;
                let c4_st = build_spray_spf_capacity_decay(&topo, hosts, 4.0)?;
                let c16_st = build_spray_spf_capacity_decay(&topo, hosts, 16.0)?;

                let h2_m = eval_fluid(&topo, hosts, tiers, &demands, &h2_st);
                let h4_m = eval_fluid(&topo, hosts, tiers, &demands, &h4_st);
                let c2_m = eval_fluid(&topo, hosts, tiers, &demands, &c2_st);
                let c4_m = eval_fluid(&topo, hosts, tiers, &demands, &c4_st);
                let c16_m = eval_fluid(&topo, hosts, tiers, &demands, &c16_st);

                wcmp_peaks.push(wcmp_m.peak_util);
                r_spf.push(spf_m.peak_util / wcmp_m.peak_util);
                r_h2.push(h2_m.peak_util / wcmp_m.peak_util);
                r_h4.push(h4_m.peak_util / wcmp_m.peak_util);
                r_c2.push(c2_m.peak_util / wcmp_m.peak_util);
                r_c4.push(c4_m.peak_util / wcmp_m.peak_util);
                r_c16.push(c16_m.peak_util / wcmp_m.peak_util);
                v_h2.push(h2_m.valley_frac);
                v_h4.push(h4_m.valley_frac);
                v_c2.push(c2_m.valley_frac);
                v_c4.push(c4_m.valley_frac);
                v_c16.push(c16_m.valley_frac);
            }
            let mean = |v: &[f64]| {
                if v.is_empty() {
                    f64::NAN
                } else {
                    v.iter().sum::<f64>() / v.len() as f64
                }
            };
            println!(
                "| {k} | `{wl}` | {:.3}x | {:.4} ({:.1}%, n={}) | {:.3}x ({:.0}%) | {:.3}x ({:.0}%) | {:.3}x ({:.0}%) | {:.3}x ({:.0}%) | {:.3}x ({:.0}%) |",
                mean(&r_spf),
                mean(&wcmp_peaks),
                100.0 * mean(&wcmp_drops),
                wcmp_peaks.len(),
                mean(&r_h2), 100.0 * mean(&v_h2),
                mean(&r_h4), 100.0 * mean(&v_h4),
                mean(&r_c2), 100.0 * mean(&v_c2),
                mean(&r_c4), 100.0 * mean(&v_c4),
                mean(&r_c16), 100.0 * mean(&v_c16),
            );
        }
    }
    println!();
    Ok(())
}

fn run_expander_check() -> Result<(), String> {
    println!("## Experiment 5 (Exact Fluid): Production `CapacityHopDecay` on Expanders (Healthy, Damaged, and Heterogeneous 400G/100G)\n");
    println!(
        "| Fabric & Workload | `spf_ecmp` | `hop_nd4` vs SPF | `cap_d4` vs SPF | `cap_d4` vs `hop_nd4` | `cap_d2` vs `hop_nd2` |"
    );
    println!("| :--- | ---: | ---: | ---: | ---: | ---: |");

    let cases: Vec<(&str, u32, u32, usize, bool)> = vec![
        ("regular(32, 6) healthy", 32, 6, 0, false),
        ("regular(32, 6) 4 links down", 32, 6, 4, false),
        ("regular(32, 6) 400G/100G hetero", 32, 6, 0, true),
        ("regular(128, 8) 8 links down", 128, 8, 8, false),
    ];

    for (label, n, d, fail_k, hetero) in cases {
        for wl in ["skew-perm", "all-pairs"] {
            if n == 128 && wl == "all-pairs" {
                continue;
            }
            let mut spf_p = Vec::new();
            let mut h4_r = Vec::new();
            let mut c4_r = Vec::new();
            let mut c4_vs_h4 = Vec::new();
            let mut c2_vs_h2 = Vec::new();
            for seed in 1..=5u64 {
                let (mut topo, hosts) = sim::regular_graph(n, d, seed)?;
                if hetero {
                    for (idx, lnk) in topo.links.iter_mut().enumerate() {
                        lnk.capacity = if idx % 2 == 0 { 4000 } else { 1000 };
                    }
                }
                if fail_k > 0 {
                    let tiers_dummy: BTreeMap<Id, u8> = (0..n).map(|r| (r, 0)).collect();
                    fail_random_links(&mut topo, &tiers_dummy, fail_k, seed, false);
                }
                let tiers: BTreeMap<Id, u8> = (0..n).map(|r| (r, 0)).collect();
                let demands = make_demands(&hosts, wl);
                let spf = calculate(&topo, &hosts, seed, &Strategy::SpfEcmp)
                    .map_err(|e| format!("{e}"))?;
                let spf_m = eval_fluid(&topo, &hosts, &tiers, &demands, &spf.forwarding);
                if spf_m.dropped_demand_frac > 1e-9 {
                    continue;
                }
                let h2 = calculate(
                    &topo,
                    &hosts,
                    seed,
                    &Strategy::SprayDag {
                        dag: PointingDag::ShortestPathDag { max_fanout: None },
                        weights: SprayWeights::NormalizedHopDecay {
                            max_weight: 252,
                            decay: 2,
                            prune_subquantum: false,
                        },
                    },
                )
                .map_err(|e| format!("{e}"))?;
                let h4 = calculate(
                    &topo,
                    &hosts,
                    seed,
                    &Strategy::SprayDag {
                        dag: PointingDag::ShortestPathDag { max_fanout: None },
                        weights: SprayWeights::NormalizedHopDecay {
                            max_weight: 252,
                            decay: 4,
                            prune_subquantum: false,
                        },
                    },
                )
                .map_err(|e| format!("{e}"))?;
                let c2 = calculate(
                    &topo,
                    &hosts,
                    seed,
                    &Strategy::SprayDag {
                        dag: PointingDag::ShortestPathDag { max_fanout: None },
                        weights: SprayWeights::CapacityHopDecay {
                            max_weight: 252,
                            decay: 2,
                            prune_subquantum: false,
                        },
                    },
                )
                .map_err(|e| format!("{e}"))?;
                let c4 = calculate(
                    &topo,
                    &hosts,
                    seed,
                    &Strategy::SprayDag {
                        dag: PointingDag::ShortestPathDag { max_fanout: None },
                        weights: SprayWeights::CapacityHopDecay {
                            max_weight: 252,
                            decay: 4,
                            prune_subquantum: false,
                        },
                    },
                )
                .map_err(|e| format!("{e}"))?;
                let h2_m = eval_fluid(&topo, &hosts, &tiers, &demands, &h2.forwarding);
                let h4_m = eval_fluid(&topo, &hosts, &tiers, &demands, &h4.forwarding);
                let c2_m = eval_fluid(&topo, &hosts, &tiers, &demands, &c2.forwarding);
                let c4_m = eval_fluid(&topo, &hosts, &tiers, &demands, &c4.forwarding);

                spf_p.push(spf_m.peak_util);
                h4_r.push(h4_m.peak_util / spf_m.peak_util);
                c4_r.push(c4_m.peak_util / spf_m.peak_util);
                c4_vs_h4.push(c4_m.peak_util / h4_m.peak_util);
                c2_vs_h2.push(c2_m.peak_util / h2_m.peak_util);
            }
            let mean = |v: &[f64]| v.iter().sum::<f64>() / v.len().max(1) as f64;
            println!(
                "| `{label}` `{wl}` | {:.4} | {:.3}x | {:.3}x | {:.3}x | {:.3}x |",
                mean(&spf_p),
                mean(&h4_r),
                mean(&c4_r),
                mean(&c4_vs_h4),
                mean(&c2_vs_h2),
            );
        }
    }
    println!();
    Ok(())
}

fn main() -> Result<(), String> {
    if std::env::args().any(|a| a == "--only-expanders") {
        return run_expander_check();
    }
    run_canonical_disjoint()?;

    let sc_clos = sim::clos_scenario(16, 4, 1, 1)?;
    let clos_tiers: BTreeMap<Id, u8> = (0..20).map(|r| (r, if r < 16 { 0 } else { 1 })).collect();
    run_fluid_sweep(
        "Experiment 2 (Exact Fluid): Damaged 2-Tier `clos(16, 4)` (random leaf-spine links down, 20 seeds)",
        &sc_clos.topology,
        &sc_clos.hosts,
        &clos_tiers,
        &[0, 1, 2, 4, 8],
        false,
        20,
    )?;

    let sc_ft4 = sim::fat_tree_scenario(4, 1, 1)?;
    let ft4_tiers: BTreeMap<Id, u8> = (0..20)
        .map(|r| {
            let tier = if r < 4 {
                2
            } else if (r - 4) % 4 < 2 {
                0
            } else {
                1
            };
            (r, tier)
        })
        .collect();
    run_fluid_sweep(
        "Experiment 3 (Exact Fluid): Damaged 3-Tier `fat-tree k=4` (random Agg-Core links down, 20 seeds)",
        &sc_ft4.topology,
        &sc_ft4.hosts,
        &ft4_tiers,
        &[0, 1, 2, 4],
        true,
        20,
    )?;

    let sc_ft6 = sim::fat_tree_scenario(6, 1, 1)?;
    let ft6_tiers: BTreeMap<Id, u8> = (0..45)
        .map(|r| {
            let tier = if r < 9 {
                2
            } else if (r - 9) % 6 < 3 {
                0
            } else {
                1
            };
            (r, tier)
        })
        .collect();
    run_fluid_sweep(
        "Experiment 4 (Exact Fluid): Damaged 3-Tier `fat-tree k=6` (random Agg-Core links down, 20 seeds)",
        &sc_ft6.topology,
        &sc_ft6.hosts,
        &ft6_tiers,
        &[0, 2, 4, 8, 12],
        true,
        20,
    )?;

    Ok(())
}
