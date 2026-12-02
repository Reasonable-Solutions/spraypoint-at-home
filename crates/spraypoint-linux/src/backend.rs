use crate::{netlink::*, *};
use std::collections::{BTreeMap, BTreeSet};

fn table(context: Context) -> u32 {
    match context {
        Context::Spray => SPRAY_TABLE,
        Context::Pointing => POINT_TABLE,
    }
}
fn context(id: u32) -> Result<Context> {
    match id {
        SPRAY_TABLE => Ok(Context::Spray),
        POINT_TABLE => Ok(Context::Pointing),
        _ => Err("unmanaged routing table".into()),
    }
}
fn route_table(b: &[u8]) -> Result<u32> {
    let a = attrs(&b[12..])?;
    Ok(if a.contains_key(&15) {
        field(&a, 15)?
    } else {
        b[4] as u32
    })
}
fn group_id(id: u64) -> Result<u32> {
    if id >= ID_LIMIT {
        return Err("logical group ID exceeds reserved Linux range".into());
    }
    Ok(GROUP_BASE + id as u32)
}
fn header(family: u8, len: usize) -> Vec<u8> {
    let mut b = vec![0; len];
    b[0] = family;
    b
}
fn route(context: Context, prefix: Prefix, kind: u8, scope: u8) -> Vec<u8> {
    let mut b = header(2, 12);
    b[1] = prefix.length;
    b[5] = PROTOCOL;
    b[6] = scope;
    b[7] = kind;
    number(&mut b, 15, table(context));
    if prefix.length != 0 {
        attr(&mut b, 1, &prefix.network.to_be_bytes());
    }
    b
}
fn guard(context: Context) -> Vec<u8> {
    route(
        context,
        Prefix {
            network: 0,
            length: 0,
        },
        7,
        0,
    )
}
fn is_guard(b: &[u8]) -> bool {
    b.len() >= 12
        && b[1..4] == [0; 3]
        && b[6] == 0
        && b[7] == 7
        && attrs(&b[12..]).is_ok_and(|a| {
            a.keys().all(|k| [6, 12, 15].contains(k)) && a.get(&6).is_none_or(|v| u32n(v) == Ok(0))
        })
}
fn parse_rule_with(bindings: &Bindings, b: &[u8]) -> Result<(Id, Context)> {
    let a = attrs(&b[12..])?;
    let name = a.get(&3).ok_or("managed rule lacks iif")?;
    let (ordinal, (&id, _)) = bindings
        .interfaces
        .iter()
        .enumerate()
        .find(|(_, (_, binding))| {
            name.strip_suffix(&[0]).unwrap_or(name) == binding.name.as_bytes()
        })
        .ok_or("managed rule references unbound interface")?;
    if field(&a, 6)? != RULE_BASE + ordinal as u32
        || b[7] != 1
        || b[1..4] != [0; 3]
        || a.keys().any(|k| ![3, 6, 13, 14, 15, 21].contains(k))
        // Linux dumps disabled suppressors explicitly as -1.
        || [13, 14]
            .iter()
            .any(|k| a.get(k).is_some_and(|v| u32n(v) != Ok(u32::MAX)))
    {
        return Err(format!("unsupported managed rule selector/action: {a:?}"));
    }
    Ok((id, context(route_table(b)?)?))
}
struct IngressDiff {
    delete: Vec<Vec<u8>>,
    create: Vec<(u32, String, Context)>,
}
fn plan_ingress_diff(
    bindings: &Bindings,
    existing: Vec<Vec<u8>>,
    ingress: &BTreeMap<Id, Context>,
) -> IngressDiff {
    let mut kept = BTreeSet::new();
    let mut delete = vec![];
    for b in existing {
        let keep = parse_rule_with(bindings, &b)
            .ok()
            .filter(|(id, c)| ingress.get(id) == Some(c))
            .is_some_and(|(id, _)| kept.insert(id));
        if !keep {
            delete.push(b);
        }
    }
    let mut create = vec![];
    for (ordinal, (&id, binding)) in bindings.interfaces.iter().enumerate() {
        if let Some(&c) = ingress.get(&id) {
            if !kept.contains(&id) {
                create.push((RULE_BASE + ordinal as u32, binding.name.clone(), c));
            }
        }
    }
    IngressDiff { delete, create }
}

