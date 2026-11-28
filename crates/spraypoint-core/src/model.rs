use crate::{Shared, SharedSlice};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet, VecDeque};

pub type Id = u32;

#[derive(Clone, Copy, Debug, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
#[serde(rename_all = "snake_case")]
#[cfg_attr(
    feature = "rkyv-bench",
    derive(rkyv::Archive, rkyv::Serialize, rkyv::Deserialize)
)]
pub enum Context {
    Spray,
    Pointing,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Router {
    pub id: Id,
    pub up: bool,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Interface {
    pub id: Id,
    pub router: Id,
    pub context: Context,
    pub up: bool,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Link {
    pub id: Id,
    pub a: Id,
    pub b: Id,
    /// Full duplex capacity, independently available in each direction.
    pub capacity: u64,
    pub latency: u64,
    pub up: bool,
}

#[derive(Clone, Copy, Debug, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
#[serde(deny_unknown_fields)]
#[cfg_attr(
    feature = "rkyv-bench",
    derive(rkyv::Archive, rkyv::Serialize, rkyv::Deserialize)
)]
pub struct Prefix {
    pub network: u32,
    pub length: u8,
}
impl Prefix {
    pub fn contains(self, address: u32) -> bool {
        self.length <= 32
            && (self.length == 0
                || address >> (32 - self.length) == self.network >> (32 - self.length))
    }
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Host {
    pub id: Id,
    pub router: Id,
    pub interface: Id,
    pub prefix: Prefix,
    pub address: u32,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Topology {
    pub routers: Vec<Router>,
    pub interfaces: Vec<Interface>,
    pub links: Vec<Link>,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum CalculationError {
    Invalid {
        detail: String,
    },
    Unsupported {
        destination: Id,
        router: Option<Id>,
        reason: String,
    },
    InvalidForwarding {
        detail: String,
    },
}
impl std::fmt::Display for CalculationError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{self:?}")
    }
}
impl std::error::Error for CalculationError {}
pub fn invalid(detail: impl Into<String>) -> CalculationError {
    CalculationError::Invalid {
        detail: detail.into(),
    }
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
#[serde(deny_unknown_fields)]
#[cfg_attr(
    feature = "rkyv-bench",
    derive(rkyv::Archive, rkyv::Serialize, rkyv::Deserialize)
)]
pub struct Nexthop {
    pub neighbor: Id,
    pub interface: Id,
    pub link: Id,
    pub weight: u32,
}
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(tag = "kind", rename_all = "snake_case")]
#[cfg_attr(
    feature = "rkyv-bench",
    derive(rkyv::Archive, rkyv::Serialize, rkyv::Deserialize)
)]
pub enum Action {
    Deliver { host: Id, interface: Id },
    Group { id: u64 },
    Unreachable,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[cfg_attr(
    feature = "rkyv-bench",
    derive(rkyv::Archive, rkyv::Serialize, rkyv::Deserialize)
)]
pub struct Entry {
    pub prefix: Prefix,
    pub action: Action,
}

#[derive(Clone, Debug, Default, Serialize, Deserialize, PartialEq, Eq)]
#[cfg_attr(
    feature = "rkyv-bench",
    derive(rkyv::Archive, rkyv::Serialize, rkyv::Deserialize)
)]
pub struct RouterFib {
    pub ingress: BTreeMap<Id, Context>,
    pub groups: BTreeMap<u64, SharedSlice<Nexthop>>,
    pub spray: BTreeMap<Id, Entry>,
    pub pointing: BTreeMap<Id, Entry>,
}
impl RouterFib {
    pub fn table(&self, c: Context) -> &BTreeMap<Id, Entry> {
        match c {
            Context::Spray => &self.spray,
            Context::Pointing => &self.pointing,
        }
    }
    pub fn table_mut(&mut self, c: Context) -> &mut BTreeMap<Id, Entry> {
        match c {
            Context::Spray => &mut self.spray,
            Context::Pointing => &mut self.pointing,
        }
    }
    pub fn lookup(&self, c: Context, address: u32) -> Option<&Entry> {
        self.table(c)
            .values()
            .filter(|e| e.prefix.contains(address))
            .max_by_key(|e| e.prefix.length)
    }
}
#[derive(Clone, Debug, Default, Serialize, Deserialize, PartialEq, Eq)]
#[cfg_attr(
    feature = "rkyv-bench",
    derive(rkyv::Archive, rkyv::Serialize, rkyv::Deserialize)
)]
pub struct ForwardingState {
    pub routers: BTreeMap<Id, Shared<RouterFib>>,
}

