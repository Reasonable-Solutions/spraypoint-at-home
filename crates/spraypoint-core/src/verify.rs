use crate::*;
use std::collections::BTreeMap;

/// Validates all choices, independently of waypoint calculation and flow hashing.
pub fn validate_forwarding(
    topology: &Topology,
    hosts: &[Host],
    state: &ForwardingState,
) -> Result<(), String> {
    topology.validate(hosts).map_err(|e| e.to_string())?;
    let g = topology.graph();
    let graph = crate::index::DenseGraph::new(&g);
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
    let mut seen = Vec::new();
    for (&u, fib) in &state.routers {
        if fib.ingress != ingress[&u] {
            return Err(format!("router {u}: incorrect ingress contexts"));
        }
        for hops in fib.groups.values() {
            if hops.is_empty() {
                return Err(format!("router {u}: empty group"));
            }
            seen.clear();
            for hop in hops {
                if hop.weight == 0
                    || seen.contains(&(hop.link, hop.interface))
                    || !g.adj[&u].iter().any(|h| {
                        h.link == hop.link
                            && h.neighbor == hop.neighbor
                            && h.interface == hop.interface
                    })
                {
                    return Err(format!("router {u}: invalid nexthop {hop:?}"));
                }
                seen.push((hop.link, hop.interface));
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
    let mut reverse = vec![Vec::new(); graph.ids.len()];
    let mut remaining = vec![0; graph.ids.len()];
    let mut queue = Vec::with_capacity(graph.ids.len());
    for host in hosts {
        let component = if g.host_up(host) {
            Some(graph.components[graph.indices[&host.router]])
        } else {
            None
        };
        for parents in &mut reverse {
            parents.clear();
        }
        remaining.fill(0);
        queue.clear();
        let mut reachable = 0;
        for (index, (&u, fib)) in state.routers.iter().enumerate() {
            let is_reachable = component == Some(graph.components[index]);
            reachable += usize::from(is_reachable);
            for context in [Context::Spray, Context::Pointing] {
                let action = &fib.table(context)[&host.id].action;
                if !is_reachable {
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
                            queue.push(index);
                        }
                    }
                    Action::Group { id } if u != host.router => {
                        let hops = fib.groups.get(id).ok_or("missing nexthop group")?;
                        if context == Context::Pointing {
                            remaining[index] = hops.len();
                            for hop in hops {
                                reverse[graph.indices[&hop.neighbor]].push(index);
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
        while resolved < queue.len() {
            let u = queue[resolved];
            resolved += 1;
            for &p in &reverse[u] {
                let n = &mut remaining[p];
                *n -= 1;
                if *n == 0 {
                    queue.push(p);
                }
            }
        }
        if resolved != reachable {
            return Err(format!(
                "pointing cycle or nonterminating branch for host {}",
                host.id
            ));
        }
    }
    Ok(())
}
