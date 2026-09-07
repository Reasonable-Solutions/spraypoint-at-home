//! Backend-neutral, versioned control-plane input.
use crate::*;
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct RoutingInput {
    pub version: u32,
    pub seed: u64,
    pub strategy: Strategy,
    pub topology: Topology,
    pub hosts: Vec<Host>,
}

impl RoutingInput {
    pub fn normalize(&mut self) {
        self.topology.normalize();
        self.hosts.sort_by_key(|h| h.id);
    }
    pub fn calculate(&self) -> Result<ForwardingState, String> {
        if self.version != 1 {
            return Err("unsupported routing-input version".into());
        }
        calculate(&self.topology, &self.hosts, self.seed, &self.strategy)
            .map(|c| c.forwarding)
            .map_err(|e| e.to_string())
    }
    /// Operational updates cannot silently change physical bindings or route keys.
    pub fn same_wiring(&self, other: &Self) -> bool {
        fn design(t: &Topology) -> Topology {
            let mut t = t.clone();
            for r in &mut t.routers {
                r.up = true;
            }
            for i in &mut t.interfaces {
                i.up = true;
            }
            for l in &mut t.links {
                l.up = true;
            }
            t.normalize();
            t
        }
        self.hosts == other.hosts && design(&self.topology) == design(&other.topology)
    }
}

pub fn local_state(state: &mut ForwardingState, router: Id) -> ForwardingState {
    ForwardingState {
        routers: state
            .routers
            .remove(&router)
            .map(|fib| [(router, fib)].into())
            .unwrap_or_default(),
    }
}
