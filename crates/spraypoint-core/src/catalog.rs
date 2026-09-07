//! Declarative identities needed to encode and decode one router's FIB.
//! Unlike RoutingInput, this is not a fabric design or a routing database.
use crate::*;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct ForwardingCatalog {
    pub router: Id,
    pub interfaces: Vec<Interface>,
    pub hosts: Vec<Host>,
    pub nexthops: BTreeMap<Id, Nexthop>,
}
impl ForwardingCatalog {
    pub fn from_input(input: &RoutingInput, router: Id) -> Result<Self, String> {
        input
            .topology
            .validate(&input.hosts)
            .map_err(|e| e.to_string())?;
        let mut topology = input.topology.clone();
        for r in &mut topology.routers {
            r.up = true;
        }
        for i in &mut topology.interfaces {
            i.up = true;
        }
        for l in &mut topology.links {
            l.up = true;
        }
        let graph = topology.graph();
        let catalog = Self {
            router,
            interfaces: topology
                .interfaces
                .into_iter()
                .filter(|i| i.router == router)
                .collect(),
            hosts: input.hosts.clone(),
            nexthops: graph
                .adj
                .get(&router)
                .ok_or("local router absent")?
                .iter()
                .map(|h| (h.interface, h.clone()))
                .collect(),
        };
        catalog.validate()?;
        Ok(catalog)
    }
    pub fn validate(&self) -> Result<(), String> {
        let mut ids = BTreeSet::new();
        for i in &self.interfaces {
            if i.router != self.router || !ids.insert(i.id) {
                return Err("invalid local interface catalog".into());
            }
        }
        let mut host_ids = BTreeSet::new();
        let mut local_hosts = BTreeSet::new();
        for (n, h) in self.hosts.iter().enumerate() {
            if !host_ids.insert(h.id)
                || h.prefix.length > 32
                || !h.prefix.contains(h.address)
                || (h.prefix.length == 0 && h.prefix.network != 0)
                || (h.prefix.length < 32 && h.prefix.network & (u32::MAX >> h.prefix.length) != 0)
                || self.hosts[..n].iter().any(|p| {
                    h.prefix.contains(p.prefix.network) || p.prefix.contains(h.prefix.network)
                })
            {
                return Err("invalid/overlapping host catalog".into());
            }
            if h.router == self.router
                && (!self
                    .interfaces
                    .iter()
                    .any(|i| i.id == h.interface && i.context == Context::Spray)
                    || !local_hosts.insert(h.interface))
            {
                return Err("invalid local host catalog".into());
            }
        }
        for (&id, h) in &self.nexthops {
            if h.interface != id
                || h.neighbor == self.router
                || h.weight != 1
                || !self
                    .interfaces
                    .iter()
                    .any(|i| i.id == id && i.context == Context::Pointing)
            {
                return Err("invalid nexthop catalog".into());
            }
        }
        Ok(())
    }
    /// Immutable identity extension. Withdrawals retain decoding metadata, not
    /// forwarding entries. Rebinding an existing identity requires explicit GC.
    pub fn extend(&mut self, other: &Self) -> Result<(), String> {
        if self.router != other.router || self.interfaces != other.interfaces {
            return Err("local provisioning changed".into());
        }
        let mut next = self.clone();
        for h in &other.hosts {
            if let Some(old) = next.hosts.iter().find(|old| old.id == h.id) {
                if old != h {
                    return Err("host identity rebound".into());
                }
            } else {
                next.hosts.push(h.clone());
            }
        }
        for (&id, h) in &other.nexthops {
            if next.nexthops.get(&id).is_some_and(|old| old != h) {
                return Err("physical endpoint rebound".into());
            }
            next.nexthops.insert(id, h.clone());
        }
        next.hosts.sort_by_key(|h| h.id);
        next.validate()?;
        *self = next;
        Ok(())
    }
}