// nexthop_compat_mode adds a redundant expanded view to routes using RTA_NH_ID.
// Verify this view against the actual nexthop objects instead of ignoring it.
// Single-member groups expand via RTA_OIF + RTA_GATEWAY (no weight field), whereas
// multipath groups expand via RTA_MULTIPATH with rtnh_hops = weight - 1 in 0..=254.
#[derive(Debug, PartialEq, Eq)]
enum CompatibilityView {
    Single(u32, Vec<u8>),
    Multipath(Vec<(u32, u32, Vec<u8>)>),
}
fn compatibility_hops(a: &BTreeMap<u16, Vec<u8>>) -> Result<Option<CompatibilityView>> {
    if let Some(multipath) = a.get(&9) {
        if a.contains_key(&4) || a.contains_key(&5) {
            return Err("ambiguous expanded nexthops".into());
        }
        let mut out = vec![];
        let mut b = multipath.as_slice();
        while !b.is_empty() {
            if b.len() < 8 {
                return Err("truncated expanded nexthop".into());
            }
            let len = u16::from_ne_bytes([b[0], b[1]]) as usize;
            if len < 8 || len.next_multiple_of(4) > b.len() || b[3] == 255 {
                return Err("invalid expanded nexthop length/weight".into());
            }
            let attributes = attrs(&b[8..len])?;
            if attributes.len() != 1 {
                return Err("unsupported expanded nexthop attributes".into());
            }
            out.push((
                u32n(&b[4..8])?,
                b[3] as u32 + 1,
                attributes
                    .get(&5)
                    .ok_or("expanded nexthop lacks gateway")?
                    .clone(),
            ));
            b = &b[len.next_multiple_of(4)..];
        }
        out.sort();
        Ok(Some(CompatibilityView::Multipath(out)))
    } else if let Some(gateway) = a.get(&5) {
        Ok(Some(CompatibilityView::Single(
            field(a, 4)?,
            gateway.clone(),
        )))
    } else {
        Ok(None)
    }
}

