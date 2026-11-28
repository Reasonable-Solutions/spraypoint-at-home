use crate::{
    wire::{Api, Operation as Op, Path, Row},
    Result,
};
use serde::{Deserialize, Serialize};
use spraypoint_core::*;
use std::{
    cell::Cell,
    collections::{BTreeMap, BTreeSet},
};

pub const SPRAY_TABLE: u32 = 10000;
pub const POINT_TABLE: u32 = 10001;
pub const GROUP_TABLE: u32 = 10002;
const TABLES: [u32; 3] = [SPRAY_TABLE, POINT_TABLE, GROUP_TABLE];
const FLOW_HASH: u32 = 31; // Source/destination IP, ports and protocol.
const CARRIER_BASE: u32 = 0xc6130001; // 198.19.0.1, isolated recursive-resolution table.

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct InterfaceBinding {
    pub mac: [u8; 6],
    pub address: u32,
    pub prefix_length: u8,
    pub gateway: Option<u32>,
}
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Bindings {
    pub router: Id,
    pub api_socket: String,
    pub interfaces: BTreeMap<Id, InterfaceBinding>,
}
pub struct VppBackend<A: Api> {
    api: A,
    bindings: Bindings,
    catalog: ForwardingCatalog,
    carriers: BTreeMap<u64, u32>,
    stable_carriers: bool,
    writes: Cell<u64>,
}
fn table(c: Context) -> u32 {
    match c {
        Context::Spray => SPRAY_TABLE,
        Context::Pointing => POINT_TABLE,
    }
}
fn context(t: u32) -> Result<Context> {
    match t {
        SPRAY_TABLE => Ok(Context::Spray),
        POINT_TABLE => Ok(Context::Pointing),
        _ => Err("invalid ingress table".into()),
    }
}
fn prefix(r: &Row) -> Result<Prefix> {
    if r.length > 32 {
        return Err("invalid observed prefix".into());
    }
    Ok(Prefix {
        // Interface-created routes can retain the interface's host bits in dumps.
        network: r.address & u32::MAX.checked_shl(32 - r.length).unwrap_or(0),
        length: r.length as u8,
    })
}
impl<A: Api> VppBackend<A> {
    pub fn new(api: A, bindings: Bindings, mut design: RoutingInput) -> Result<Self> {
        design.normalize();
        let catalog = ForwardingCatalog::from_input(&design, bindings.router)?;
        Self::with_catalog(api, bindings, catalog, false)
    }
    pub fn from_catalog(api: A, bindings: Bindings, catalog: ForwardingCatalog) -> Result<Self> {
        Self::with_catalog(api, bindings, catalog, true)
    }
    fn with_catalog(
        api: A,
        bindings: Bindings,
        catalog: ForwardingCatalog,
        stable_carriers: bool,
    ) -> Result<Self> {
        catalog.validate()?;
        if catalog.router != bindings.router {
            return Err("catalog router differs from bindings".into());
        }
        let expected: BTreeSet<_> = catalog
            .interfaces
            .iter()
            .filter(|i| i.router == bindings.router)
            .map(|i| i.id)
            .collect();
        if expected.is_empty() || expected != bindings.interfaces.keys().copied().collect() {
            return Err("VPP bindings must cover exactly one router".into());
        }
        if catalog.hosts.len() > 65533
            || (stable_carriers && catalog.hosts.iter().any(|h| h.id >= 65533))
        {
            return Err("VPP carrier range exhausted".into());
        }
        let mut macs = BTreeSet::new();
        let mut fabric_subnets: Vec<(Id, Prefix)> = vec![];
        for (&id, b) in &bindings.interfaces {
            let fabric = catalog
                .interfaces
                .iter()
                .any(|i| i.id == id && i.context == Context::Pointing);
            if b.prefix_length > 32
                || b.mac[0] & 1 != 0
                || b.mac == [0; 6]
                || !macs.insert(b.mac)
                || fabric != b.gateway.is_some()
            {
                return Err("invalid VPP interface binding".into());
            }
            let subnet = Prefix {
                network: b.address
                    & u32::MAX
                        .checked_shl(32 - b.prefix_length as u32)
                        .unwrap_or(0),
                length: b.prefix_length,
            };
            if let Some(gateway) = b.gateway {
                if gateway == b.address || !subnet.contains(gateway) {
                    return Err("VPP gateway must be a distinct on-link address".into());
                }
                // Connected/local routes participate in the same pointing FIB
                // as host routes. Never let plumbing shadow a logical route.
                if let Some(host) = catalog.hosts.iter().find(|h| {
                    subnet.contains(h.prefix.network) || h.prefix.contains(subnet.network)
                }) {
                    return Err(format!(
                        "VPP fabric interface {id} overlaps host prefix {}",
                        host.id
                    ));
                }
                if let Some((other, _)) = fabric_subnets
                    .iter()
                    .find(|(_, p)| subnet.contains(p.network) || p.contains(subnet.network))
                {
                    return Err(format!(
                        "VPP fabric interfaces {id} and {other} have overlapping subnets"
                    ));
                }
                fabric_subnets.push((id, subnet));
            } else {
                let host = catalog
                    .hosts
                    .iter()
                    .find(|h| h.interface == id)
                    .ok_or("host-facing VPP interface has no host prefix")?;
                if b.prefix_length != host.prefix.length
                    || !host.prefix.contains(b.address)
                    || b.address == host.address
                {
                    return Err("VPP host binding does not match the attached prefix".into());
                }
            }
        }
        let carriers = std::iter::once((0, CARRIER_BASE))
            .chain(catalog.hosts.iter().enumerate().map(|(n, h)| {
                (
                    h.id as u64 + 1,
                    CARRIER_BASE + if stable_carriers { h.id } else { n as u32 } + 1,
                )
            }))
            .collect();
        let out = Self {
            api,
            bindings,
            catalog,
            carriers,
            stable_carriers,
            writes: Cell::new(0),
        };
        out.tables()?;
        out.indices()?;
        out.read()?;
        Ok(out)
    }
    pub fn writes(&self) -> u64 {
        self.writes.get()
    }
    pub fn extend_catalog(&mut self, catalog: &ForwardingCatalog) -> Result<()> {
        if !self.stable_carriers {
            return Err("static backend catalog is immutable".into());
        }
        let mut next = self.catalog.clone();
        next.extend(catalog)?;
        for h in &next.hosts {
            if h.id >= 65533 {
                return Err("VPP stable carrier range exhausted".into());
            }
            for b in self
                .bindings
                .interfaces
                .values()
                .filter(|b| b.gateway.is_some())
            {
                let subnet = Prefix {
                    network: b.address
                        & u32::MAX
                            .checked_shl(32 - b.prefix_length as u32)
                            .unwrap_or(0),
                    length: b.prefix_length,
                };
                if subnet.contains(h.prefix.network) || h.prefix.contains(subnet.network) {
                    return Err("learned host prefix overlaps VPP fabric".into());
                }
            }
        }
        for h in &next.hosts {
            self.carriers
                .insert(h.id as u64 + 1, CARRIER_BASE + h.id + 1);
        }
        self.catalog = next;
        Ok(())
    }
    fn write(&self, op: Op, r: &Row, add: bool) -> Result<()> {
        self.api.call(op, r, add)?;
        self.writes.set(self.writes.get() + 1);
        Ok(())
    }
    fn name(&self, id: u32) -> String {
        format!("spraypoint-r{}-{id}", self.bindings.router)
    }
    fn tables(&self) -> Result<BTreeSet<u32>> {
        let mut present = BTreeSet::new();
        for r in self.api.call(Op::Tables, &Row::default(), false)? {
            if TABLES.contains(&r.id) {
                if r.name()? != self.name(r.id) {
                    return Err(format!("foreign VPP table {}", r.id));
                }
                present.insert(r.id);
            }
        }
        Ok(present)
    }
    fn indices(&self) -> Result<BTreeMap<Id, u32>> {
        let rows = self.api.call(Op::Interfaces, &Row::default(), false)?;
        self.bindings
            .interfaces
            .iter()
            .map(|(&id, b)| {
                let matches: Vec<_> = rows.iter().filter(|r| r.mac == b.mac).collect();
                if matches.len() != 1 {
                    return Err(format!("missing/ambiguous VPP interface {id}"));
                }
                Ok((id, matches[0].id))
            })
            .collect()
    }
    fn routes(&self, t: u32) -> Result<Vec<Row>> {
        self.api.call(Op::Routes, &Row::id(t), false)
    }
    fn bound_table(&self, i: u32) -> Result<u32> {
        let rows = self.api.call(Op::GetTable, &Row::id(i), false)?;
        if rows.len() != 1 {
            return Err("missing interface table reply".into());
        }
        Ok(rows[0].id)
    }
    fn hop(&self, iface: Id) -> Result<Nexthop> {
        self.catalog
            .nexthops
            .get(&iface)
            .cloned()
            .ok_or("nexthop is not a learned fabric edge".into())
    }
    fn carrier(&self, id: u64) -> Result<u32> {
        self.carriers
            .get(&id)
            .copied()
            .ok_or_else(|| "unknown logical group".into())
    }
    fn ensure_tables(&self) -> Result<()> {
        let present = self.tables()?;
        for t in TABLES {
            if !present.contains(&t) {
                self.write(Op::Table, &Row::named(t, &self.name(t))?, true)?;
            }
            // Read even existing tables: a previous request may have failed
            // between creation and configuration, or settings may have drifted.
            let hash = self.hash(t)?;
            if hash.address != FLOW_HASH {
                self.write(
                    Op::Hash,
                    &Row {
                        id: t,
                        address: FLOW_HASH,
                        ..Row::default()
                    },
                    true,
                )?;
            }
            if hash.length != self.bindings.router.wrapping_add(1) {
                self.write(
                    Op::RouterId,
                    &Row::id(self.bindings.router.wrapping_add(1)),
                    true,
                )?;
            }
        }
        Ok(())
    }
    fn hash(&self, table: u32) -> Result<Row> {
        let mut rows = self.api.call(Op::GetHash, &Row::id(table), false)?;
        if rows.len() != 1 || rows[0].id != table {
            return Err("missing/invalid VPP flow-hash reply".into());
        }
        Ok(rows.remove(0))
    }
    pub fn preflight(&self, desired: &ForwardingState) -> Result<()> {
        for (&id, f) in &desired.routers {
            if id != self.bindings.router {
                return Err("VPP received another router".into());
            }
            for (&iface, &c) in &f.ingress {
                let expected = self
                    .catalog
                    .interfaces
                    .iter()
                    .find(|i| i.id == iface)
                    .ok_or("unknown ingress")?;
                if expected.router != id || c != expected.context {
                    return Err("invalid ingress binding".into());
                }
            }
            for (&g, hops) in &f.groups {
                self.carrier(g)?;
                if hops.is_empty() || hops.len() > 255 {
                    return Err("VPP groups require 1..255 unit-weight hops".into());
                }
                let mut seen = BTreeSet::new();
                for h in hops.iter() {
                    if !self.bindings.interfaces.contains_key(&h.interface)
                        || *h != self.hop(h.interface)?
                        || !seen.insert(h.interface)
                    {
                        return Err("invalid/duplicate VPP nexthop".into());
                    }
                }
            }
            for (&host, e) in f.spray.iter().chain(f.pointing.iter()) {
                let h = self
                    .catalog
                    .hosts
                    .iter()
                    .find(|h| h.id == host)
                    .ok_or("unknown host")?;
                if e.prefix != h.prefix {
                    return Err("host prefix changed".into());
                }
                match e.action {
                    Action::Group { id } if !f.groups.contains_key(&id) => {
                        return Err("missing group".into())
                    }
                    Action::Deliver { host: d, interface }
                        if d != host || h.router != id || interface != h.interface =>
                    {
                        return Err("invalid delivery".into())
                    }
                    _ => {}
                }
            }
        }
        Ok(())
    }
    fn ingress(&self, ingress: &BTreeMap<Id, Context>) -> Result<()> {
        let indices = self.indices()?;
        for (&id, b) in &self.bindings.interfaces {
            let idx = indices[&id];
            let want = ingress.get(&id).map(|&c| table(c)).unwrap_or(0);
            let have = self.bound_table(idx)?;
            if have != 0 && ![SPRAY_TABLE, POINT_TABLE].contains(&have) {
                return Err("foreign ingress table".into());
            }
            let addresses = self.api.call(Op::Addresses, &Row::id(idx), false)?;
            if addresses
                .iter()
                .any(|a| a.address != b.address || a.length != b.prefix_length as u32)
            {
                return Err("foreign interface address".into());
            }
            if have != want {
                for a in &addresses {
                    self.write(Op::Address, a, false)?;
                }
                self.write(
                    Op::Bind,
                    &Row {
                        id: idx,
                        address: want,
                        ..Row::default()
                    },
                    true,
                )?;
            }
            if want != 0 && (have != want || addresses.is_empty()) {
                self.write(
                    Op::Address,
                    &Row {
                        id: idx,
                        address: b.address,
                        length: b.prefix_length as u32,
                        ..Row::default()
                    },
                    true,
                )?;
            }
        }
        Ok(())
    }
    pub fn guards_match(&self, desired: &ForwardingState) -> Result<bool> {
        let present = self.tables()?;
        if desired.routers.is_empty() {
            return Ok(present.is_empty());
        }
        if present.len() != 3 {
            return Ok(false);
        }
        for t in TABLES {
            let hash = self.hash(t)?;
            if hash.address != FLOW_HASH || hash.length != self.bindings.router.wrapping_add(1) {
                return Ok(false);
            }
        }
        let indices = self.indices()?;
        for &id in desired.routers[&self.bindings.router].ingress.keys() {
            let b = &self.bindings.interfaces[&id];
            let a = self
                .api
                .call(Op::Addresses, &Row::id(indices[&id]), false)?;
            if a.len() != 1 || a[0].address != b.address || a[0].length != b.prefix_length as u32 {
                return Ok(false);
            }
        }
        Ok(true)
    }
    pub fn reconcile(&mut self, desired: &ForwardingState) -> Result<u64> {
        self.preflight(desired)?;
        let before = self.writes();
        let actual = self.read()?;
        if !desired.routers.is_empty() {
            self.ensure_tables()?;
        }
        ReconcilePlan::between(&actual, desired).apply(self)?;
        if let Some(f) = desired.routers.get(&self.bindings.router) {
            self.ingress(&f.ingress)?;
        }
        if self.read()? != *desired || !self.guards_match(desired)? {
            return Err("VPP readback differs after reconciliation".into());
        }
        Ok(self.writes() - before)
    }
}

