//! Source-neutral active topology. No protocol or operating-system dependencies.
use serde::{Deserialize, Serialize};
use spraypoint_core::*;
use std::collections::{BTreeMap, BTreeSet};

pub type Result<T> = std::result::Result<T, String>;

/// Version-one lab identity profile. IDs are intrinsic, never allocated in
/// discovery order. Disjoint interface ranges leave Linux's ownership bits free.
pub const ROUTER_LIMIT: Id = 16384;
pub const METRIC: u32 = 10;
pub fn system_id(router: Id) -> Result<String> {
    if router >= ROUTER_LIMIT {
        return Err("router exceeds identity profile".into());
    }
    Ok(format!("0000.0000.{:04x}", router + 1))
}
pub fn router_id(system: &str) -> Result<Id> {
    let suffix = system
        .strip_prefix("0000.0000.")
        .ok_or("unsupported system-ID namespace")?;
    if suffix.len() != 4 {
        return Err("invalid system ID".into());
    }
    let n = u32::from_str_radix(suffix, 16).map_err(|e| e.to_string())?;
    if n == 0 || n > ROUTER_LIMIT {
        return Err("router exceeds identity profile".into());
    }
    Ok(n - 1)
}
pub fn fabric_interface(router: Id, peer: Id) -> Id {
    0x1000_0000 + router * ROUTER_LIMIT + peer
}
pub fn link_id(a: Id, b: Id) -> Id {
    a.min(b) * ROUTER_LIMIT + a.max(b)
}
pub fn host_id(prefix: Prefix) -> Result<Id> {
    if prefix.length != 24 || prefix.network >> 24 != 10 || prefix.network & 255 != 0 {
        return Err("host identity profile requires a canonical 10/8 /24".into());
    }
    Ok((prefix.network >> 8) & 65535)
}
pub fn host_interface(prefix: Prefix) -> Result<Id> {
    Ok(0x3000_0000 + host_id(prefix)?)
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
#[serde(deny_unknown_fields)]
pub struct Edge {
    pub a: Id,
    pub b: Id,
    pub metric: u32,
}
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
#[serde(deny_unknown_fields)]
pub struct Attachment {
    pub prefix: Prefix,
    pub router: Id,
}
#[derive(Clone, Debug, Default, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct CanonicalGraph {
    pub routers: BTreeSet<Id>,
    pub edges: Vec<Edge>,
    pub hosts: Vec<Attachment>,
}
impl CanonicalGraph {
    pub fn normalize(&mut self) -> Result<()> {
        if self.routers.iter().any(|r| *r >= ROUTER_LIMIT) {
            return Err("router exceeds identity profile".into());
        }
        for e in &mut self.edges {
            if e.a > e.b {
                std::mem::swap(&mut e.a, &mut e.b);
            }
            if e.a == e.b
                || !self.routers.contains(&e.a)
                || !self.routers.contains(&e.b)
                || e.metric != METRIC
            {
                return Err(
                    "unsupported edge or metric (expected simple, metric 10 fabric)".into(),
                );
            }
        }
        self.edges.sort();
        if self
            .edges
            .windows(2)
            .any(|w| (w[0].a, w[0].b) == (w[1].a, w[1].b))
        {
            return Err("parallel links unsupported".into());
        }
        self.hosts.sort();
        let mut prefixes = BTreeSet::new();
        for h in &self.hosts {
            host_id(h.prefix)?;
            if !self.routers.contains(&h.router) || !prefixes.insert(h.prefix) {
                return Err("absent or ambiguous prefix owner".into());
            }
        }
        Ok(())
    }
    pub fn digest(&self) -> Result<String> {
        let mut graph = self.clone();
        graph.normalize()?;
        digest("spraypoint-topology-v1", &graph).map_err(|e| e.to_string())
    }
    pub fn component(&self, root: Id) -> Result<Self> {
        let mut graph = self.clone();
        graph.normalize()?;
        if !graph.routers.contains(&root) {
            return Err("local router absent".into());
        }
        let mut seen = BTreeSet::from([root]);
        loop {
            let before = seen.len();
            for e in &graph.edges {
                if seen.contains(&e.a) || seen.contains(&e.b) {
                    seen.extend([e.a, e.b]);
                }
            }
            if seen.len() == before {
                break;
            }
        }
        graph
            .edges
            .retain(|e| seen.contains(&e.a) && seen.contains(&e.b));
        graph.hosts.retain(|h| seen.contains(&h.router));
        graph.routers = seen;
        Ok(graph)
    }
    pub fn routing_input(&self, seed: u64, strategy: Strategy) -> Result<RoutingInput> {
        let mut graph = self.clone();
        graph.normalize()?;
        let mut topology = Topology {
            routers: graph
                .routers
                .iter()
                .map(|id| Router { id: *id, up: true })
                .collect(),
            interfaces: vec![],
            links: vec![],
        };
        for e in &graph.edges {
            for (r, p) in [(e.a, e.b), (e.b, e.a)] {
                topology.interfaces.push(Interface {
                    id: fabric_interface(r, p),
                    router: r,
                    context: Context::Pointing,
                    up: true,
                });
            }
            topology.links.push(Link {
                id: link_id(e.a, e.b),
                a: fabric_interface(e.a, e.b),
                b: fabric_interface(e.b, e.a),
                capacity: 1,
                latency: 1,
                up: true,
            });
        }
        let mut hosts = vec![];
        for h in &graph.hosts {
            let interface = host_interface(h.prefix)?;
            topology.interfaces.push(Interface {
                id: interface,
                router: h.router,
                context: Context::Spray,
                up: true,
            });
            hosts.push(Host {
                id: host_id(h.prefix)?,
                router: h.router,
                interface,
                prefix: h.prefix,
                address: h.prefix.network + 1,
            });
        }
        topology.validate(&hosts).map_err(|e| e.to_string())?;
        let mut input = RoutingInput {
            version: 1,
            seed,
            strategy,
            topology,
            hosts,
        };
        input.normalize();
        Ok(input)
    }
    /// Independent static adapter: read physical state, not protocol snapshots.
    pub fn from_static(input: &RoutingInput, root: Id) -> Result<Self> {
        input
            .topology
            .validate(&input.hosts)
            .map_err(|e| e.to_string())?;
        let active = input.topology.graph();
        let mut graph = Self {
            routers: active.adj.keys().copied().collect(),
            ..Self::default()
        };
        for (&a, hops) in &active.adj {
            for hop in hops {
                if a < hop.neighbor {
                    graph.edges.push(Edge {
                        a,
                        b: hop.neighbor,
                        metric: METRIC,
                    });
                }
            }
        }
        graph.hosts = input
            .hosts
            .iter()
            .filter(|h| active.host_up(h))
            .map(|h| Attachment {
                prefix: h.prefix,
                router: h.router,
            })
            .collect();
        graph.component(root)
    }
}