pub struct LinuxBackend {
    kernel: Kernel,
    bindings: Bindings,
    catalog: ForwardingCatalog,
    indices: BTreeMap<Id, u32>,
}
impl LinuxBackend {
    pub fn new(bindings: Bindings, design: RoutingInput) -> Result<Self> {
        bindings.validate(&design)?;
        let catalog = ForwardingCatalog::from_input(&design, bindings.router)?;
        Self::from_catalog(bindings, catalog)
    }
    pub fn from_catalog(bindings: Bindings, catalog: ForwardingCatalog) -> Result<Self> {
        bindings.validate_catalog(&catalog)?;
        let kernel = Kernel::new()?;
        let links = kernel.request(18, DUMP, header(0, 16))?;
        let mut names = BTreeMap::new();
        for b in links {
            let a = attrs(&b[16..])?;
            if let Some(name) = a.get(&3) {
                let name = String::from_utf8(name.strip_suffix(&[0]).unwrap_or(name).to_vec())
                    .map_err(|e| e.to_string())?;
                names.insert(name, u32n(&b[4..8])?);
            }
        }
        let indices = bindings
            .interfaces
            .iter()
            .map(|(&id, b)| {
                names
                    .get(&b.name)
                    .copied()
                    .map(|index| (id, index))
                    .ok_or_else(|| format!("missing interface {}", b.name))
            })
            .collect::<Result<_>>()?;
        let out = Self {
            kernel,
            bindings,
            catalog,
            indices,
        };
        // Refuse foreign objects in every reserved resource range before any write.
        out.routes()?;
        out.rules()?;
        out.nexthops()?;
        Ok(out)
    }
    pub fn writes(&self) -> u64 {
        self.kernel.writes.get()
    }
    pub fn interface_counters(&self) -> Result<BTreeMap<Id, InterfaceByteCounters>> {
        let links = self.kernel.request(18, DUMP, header(0, 16))?;
        let mut by_index = BTreeMap::new();
        for b in links {
            if b.len() < 16 {
                return Err("truncated link message".into());
            }
            let index = u32n(&b[4..8])?;
            let a = attrs(&b[16..])?;
            if let Some(stats) = a.get(&23) {
                if stats.len() < 32 {
                    return Err("truncated IFLA_STATS64".into());
                }
                let rx_bytes = u64::from_ne_bytes(stats[16..24].try_into().unwrap());
                let tx_bytes = u64::from_ne_bytes(stats[24..32].try_into().unwrap());
                by_index.insert(index, InterfaceByteCounters { rx_bytes, tx_bytes });
            }
        }
        self.indices
            .iter()
            .map(|(&id, &idx)| {
                by_index
                    .get(&idx)
                    .copied()
                    .map(|c| (id, c))
                    .ok_or_else(|| format!("missing IFLA_STATS64 for interface {id}"))
            })
            .collect()
    }
    pub fn extend_catalog(&mut self, catalog: &ForwardingCatalog) -> Result<()> {
        let mut next = self.catalog.clone();
        next.extend(catalog)?;
        self.bindings.validate_catalog(&next)?;
        self.catalog = next;
        Ok(())
    }
    pub fn preflight(&self, desired: &ForwardingState) -> Result<()> {
        for (&router, f) in &desired.routers {
            if router != self.bindings.router {
                return Err("backend received a different router".into());
            }
            for (&id, hops) in &f.groups {
                group_id(id)?;
                if hops.is_empty() {
                    return Err("empty nexthop group".into());
                }
                for h in hops {
                    if !(1..=255).contains(&h.weight) {
                        return Err("Linux NHA_GROUP supports weights in 1..=255".into());
                    }
                    self.expected_hop(h.interface).and_then(|mut expected| {
                        expected.weight = h.weight;
                        if *h == expected {
                            Ok(())
                        } else {
                            Err("nexthop does not match physical binding".into())
                        }
                    })?;
                }
            }
            for &id in f.ingress.keys() {
                if !self.bindings.interfaces.contains_key(&id) {
                    return Err("unbound ingress interface".into());
                }
            }
        }
        self.routes()?;
        self.rules()?;
        self.nexthops()?;
        Ok(())
    }
    pub fn reconcile(&mut self, desired: &ForwardingState) -> Result<u64> {
        self.preflight(desired)?;
        let before = self.writes();
        if desired.routers.contains_key(&self.bindings.router) {
            self.ensure_guards()?;
        }
        let actual = self.read()?;
        ReconcilePlan::for_router(&actual, desired, self.bindings.router).apply(self)?;
        self.collect_leaves()?;
        if self.read()? != *desired || !self.guards_match(desired)? {
            return Err("kernel read-back differs from desired state; re-read and retry".into());
        }
        Ok(self.writes() - before)
    }
    pub fn guards_match(&self, desired: &ForwardingState) -> Result<bool> {
        let found: BTreeSet<_> = self
            .routes()?
            .iter()
            .filter(|b| is_guard(b))
            .map(|b| route_table(b))
            .collect::<Result<_>>()?;
        let want = if desired.routers.contains_key(&self.bindings.router) {
            [SPRAY_TABLE, POINT_TABLE].into()
        } else {
            BTreeSet::new()
        };
        Ok(found == want)
    }
    fn routes(&self) -> Result<Vec<Vec<u8>>> {
        let mut owned = vec![];
        for b in self.kernel.request(26, DUMP, header(2, 12))? {
            if b.len() < 12 {
                return Err("truncated route".into());
            }
            if [SPRAY_TABLE, POINT_TABLE].contains(&route_table(&b)?) {
                if b[5] != PROTOCOL {
                    return Err("foreign route in reserved table".into());
                }
                owned.push(b);
            }
        }
        Ok(owned)
    }
    fn rules(&self) -> Result<Vec<Vec<u8>>> {
        let mut owned = vec![];
        for b in self.kernel.request(34, DUMP, header(2, 12))? {
            if b.len() < 12 {
                return Err("truncated rule".into());
            }
            let a = attrs(&b[12..])?;
            let priority = a.get(&6).map(|v| u32n(v)).transpose()?.unwrap_or(0);
            let t = a
                .get(&15)
                .map(|v| u32n(v))
                .transpose()?
                .unwrap_or(b[4] as u32);
            if (RULE_BASE..RULE_END).contains(&priority) || [SPRAY_TABLE, POINT_TABLE].contains(&t)
            {
                if a.get(&21).map(Vec::as_slice) != Some(&[PROTOCOL]) {
                    return Err("foreign rule in reserved range/table".into());
                }
                owned.push(b);
            }
        }
        Ok(owned)
    }
    fn nexthops(&self) -> Result<BTreeMap<u32, Vec<u8>>> {
        let mut owned = BTreeMap::new();
        for b in self.kernel.request(106, DUMP, header(0, 8))? {
            let id = field(&attrs(&b[8..])?, 1)?;
            if (LEAF_BASE..GROUP_BASE + ID_LIMIT as u32).contains(&id) {
                if b[2] != PROTOCOL {
                    return Err("foreign nexthop in reserved ID range".into());
                }
                owned.insert(id, b);
            }
        }
        Ok(owned)
    }
    fn expected_hop(&self, interface: Id) -> Result<Nexthop> {
        if !self.bindings.interfaces.contains_key(&interface) {
            return Err("nexthop belongs to another router".into());
        }
        self.catalog
            .nexthops
            .get(&interface)
            .cloned()
            .ok_or("nexthop is not a learned fabric edge".into())
    }
    fn ensure_guards(&self) -> Result<()> {
        let routes = self.routes()?;
        for c in [Context::Spray, Context::Pointing] {
            if !routes
                .iter()
                .any(|b| is_guard(b) && route_table(b) == Ok(table(c)))
            {
                self.kernel.request(24, REPLACE, guard(c))?;
            }
        }
        Ok(())
    }
    fn leaf(&self, interface: Id) -> Result<Vec<u8>> {
        let binding = self
            .bindings
            .interfaces
            .get(&interface)
            .ok_or("missing leaf binding")?;
        let mut b = header(2, 8);
        b[2] = PROTOCOL;
        number(&mut b, 1, LEAF_BASE + interface);
        number(&mut b, 5, self.indices[&interface]);
        attr(
            &mut b,
            6,
            &binding
                .gateway
                .ok_or("missing fabric gateway")?
                .to_be_bytes(),
        );
        Ok(b)
    }
    fn put_group(&self, id: u64, hops: &[Nexthop]) -> Result<()> {
        let existing = self.nexthops()?;
        let mut members = vec![];
        for h in hops {
            let leaf = self.leaf(h.interface)?;
            // nh_scope/flags are kernel-owned (e.g. linkdown). Compare attributes.
            let present = existing
                .get(&(LEAF_BASE + h.interface))
                .map(|b| attrs(&b[8..]))
                .transpose()?;
            if present != Some(attrs(&leaf[8..])?) {
                self.kernel.request(104, REPLACE, leaf)?;
            }
            let w = u8::try_from(h.weight.checked_sub(1).ok_or("zero nexthop weight")?)
                .map_err(|_| "Linux NHA_GROUP supports weights in 1..=255")?;
            members.extend_from_slice(&(LEAF_BASE + h.interface).to_ne_bytes());
            members.extend_from_slice(&[w, 0, 0, 0]); // weight minus one, reserved bytes
        }
        let mut b = header(0, 8);
        b[2] = PROTOCOL;
        number(&mut b, 1, group_id(id)?);
        attr(&mut b, 2, &members);
        self.kernel.request(104, REPLACE, b)?;
        Ok(())
    }
    fn delete_nh(&self, id: u32) -> Result<()> {
        let mut b = header(0, 8);
        number(&mut b, 1, id);
        self.kernel.request(105, DELETE, b)?;
        Ok(())
    }
    fn collect_leaves(&self) -> Result<()> {
        let nhs = self.nexthops()?;
        let mut referenced = BTreeSet::new();
        for b in nhs.values() {
            if let Some(members) = attrs(&b[8..])?.get(&2) {
                if members.len() % 8 != 0 {
                    return Err("malformed group members".into());
                }
                for m in members.as_chunks::<8>().0 {
                    referenced.insert(u32n(&m[..4])?);
                }
            }
        }
        for &id in nhs
            .keys()
            .filter(|&&id| id < GROUP_BASE && !referenced.contains(&id))
        {
            self.delete_nh(id)?;
        }
        Ok(())
    }
    fn parse_rule(&self, b: &[u8]) -> Result<(Id, Context)> {
        parse_rule_with(&self.bindings, b)
    }
    fn set_ingress(&self, ingress: &BTreeMap<Id, Context>) -> Result<()> {
        let diff = plan_ingress_diff(&self.bindings, self.rules()?, ingress);
        for b in diff.delete {
            self.kernel.request(33, DELETE, b)?;
        }
        for (priority, iface_name, c) in diff.create {
            let mut b = header(2, 12);
            b[7] = 1;
            number(&mut b, 6, priority);
            number(&mut b, 15, table(c));
            let mut name = iface_name.into_bytes();
            name.push(0);
            attr(&mut b, 3, &name);
            attr(&mut b, 21, &[PROTOCOL]);
            self.kernel.request(32, CREATE, b)?;
        }
        Ok(())
    }
    fn put_entry(&self, c: Context, entry: &Entry) -> Result<()> {
        let mut b = match entry.action {
            Action::Unreachable => route(c, entry.prefix, 7, 0),
            Action::Deliver { interface, .. } => {
                let mut b = route(c, entry.prefix, 1, 253);
                number(
                    &mut b,
                    4,
                    *self
                        .indices
                        .get(&interface)
                        .ok_or("missing delivery interface")?,
                );
                b
            }
            Action::Group { id } => {
                let mut b = route(c, entry.prefix, 1, 0);
                number(&mut b, 30, group_id(id)?);
                b
            }
        };
        // Explicit metric avoids matching any unexpected parallel route alias.
        number(&mut b, 6, 0);
        self.kernel.request(24, REPLACE, b)?;
        Ok(())
    }
    fn delete_route(&self, observed: &[u8]) -> Result<()> {
        // A dump may contain both NH_ID and its expanded compatibility view;
        // replaying both is not a valid request. Delete by exact route key.
        let mut b = observed[..12].to_vec();
        b[8..12].fill(0);
        for (kind, value) in attrs(&observed[12..])? {
            if [1, 2, 6, 15].contains(&kind) {
                attr(&mut b, kind, &value);
            }
        }
        self.kernel.request(25, DELETE, b)?;
        Ok(())
    }
}

