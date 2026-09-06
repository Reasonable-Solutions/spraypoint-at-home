use crate::*;
use std::collections::{BTreeMap, BTreeSet, VecDeque};

/// Validates all choices, independently of waypoint calculation and flow hashing.
pub fn validate_forwarding(
    topology: &Topology,
    hosts: &[Host],
    state: &ForwardingState,
) -> Result<(), String> {
    topology.validate(hosts).map_err(|e| e.to_string())?;
    let g = topology.graph();
    let mut bfs = crate::index::Bfs::new(&g);
    if state.routers.keys().ne(g.adj.keys()) {
        return Err("installed router set differs from active topology".into());
    }
    let mut ingress: BTreeMap<Id, BTreeMap<Id, Context>> =
        g.adj.keys().map(|&u| (u, BTreeMap::new())).collect();
    for i in g.interfaces.values().filter(|i| i.up) {
        if let Some(bindings) = ingress.get_mut(&i.router) {
            bindings.insert(i.id, i.context);
        }
    }
    for (&u, fib) in &state.routers {
        if fib.ingress != ingress[&u] {
            return Err(format!("router {u}: incorrect ingress contexts"));
        }
        for hops in fib.groups.values() {
            if hops.is_empty() {
                return Err(format!("router {u}: empty group"));
            }
            let mut seen = BTreeSet::new();
            for hop in hops {
                if hop.weight == 0
                    || !seen.insert((hop.link, hop.interface))
                    || !g.adj[&u].iter().any(|h| {
                        h.link == hop.link
                            && h.neighbor == hop.neighbor
                            && h.interface == hop.interface
                    })
                {
                    return Err(format!("router {u}: invalid nexthop {hop:?}"));
                }
            }
        }
        for table in [&fib.spray, &fib.pointing] {
            if table.len() != hosts.len() {
                return Err(format!("router {u}: incomplete destination table"));
            }
            for host in hosts {
                let e = table
                    .get(&host.id)
                    .ok_or_else(|| format!("router {u}: missing host {}", host.id))?;
                if e.prefix != host.prefix {
                    return Err("incorrect destination prefix".into());
                }
            }
        }
    }
    for host in hosts {
        let reachable = if g.host_up(host) {
            bfs.distances([host.router])
        } else {
            BTreeMap::new()
        };
        let mut reverse: BTreeMap<Id, Vec<Id>> = BTreeMap::new();
        let mut remaining = BTreeMap::new();
        let mut queue = VecDeque::new();
        for (&u, fib) in &state.routers {
            for context in [Context::Spray, Context::Pointing] {
                let action = &fib.table(context)[&host.id].action;
                if !reachable.contains_key(&u) {
                    if *action != Action::Unreachable {
                        return Err(format!(
                            "router {u}: physically unreachable destination has a route"
                        ));
                    }
                    continue;
                }
                match action {
                    Action::Deliver {
                        host: id,
                        interface,
                    } if *id == host.id && u == host.router && *interface == host.interface => {
                        if context == Context::Pointing {
                            queue.push_back(u);
                            remaining.insert(u, 0);
                        }
                    }
                    Action::Group { id } if u != host.router => {
                        let hops = fib.groups.get(id).ok_or("missing nexthop group")?;
                        if context == Context::Pointing {
                            remaining.insert(u, hops.len());
                            for hop in hops {
                                reverse.entry(hop.neighbor).or_default().push(u);
                            }
                        }
                    }
                    _ => {
                        return Err(format!(
                            "router {u}: invalid action for reachable host {}",
                            host.id
                        ))
                    }
                }
            }
        }
        let mut resolved = 0;
        while let Some(u) = queue.pop_front() {
            resolved += 1;
            for p in reverse.get(&u).into_iter().flatten() {
                let n = remaining.get_mut(p).unwrap();
                *n -= 1;
                if *n == 0 {
                    queue.push_back(*p);
                }
            }
        }
        if resolved != reachable.len() {
            return Err(format!(
                "pointing cycle or nonterminating branch for host {}",
                host.id
            ));
        }
    }
    Ok(())
}