#[derive(Clone, Debug, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct GraphDiff {
    pub missing_routers: BTreeSet<Id>,
    pub unexpected_routers: BTreeSet<Id>,
    pub missing_edges: Vec<Edge>,
    pub unexpected_edges: Vec<Edge>,
    pub metric_differences: Vec<(Id, Id, u32, u32)>,
    pub missing_hosts: Vec<Attachment>,
    pub unexpected_hosts: Vec<Attachment>,
}
impl GraphDiff {
    pub fn between(expected: &CanonicalGraph, actual: &CanonicalGraph) -> Self {
        let em: BTreeMap<_, _> = expected
            .edges
            .iter()
            .map(|e| ((e.a, e.b), e.metric))
            .collect();
        Self {
            missing_routers: expected
                .routers
                .difference(&actual.routers)
                .copied()
                .collect(),
            unexpected_routers: actual
                .routers
                .difference(&expected.routers)
                .copied()
                .collect(),
            missing_edges: expected
                .edges
                .iter()
                .filter(|e| !actual.edges.contains(e))
                .cloned()
                .collect(),
            unexpected_edges: actual
                .edges
                .iter()
                .filter(|e| !expected.edges.contains(e))
                .cloned()
                .collect(),
            metric_differences: actual
                .edges
                .iter()
                .filter_map(|e| {
                    em.get(&(e.a, e.b))
                        .filter(|m| **m != e.metric)
                        .map(|m| (e.a, e.b, *m, e.metric))
                })
                .collect(),
            missing_hosts: expected
                .hosts
                .iter()
                .filter(|h| !actual.hosts.contains(h))
                .cloned()
                .collect(),
            unexpected_hosts: actual
                .hosts
                .iter()
                .filter(|h| !expected.hosts.contains(h))
                .cloned()
                .collect(),
        }
    }
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct Snapshot {
    pub graph: CanonicalGraph,
    /// Local endpoint realization, not remote physical wiring.
    pub interfaces: BTreeMap<Id, String>,
    pub source_digest: String,
}
pub trait TopologyProvider {
    fn snapshot(&mut self) -> Result<Snapshot>;
}

/// Static/simulator input projected through the same identity profile as a
/// learned graph. Local physical names are realization metadata, not graph data.
pub struct StaticProvider {
    pub input: RoutingInput,
    pub router: Id,
    pub interfaces: BTreeMap<Id, String>,
}
impl TopologyProvider for StaticProvider {
    fn snapshot(&mut self) -> Result<Snapshot> {
        let graph = CanonicalGraph::from_static(&self.input, self.router)?;
        let mut interfaces = BTreeMap::new();
        let name = |id| {
            self.interfaces
                .get(&id)
                .cloned()
                .ok_or_else(|| format!("missing local interface {id}"))
        };
        for hop in &self.input.topology.graph().adj[&self.router] {
            interfaces.insert(
                fabric_interface(self.router, hop.neighbor),
                name(hop.interface)?,
            );
        }
        for host in self.input.hosts.iter().filter(|h| h.router == self.router) {
            interfaces.insert(host_interface(host.prefix)?, name(host.interface)?);
        }
        Ok(Snapshot {
            graph,
            interfaces,
            source_digest: digest("spraypoint-static-source-v1", &self.input)
                .map_err(|e| e.to_string())?,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use proptest::prelude::*;
    proptest! {
        #[test]
        fn identities_roundtrip(r in 0..ROUTER_LIMIT, p in 0..ROUTER_LIMIT) {
            prop_assert_eq!(router_id(&system_id(r).unwrap()).unwrap(),r);
            prop_assert!(fabric_interface(r,p)<0x3000_0000);
            if r!=p { prop_assert_ne!(fabric_interface(r,p),fabric_interface(p,r)); }
        }
    }
    #[test]
    fn canonical_order_and_diff() {
        let mut a = CanonicalGraph {
            routers: [0, 1, 2].into(),
            edges: vec![Edge {
                a: 1,
                b: 0,
                metric: 10,
            }],
            hosts: vec![],
        };
        let before = a.digest().unwrap();
        a.normalize().unwrap();
        assert_eq!(before, a.digest().unwrap());
        let b = a.component(0).unwrap();
        assert_eq!(b.routers, BTreeSet::from([0, 1]));
        assert_eq!(
            GraphDiff::between(&a, &b).missing_routers,
            BTreeSet::from([2])
        );
        a.edges.push(a.edges[0].clone());
        assert!(a.normalize().is_err());
    }
}