impl ForwardingBackend for LinuxBackend {
    type Error = String;
    fn read(&self) -> Result<ForwardingState> {
        let routes = self.routes()?;
        let rules = self.rules()?;
        let nhs = self.nexthops()?;
        let mut fib = RouterFib::default();
        let reverse: BTreeMap<_, _> = self.indices.iter().map(|(&id, &idx)| (idx, id)).collect();
        for (&id, b) in nhs.iter().filter(|(&id, _)| id >= GROUP_BASE) {
            let a = attrs(&b[8..])?;
            let members = a.get(&2).ok_or("reserved group ID is not a group")?;
            if members.is_empty() || members.len() % 8 != 0 {
                return Err("invalid group size".into());
            }
            if a.get(&3).is_some_and(|kind| kind != &[0, 0]) {
                return Err("unsupported kernel group type".into());
            }
            let mut hops = vec![];
            for m in members.as_chunks::<8>().0 {
                if m[5..] != [0; 3] || m[4] == 255 {
                    return Err("unsupported kernel group weight".into());
                }
                let leaf_id = u32n(&m[..4])?;
                let leaf = nhs
                    .get(&leaf_id)
                    .ok_or("group references missing/foreign nexthop")?;
                let la = attrs(&leaf[8..])?;
                let iface = *reverse
                    .get(&field(&la, 5)?)
                    .ok_or("group points to unbound interface")?;
                if leaf_id != LEAF_BASE + iface
                    || la.get(&6).map(Vec::as_slice)
                        != self.bindings.interfaces[&iface]
                            .gateway
                            .map(u32::to_be_bytes)
                            .as_ref()
                            .map(|v| v.as_slice())
                {
                    return Err("kernel nexthop differs from interface/gateway binding".into());
                }
                let mut hop = self.expected_hop(iface)?;
                hop.weight = m[4] as u32 + 1;
                hops.push(hop);
            }
            hops.sort();
            fib.groups.insert((id - GROUP_BASE) as u64, hops.into());
        }
        for b in &rules {
            let (id, c) = self.parse_rule(b)?;
            if fib.ingress.insert(id, c).is_some() {
                return Err("duplicate ingress rule".into());
            }
        }
        for b in &routes {
            if is_guard(b) {
                continue;
            }
            let a = attrs(&b[12..])?;
            if b[2] != 0
                || b[3] != 0
                || a.keys().any(|k| ![1, 4, 5, 6, 9, 12, 15, 30].contains(k))
                || a.get(&6).map(|v| u32n(v)).transpose()?.unwrap_or(0) != 0
            {
                return Err(format!(
                    "unsupported managed route attributes: header={:?}, attrs={a:?}",
                    &b[..12]
                ));
            }
            let network = u32::from_be_bytes(
                a.get(&1)
                    .ok_or("managed route missing prefix")?
                    .as_slice()
                    .try_into()
                    .map_err(|_| "invalid IPv4 destination")?,
            );
            let prefix = Prefix {
                network,
                length: b[1],
            };
            let host = self
                .catalog
                .hosts
                .iter()
                .find(|h| h.prefix == prefix)
                .ok_or("managed route has unknown host prefix")?;
            let action = match b[7] {
                7 => Action::Unreachable,
                1 if a.contains_key(&30) => {
                    let id = field(&a, 30)?;
                    if !(GROUP_BASE..GROUP_BASE + ID_LIMIT as u32).contains(&id) {
                        return Err("route references foreign group".into());
                    }
                    let logical = (id - GROUP_BASE) as u64;
                    if let Some(expanded) = compatibility_hops(&a)? {
                        let group = fib
                            .groups
                            .get(&logical)
                            .ok_or("route references absent group")?;
                        match expanded {
                            CompatibilityView::Single(oif, gw) => {
                                if group.len() != 1
                                    || self.indices[&group[0].interface] != oif
                                    || self.bindings.interfaces[&group[0].interface]
                                        .gateway
                                        .unwrap()
                                        .to_be_bytes()
                                        .as_slice()
                                        != gw.as_slice()
                                {
                                    return Err(
                                        "expanded single-hop route differs from shared nexthop group"
                                            .into(),
                                    );
                                }
                            }
                            CompatibilityView::Multipath(actual) => {
                                let mut expected: Vec<_> = group
                                    .iter()
                                    .map(|h| {
                                        (
                                            self.indices[&h.interface],
                                            h.weight,
                                            self.bindings.interfaces[&h.interface]
                                                .gateway
                                                .unwrap()
                                                .to_be_bytes()
                                                .to_vec(),
                                        )
                                    })
                                    .collect();
                                expected.sort();
                                if actual != expected {
                                    return Err(
                                        "expanded route differs from shared nexthop group".into()
                                    );
                                }
                            }
                        }
                    }
                    Action::Group { id: logical }
                }
                1 => {
                    if a.contains_key(&5) || a.contains_key(&9) {
                        return Err("non-group managed route contains gateways".into());
                    }
                    let interface = *reverse
                        .get(&field(&a, 4)?)
                        .ok_or("unbound delivery interface")?;
                    if interface != host.interface || host.router != self.bindings.router {
                        return Err("invalid delivery route".into());
                    }
                    Action::Deliver {
                        host: host.id,
                        interface,
                    }
                }
                _ => return Err("unsupported managed route type".into()),
            };
            if fib
                .table_mut(context(route_table(b)?)?)
                .insert(host.id, Entry { prefix, action })
                .is_some()
            {
                return Err("duplicate managed route".into());
            }
        }
        let exists = !routes.is_empty() || !rules.is_empty() || !fib.groups.is_empty();
        Ok(ForwardingState {
            routers: if exists {
                [(self.bindings.router, fib.into())].into()
            } else {
                BTreeMap::new()
            },
        })
    }
    fn apply(&mut self, op: &ForwardingOperation) -> Result<()> {
        use ForwardingOperation::*;
        let router = match op {
            EnsureRouter { router }
            | SetIngress { router, .. }
            | PutGroup { router, .. }
            | PutEntry { router, .. }
            | DeleteEntry { router, .. }
            | DeleteGroup { router, .. }
            | DeleteRouter { router } => *router,
        };
        if router != self.bindings.router {
            return Err("operation targets another router".into());
        }
        match op {
            EnsureRouter { .. } => self.ensure_guards(),
            SetIngress { ingress, .. } => self.set_ingress(ingress),
            PutGroup { id, hops, .. } => self.put_group(*id, hops),
            PutEntry { context, entry, .. } => self.put_entry(*context, entry),
            DeleteEntry { context, host, .. } => {
                let prefix = self
                    .catalog
                    .hosts
                    .iter()
                    .find(|h| h.id == *host)
                    .ok_or("unknown route host")?
                    .prefix;
                for b in self.routes()? {
                    let a = attrs(&b[12..])?;
                    if route_table(&b)? == table(*context)
                        && b[1] == prefix.length
                        && a.get(&1).map(Vec::as_slice)
                            == Some(prefix.network.to_be_bytes().as_slice())
                    {
                        self.delete_route(&b)?;
                    }
                }
                Ok(())
            }
            DeleteGroup { id, .. } => self.delete_nh(group_id(*id)?),
            DeleteRouter { .. } => {
                for b in self.routes()? {
                    self.delete_route(&b)?;
                }
                for b in self.rules()? {
                    self.kernel.request(33, DELETE, b)?;
                }
                let nhs = self.nexthops()?;
                for &id in nhs.keys().filter(|&&id| id >= GROUP_BASE) {
                    self.delete_nh(id)?;
                }
                self.collect_leaves()
            }
        }
    }
}

