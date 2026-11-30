//! IPv4 Linux adapter. All kernel ownership is restricted to one network namespace.
use serde::{Deserialize, Serialize};
use spraypoint_core::*;
use std::collections::BTreeMap;

#[cfg(target_os = "linux")]
mod backend;
#[cfg(target_os = "linux")]
mod netlink;
#[cfg(target_os = "linux")]
pub use backend::LinuxBackend;

pub type Result<T> = std::result::Result<T, String>;
pub use spraypoint_core::{local_state, RoutingInput};

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct InterfaceByteCounters {
    pub rx_bytes: u64,
    pub tx_bytes: u64,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct InterfaceBinding {
    pub name: String,
    /// IPv4 peer address, only for fabric interfaces.
    pub gateway: Option<u32>,
}

/// One owner per namespace. These dedicated ranges must be reserved for this daemon.
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Bindings {
    pub router: Id,
    pub interfaces: BTreeMap<Id, InterfaceBinding>,
}
pub const SPRAY_TABLE: u32 = 10000;
pub const POINT_TABLE: u32 = 10001;
pub const RULE_BASE: u32 = 10000;
pub const RULE_END: u32 = 20000;
pub const PROTOCOL: u8 = 242;
pub const LEAF_BASE: u32 = 0x4000_0000;
pub const GROUP_BASE: u32 = 0x8000_0000;
pub const ID_LIMIT: u64 = 0x4000_0000;

impl Bindings {
    pub fn validate(&self, input: &RoutingInput) -> Result<()> {
        input
            .topology
            .validate(&input.hosts)
            .map_err(|e| e.to_string())?;
        self.validate_catalog(&ForwardingCatalog::from_input(input, self.router)?)
    }
    pub fn validate_catalog(&self, catalog: &ForwardingCatalog) -> Result<()> {
        catalog.validate()?;
        if catalog.router != self.router {
            return Err("binding router differs from catalog".into());
        }
        let expected: Vec<_> = catalog
            .interfaces
            .iter()
            .filter(|i| i.router == self.router)
            .map(|i| i.id)
            .collect();
        if expected.len() != self.interfaces.len()
            || expected.iter().any(|id| !self.interfaces.contains_key(id))
        {
            return Err("bindings must cover exactly the router's interfaces".into());
        }
        if expected.len() as u32 >= RULE_END - RULE_BASE {
            return Err("too many ingress bindings for reserved rule range".into());
        }
        let mut names = std::collections::BTreeSet::new();
        for (&id, b) in &self.interfaces {
            if id as u64 >= ID_LIMIT
                || b.name.is_empty()
                || b.name.len() > 15
                || !b
                    .name
                    .bytes()
                    .all(|c| c.is_ascii_alphanumeric() || c == b'-' || c == b'_')
                || !names.insert(&b.name)
            {
                return Err("invalid, oversized, or duplicate interface binding".into());
            }
            let fabric = catalog
                .interfaces
                .iter()
                .any(|i| i.id == id && i.context == Context::Pointing);
            if fabric != b.gateway.is_some() {
                return Err("fabric bindings require exactly one peer gateway".into());
            }
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn projection_does_not_keep_other_routers() {
        let mut s = ForwardingState {
            routers: [
                (1, RouterFib::default().into()),
                (2, RouterFib::default().into()),
            ]
            .into(),
        };
        assert_eq!(local_state(&mut s, 1).routers.len(), 1);
        assert!(!s.routers.contains_key(&1));
    }
}