/// Indexed active physical graph, reusable by validators and traffic evaluation.
pub struct Graph {
    pub adj: BTreeMap<Id, Vec<Nexthop>>,
    pub interfaces: BTreeMap<Id, Interface>,
    pub links: BTreeMap<Id, Link>,
}
impl Graph {
    pub fn distances(&self, starts: impl IntoIterator<Item = Id>) -> BTreeMap<Id, usize> {
        let mut distances = BTreeMap::new();
        let mut queue = VecDeque::new();
        for s in starts {
            if self.adj.contains_key(&s) && distances.insert(s, 0).is_none() {
                queue.push_back(s);
            }
        }
        while let Some(u) = queue.pop_front() {
            let d = distances[&u];
            for hop in &self.adj[&u] {
                if let std::collections::btree_map::Entry::Vacant(e) = distances.entry(hop.neighbor)
                {
                    e.insert(d + 1);
                    queue.push_back(hop.neighbor);
                }
            }
        }
        distances
    }
    pub fn host_up(&self, host: &Host) -> bool {
        self.adj.contains_key(&host.router)
            && self.interfaces.get(&host.interface).is_some_and(|i| i.up)
    }
}
impl Topology {
    pub fn normalize(&mut self) {
        self.routers.sort_by_key(|r| r.id);
        self.interfaces.sort_by_key(|i| i.id);
        self.links.sort_by_key(|l| l.id);
    }
    pub fn graph(&self) -> Graph {
        let mut adj: BTreeMap<_, Vec<_>> = self
            .routers
            .iter()
            .filter(|r| r.up)
            .map(|r| (r.id, vec![]))
            .collect();
        let interfaces: BTreeMap<_, _> =
            self.interfaces.iter().map(|i| (i.id, i.clone())).collect();
        let links = self.links.iter().map(|l| (l.id, l.clone())).collect();
        for l in self.links.iter().filter(|l| l.up) {
            let (Some(a), Some(b)) = (interfaces.get(&l.a), interfaces.get(&l.b)) else {
                continue;
            };
            if a.up && b.up && adj.contains_key(&a.router) && adj.contains_key(&b.router) {
                adj.get_mut(&a.router).unwrap().push(Nexthop {
                    neighbor: b.router,
                    interface: a.id,
                    link: l.id,
                    weight: 1,
                });
                adj.get_mut(&b.router).unwrap().push(Nexthop {
                    neighbor: a.router,
                    interface: b.id,
                    link: l.id,
                    weight: 1,
                });
            }
        }
        for hops in adj.values_mut() {
            hops.sort();
        }
        Graph {
            adj,
            interfaces,
            links,
        }
    }
    pub fn validate(&self, hosts: &[Host]) -> Result<(), CalculationError> {
        fn unique(
            ids: impl Iterator<Item = Id>,
            label: &str,
        ) -> Result<BTreeSet<Id>, CalculationError> {
            let mut set = BTreeSet::new();
            for id in ids {
                if !set.insert(id) {
                    return Err(invalid(format!("duplicate {label} {id}")));
                }
            }
            Ok(set)
        }
        let routers = unique(self.routers.iter().map(|r| r.id), "router")?;
        unique(self.interfaces.iter().map(|i| i.id), "interface")?;
        unique(self.links.iter().map(|l| l.id), "link")?;
        unique(hosts.iter().map(|h| h.id), "host")?;
        let interfaces: BTreeMap<_, _> = self.interfaces.iter().map(|i| (i.id, i)).collect();
        for i in &self.interfaces {
            if !routers.contains(&i.router) {
                return Err(invalid("interface references absent router"));
            }
        }
        let mut occupied = BTreeSet::new();
        let mut edges = BTreeSet::new();
        for l in &self.links {
            let a = interfaces
                .get(&l.a)
                .ok_or_else(|| invalid("absent link endpoint"))?;
            let b = interfaces
                .get(&l.b)
                .ok_or_else(|| invalid("absent link endpoint"))?;
            if l.capacity == 0
                || a.router == b.router
                || a.context != Context::Pointing
                || b.context != Context::Pointing
                || !occupied.insert(a.id)
                || !occupied.insert(b.id)
                || !edges.insert((a.router.min(b.router), a.router.max(b.router)))
            {
                return Err(invalid("expected positive-capacity simple fabric graph with unique pointing interfaces"));
            }
        }
        let mut prefixes = Vec::with_capacity(hosts.len());
        for h in hosts {
            let i = interfaces
                .get(&h.interface)
                .ok_or_else(|| invalid("absent host interface"))?;
            if i.router != h.router || i.context != Context::Spray || !occupied.insert(i.id) {
                return Err(invalid("invalid host attachment"));
            }
            let p = h.prefix;
            if p.length > 32
                || !p.contains(h.address)
                || (p.length == 0 && p.network != 0)
                || (p.length < 32 && p.network & (u32::MAX >> p.length) != 0)
            {
                return Err(invalid("invalid IPv4 prefix/address"));
            }
            prefixes.push(p);
        }
        // Canonical CIDR prefixes overlap iff one contains the other; sorted by
        // (network, length), any containing prefix immediately precedes its subprefix.
        prefixes.sort_unstable();
        if prefixes.windows(2).any(|w| w[0].contains(w[1].network)) {
            return Err(invalid("overlapping host prefixes"));
        }
        Ok(())
    }
}