#[cfg(test)]
mod wire_tests {
    use super::*;

    #[test]
    fn guard_selectors_cannot_be_hidden_by_readback() {
        let original = guard(Context::Spray);
        assert!(is_guard(&original));
        for index in [1, 2, 3, 6, 7] {
            let mut b = original.clone();
            b[index] = 1;
            assert!(!is_guard(&b));
        }
        let mut b = original;
        number(&mut b, 6, 1);
        assert!(!is_guard(&b));
        assert!(!is_guard(&[]));
    }

    #[test]
    fn expanded_group_decoding_supports_wcmp_and_rejects_malformed_lengths_and_weights() {
        let gateway = vec![198, 18, 0, 1];
        let single = [(4, 17u32.to_ne_bytes().to_vec()), (5, gateway.clone())].into();
        assert_eq!(
            compatibility_hops(&single).unwrap(),
            Some(CompatibilityView::Single(17, gateway.clone()))
        );
        let mut hop = vec![16, 0, 0, 0];
        hop.extend(17u32.to_ne_bytes());
        attr(&mut hop, 5, &gateway);
        hop[..2].copy_from_slice(&16u16.to_ne_bytes());
        assert_eq!(
            compatibility_hops(&[(9, hop.clone())].into()).unwrap(),
            Some(CompatibilityView::Multipath(vec![(17, 1, gateway.clone())]))
        );
        for len in 1..hop.len() {
            assert!(compatibility_hops(&[(9, hop[..len].to_vec())].into()).is_err());
        }
        hop[3] = 7; // rtnh_hops = 7 -> weight = 8
        assert_eq!(
            compatibility_hops(&[(9, hop.clone())].into()).unwrap(),
            Some(CompatibilityView::Multipath(vec![(17, 8, gateway)]))
        );
        hop[3] = 255; // weight = 256 -> out of 1..=255 contract
        assert!(compatibility_hops(&[(9, hop)].into()).is_err());
    }