impl<A: Api> ForwardingBackend for VppBackend<A> {
    type Error = String;
    fn read(&self) -> Result<ForwardingState> {
        let tables = self.tables()?;
        if tables.is_empty() {
            return Ok(ForwardingState::default());
        }
        let indices = self.indices()?;
        let reverse: BTreeMap<_, _> = indices.iter().map(|(&i, &n)| (n, i)).collect();
        let attached_export = self
            .api
            .call(Op::Sources, &Row::default(), false)?
            .into_iter()
            .find(|r| r.name().ok() == Some("attached_export"))
            .ok_or("VPP attached-export source is unavailable")?
            .id;
        let mut fib = RouterFib::default();
        for (&id, &idx) in &indices {
            let t = self.bound_table(idx)?;
            if t != 0 {
                fib.ingress.insert(id, context(t)?);
            }
        }
        for &t in &tables {
            for r in self.routes(t)? {
                let p = prefix(&r)?;
                let hops = r.hops()?;
                // VPP creates these built-in drop entries in every IPv4 table.
                if hops.len() == 1
                    && hops[0].kind == 2
                    && [
                        (0, 0),
                        (0, 32),
                        (0xe0000000, 4),
                        (0xf0000000, 4),
                        (u32::MAX, 32),
                    ]
                    .contains(&(p.network, p.length))
                {
                    continue;
                }
                if t == GROUP_TABLE {
                    let (&g, _) = self
                        .carriers
                        .iter()
                        .find(|(_, &a)| a == p.network && p.length == 32)
                        .ok_or("foreign carrier route")?;
                    let mut members = vec![];
                    for h in hops {
                        let iface = *reverse.get(&h.index).ok_or("unbound nexthop interface")?;
                        let gateway = self.bindings.interfaces[&iface]
                            .gateway
                            .ok_or("group uses host interface")?;
                        if *h != Path::normal(h.index, gateway) {
                            return Err(format!("unsupported observed VPP nexthop {h:?}, expected gateway {gateway}"));
                        }
                        members.push(self.hop(iface)?);
                    }
                    members.sort();
                    if members.is_empty() || members.windows(2).any(|h| h[0] == h[1]) {
                        return Err("invalid observed group".into());
                    }
                    fib.groups.insert(g, members.into());
                    continue;
                }
                // Local interface addresses and fabric connected prefixes are plumbing.
                if self.bindings.interfaces.iter().any(|(&id, b)| {
                    // A cross-table attached host route imports its interface's
                    // local/drop routes into the other forwarding context too.
                    if b.gateway.is_some() && fib.ingress.get(&id).map(|&c| table(c)) != Some(t) {
                        return false;
                    }
                    let net = b.address
                        & u32::MAX
                            .checked_shl(32 - b.prefix_length as u32)
                            .unwrap_or(0);
                    let local = p.network == b.address
                        && p.length == 32
                        && hops.len() == 1
                        && hops[0].kind == 1;
                    let fabric = b.gateway.is_some()
                        && p == (Prefix {
                            network: net,
                            length: b.prefix_length,
                        })
                        && hops == [Path::normal(indices[&id], 0)];
                    let peer = b.prefix_length == 31
                        && p.network == b.address ^ 1
                        && p.length == 32
                        && hops == [Path::normal(indices[&id], b.address ^ 1)];
                    let subnet_drop = b.prefix_length <= 30
                        && p.length == 32
                        && (p.network == net || p.network == (net | (u32::MAX >> b.prefix_length)))
                        && hops.len() == 1
                        && hops[0].kind == 2;
                    // ARP creates attached /32 neighbour routes after traffic.
                    let host_neighbor = b.gateway.is_none()
                        && p.length == 32
                        && (Prefix {
                            network: net,
                            length: b.prefix_length,
                        })
                        .contains(p.network)
                        && hops == [Path::normal(indices[&id], p.network)];
                    // Imported neighbour DPOs are encoded as opaque special paths.
                    // Require the observed VPP source as well as our host subnet.
                    let imported_neighbor = b.gateway.is_none()
                        && p.length == 32
                        && r.source as u32 == attached_export
                        && fib.ingress.get(&id).map(|&c| table(c)) != Some(t)
                        && (Prefix {
                            network: net,
                            length: b.prefix_length,
                        })
                        .contains(p.network)
                        && hops == [Path::normal(u32::MAX, 0)];
                    local || fabric || peer || subnet_drop || host_neighbor || imported_neighbor
                }) {
                    continue;
                }
                let host = self
                    .catalog
                    .hosts
                    .iter()
                    .find(|h| h.prefix == p)
                    .ok_or_else(|| {
                        format!(
                            "foreign VPP route {}/{}, table {t}: {hops:?}",
                            p.network, p.length
                        )
                    })?;
                if hops.len() != 1 {
                    return Err("destination must reference one logical action".into());
                }
                let h = hops[0];
                let action = if h.kind == 5 {
                    Action::Unreachable
                } else if h.kind == 0
                    && h.index == u32::MAX
                    && h.table == GROUP_TABLE
                    && h.flags == 0
                    && h.weight == 1
                {
                    let (&id, _) = self
                        .carriers
                        .iter()
                        .find(|(_, &a)| a == h.address)
                        .ok_or("unknown carrier reference")?;
                    Action::Group { id }
                } else if host.router == self.bindings.router
                    && h == Path::normal(indices[&host.interface], 0)
                {
                    Action::Deliver {
                        host: host.id,
                        interface: host.interface,
                    }
                } else {
                    return Err(format!(
                        "unsupported observed destination route {p:?} in table {t}: {h:?}"
                    ));
                };
                fib.table_mut(context(t)?)
                    .insert(host.id, Entry { prefix: p, action });
            }
        }
        Ok(ForwardingState {
            routers: [(self.bindings.router, fib.into())].into(),
        })
    }
    fn apply(&mut self, operation: &ForwardingOperation) -> Result<()> {
        use ForwardingOperation::*;
        let router = match operation {
            EnsureRouter { router }
            | DeleteRouter { router }
            | SetIngress { router, .. }
            | PutGroup { router, .. }
            | DeleteGroup { router, .. }
            | PutEntry { router, .. }
            | DeleteEntry { router, .. } => *router,
        };
        if router != self.bindings.router {
            return Err("operation addresses another router".into());
        }
        match operation {
            EnsureRouter { .. } => self.ensure_tables(),
            SetIngress { ingress, .. } => self.ingress(ingress),
            PutGroup { id, hops, .. } => {
                let indices = self.indices()?;
                let paths = hops
                    .iter()
                    .map(|h| {
                        if *h != self.hop(h.interface)? {
                            return Err("invalid group hop".into());
                        }
                        Ok(Path::normal(
                            *indices.get(&h.interface).ok_or("unbound interface")?,
                            self.bindings.interfaces[&h.interface]
                                .gateway
                                .ok_or("non-fabric hop")?,
                        ))
                    })
                    .collect::<Result<Vec<_>>>()?;
                self.write(
                    Op::Route,
                    &Row::route(GROUP_TABLE, self.carrier(*id)?, 32, &paths)?,
                    true,
                )
            }
            DeleteGroup { id, .. } => {
                let carrier = self.carrier(*id)?;
                for t in [SPRAY_TABLE, POINT_TABLE] {
                    for r in self.routes(t)? {
                        if r.hops()?.iter().any(|h| {
                            h.kind == 0
                                && h.index == u32::MAX
                                && h.table == GROUP_TABLE
                                && h.flags == 0
                                && h.weight == 1
                                && h.address == carrier
                        }) {
                            return Err("group still referenced".into());
                        }
                    }
                }
                self.write(
                    Op::Route,
                    &Row {
                        id: GROUP_TABLE,
                        address: carrier,
                        length: 32,
                        ..Row::default()
                    },
                    false,
                )
            }
            PutEntry {
                context,
                host,
                entry,
                ..
            } => {
                let attached = self
                    .catalog
                    .hosts
                    .iter()
                    .find(|h| h.id == *host)
                    .ok_or("unknown host")?;
                if entry.prefix != attached.prefix {
                    return Err("host prefix changed".into());
                }
                let path = match entry.action {
                    Action::Group { id } => {
                        let carrier = self.carrier(id)?;
                        let exists = self.routes(GROUP_TABLE)?.iter().any(|r| {
                            prefix(r).is_ok_and(|p| p.network == carrier && p.length == 32)
                                && r.hops().is_ok_and(|hops| {
                                    !hops.is_empty() && hops.iter().all(|h| h.kind == 0)
                                })
                        });
                        if !exists {
                            return Err("entry references missing group".into());
                        }
                        Path {
                            table: GROUP_TABLE,
                            // The isolated table contains only owned /32 carriers
                            // and VPP's built-in drops. No hidden resolve-via-host
                            // flag: VPP 26.02 omits that flag from route dumps.
                            ..Path::normal(u32::MAX, carrier)
                        }
                    }
                    Action::Deliver {
                        host: destination,
                        interface,
                    } => {
                        if destination != *host
                            || attached.router != router
                            || attached.interface != interface
                        {
                            return Err("invalid delivery".into());
                        }
                        Path::normal(
                            *self.indices()?.get(&interface).ok_or("unbound delivery")?,
                            0,
                        )
                    }
                    Action::Unreachable => Path {
                        kind: 5,
                        ..Path::normal(u32::MAX, 0)
                    },
                };
                self.write(
                    Op::Route,
                    &Row::route(
                        table(*context),
                        entry.prefix.network,
                        entry.prefix.length,
                        &[path],
                    )?,
                    true,
                )
            }
            DeleteEntry { context, host, .. } => {
                let h = self
                    .catalog
                    .hosts
                    .iter()
                    .find(|h| h.id == *host)
                    .ok_or("unknown host")?;
                self.write(
                    Op::Route,
                    &Row {
                        id: table(*context),
                        address: h.prefix.network,
                        length: h.prefix.length as u32,
                        ..Row::default()
                    },
                    false,
                )
            }
            DeleteRouter { .. } => {
                let present = self.tables()?;
                // Only remove validated owned routes, never flush an arbitrary table.
                self.read()?;
                // Remove cross-table attached routes before withdrawing their
                // source interface addresses, so VPP withdraws neighbour imports.
                for t in [POINT_TABLE, SPRAY_TABLE, GROUP_TABLE] {
                    if present.contains(&t) {
                        for r in self.routes(t)? {
                            let p = prefix(&r)?;
                            if self.catalog.hosts.iter().any(|h| h.prefix == p)
                                || (t == GROUP_TABLE
                                    && self
                                        .carriers
                                        .values()
                                        .any(|&a| a == p.network && p.length == 32))
                            {
                                self.write(Op::Route, &r, false)?;
                            }
                        }
                    }
                }
                self.ingress(&BTreeMap::new())?;
                for t in [POINT_TABLE, SPRAY_TABLE, GROUP_TABLE] {
                    if present.contains(&t) {
                        self.write(Op::Table, &Row::named(t, &self.name(t))?, false)?;
                    }
                }
                Ok(())
            }
        }
    }
}