#[cfg(test)]
mod validate_tests {
    use super::*;

    fn topology_with_prefixes(prefixes: &[Prefix]) -> (Topology, Vec<Host>) {
        let routers = vec![Router { id: 0, up: true }];
        let mut interfaces = vec![];
        let mut hosts = vec![];
        for (i, &prefix) in prefixes.iter().enumerate() {
            let id = i as Id;
            interfaces.push(Interface {
                id,
                router: 0,
                context: Context::Spray,
                up: true,
            });
            hosts.push(Host {
                id,
                router: 0,
                interface: id,
                prefix,
                address: prefix.network,
            });
        }
        (
            Topology {
                routers,
                interfaces,
                links: vec![],
            },
            hosts,
        )
    }

    #[test]
    fn host_prefix_disjointness_checks_all_overlap_shapes() {
        let disjoint = [
            Prefix {
                network: 0x0a00_0200,
                length: 24,
            },
            Prefix {
                network: 0x0a00_0000,
                length: 24,
            },
            Prefix {
                network: 0x0a00_0100,
                length: 24,
            },
        ];
        let (t, h) = topology_with_prefixes(&disjoint);
        assert!(t.validate(&h).is_ok());

        for overlapping in [
            vec![
                Prefix {
                    network: 0x0a00_0200,
                    length: 24,
                },
                Prefix {
                    network: 0x0a00_0000,
                    length: 16,
                },
            ],
            vec![
                Prefix {
                    network: 0x0a00_0100,
                    length: 24,
                },
                Prefix {
                    network: 0x0a00_0100,
                    length: 24,
                },
            ],
            vec![
                Prefix {
                    network: 0x0a00_0100,
                    length: 24,
                },
                Prefix {
                    network: 0,
                    length: 0,
                },
            ],
        ] {
            let (t, h) = topology_with_prefixes(&overlapping);
            assert!(t.validate(&h).is_err(), "{overlapping:?}");
        }
    }
}