    #[test]
    fn ingress_diff_preserves_unchanged_rules_and_removes_duplicates() {
        let bindings = Bindings {
            router: 0,
            interfaces: [
                (
                    1,
                    InterfaceBinding {
                        name: "eth0".into(),
                        gateway: None,
                    },
                ),
                (
                    2,
                    InterfaceBinding {
                        name: "eth1".into(),
                        gateway: Some(0xc6120001),
                    },
                ),
                (
                    3,
                    InterfaceBinding {
                        name: "eth2".into(),
                        gateway: Some(0xc6120003),
                    },
                ),
            ]
            .into(),
        };
        let make_rule = |priority: u32, name: &str, c: Context| {
            let mut b = header(2, 12);
            b[7] = 1;
            number(&mut b, 6, priority);
            number(&mut b, 15, table(c));
            let mut n = name.as_bytes().to_vec();
            n.push(0);
            attr(&mut b, 3, &n);
            attr(&mut b, 21, &[PROTOCOL]);
            b
        };
        let r0 = make_rule(RULE_BASE, "eth0", Context::Spray);
        let r1 = make_rule(RULE_BASE + 1, "eth1", Context::Pointing);
        let r1_dup = r1.clone();
        let r2_stale = make_rule(RULE_BASE + 2, "eth2", Context::Pointing);
        let desired = [(1, Context::Spray), (2, Context::Pointing)].into();
        let diff = plan_ingress_diff(
            &bindings,
            vec![r0.clone(), r1.clone(), r1_dup, r2_stale.clone()],
            &desired,
        );
        assert_eq!(diff.delete, vec![r1.clone(), r2_stale]);
        assert!(diff.create.is_empty());

        let desired_add = [
            (1, Context::Spray),
            (2, Context::Pointing),
            (3, Context::Pointing),
        ]
        .into();
        let diff = plan_ingress_diff(&bindings, vec![r0, r1], &desired_add);
        assert!(diff.delete.is_empty());
        assert_eq!(
            diff.create,
            vec![(RULE_BASE + 2, "eth2".into(), Context::Pointing)]
        );
    }
}
