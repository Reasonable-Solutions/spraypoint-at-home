use crate::*;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum ForwardingOperation {
    EnsureRouter {
        router: Id,
    },
    SetIngress {
        router: Id,
        #[serde(deserialize_with = "deserialize_ingress")]
        ingress: BTreeMap<Id, Context>,
    },
    PutGroup {
        router: Id,
        id: u64,
        hops: SharedSlice<Nexthop>,
    },
    PutEntry {
        router: Id,
        context: Context,
        host: Id,
        entry: Entry,
    },
    DeleteEntry {
        router: Id,
        context: Context,
        host: Id,
    },
    DeleteGroup {
        router: Id,
        id: u64,
    },
    DeleteRouter {
        router: Id,
    },
}

// Internally tagged enums buffer fields before decoding the selected variant.
// JSON object keys remain strings in that buffer, without serde_json's usual
// numeric-map-key adapter. Accept those strings and native integer map keys.
fn deserialize_ingress<'de, D: serde::Deserializer<'de>>(
    deserializer: D,
) -> Result<BTreeMap<Id, Context>, D::Error> {
    use serde::de::{self, MapAccess, Visitor};
    use std::fmt;

    struct InterfaceId(Id);
    impl<'de> Deserialize<'de> for InterfaceId {
        fn deserialize<D: serde::Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
            struct IdVisitor;
            impl Visitor<'_> for IdVisitor {
                type Value = InterfaceId;
                fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                    f.write_str("an unsigned 32-bit interface ID or its decimal string")
                }
                fn visit_u64<E: de::Error>(self, value: u64) -> Result<Self::Value, E> {
                    Id::try_from(value).map(InterfaceId).map_err(E::custom)
                }
                fn visit_str<E: de::Error>(self, value: &str) -> Result<Self::Value, E> {
                    value.parse::<Id>().map(InterfaceId).map_err(E::custom)
                }
            }
            deserializer.deserialize_any(IdVisitor)
        }
    }

    struct IngressVisitor;
    impl<'de> Visitor<'de> for IngressVisitor {
        type Value = BTreeMap<Id, Context>;
        fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
            f.write_str("a map of interface IDs to ingress contexts")
        }
        fn visit_map<M: MapAccess<'de>>(self, mut map: M) -> Result<Self::Value, M::Error> {
            let mut ingress = BTreeMap::new();
            while let Some((InterfaceId(id), context)) = map.next_entry()? {
                ingress.insert(id, context);
            }
            Ok(ingress)
        }
    }
    deserializer.deserialize_map(IngressVisitor)
}
#[derive(Clone, Debug, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct ReconcilePlan {
    pub operations: Vec<ForwardingOperation>,
}
impl ReconcilePlan {
    pub fn between(actual: &ForwardingState, desired: &ForwardingState) -> Self {
        Self::selected(actual, desired, None)
    }
    /// Plans only one router, without cloning the rest of the fabric.
    pub fn for_router(actual: &ForwardingState, desired: &ForwardingState, router: Id) -> Self {
        Self::selected(actual, desired, Some(router))
    }
    fn selected(actual: &ForwardingState, desired: &ForwardingState, only: Option<Id>) -> Self {
        let mut operations = vec![];
        for (&router, want) in desired
            .routers
            .iter()
            .filter(|(&r, _)| only.is_none_or(|id| id == r))
        {
            let empty = Shared::<RouterFib>::default();
            let have = actual.routers.get(&router).unwrap_or(&empty);
            if !actual.routers.contains_key(&router) {
                operations.push(ForwardingOperation::EnsureRouter { router });
            }
            if want.ingress != have.ingress {
                operations.push(ForwardingOperation::SetIngress {
                    router,
                    ingress: want.ingress.clone(),
                });
            }
            for (&id, hops) in &want.groups {
                if have.groups.get(&id) != Some(hops) {
                    operations.push(ForwardingOperation::PutGroup {
                        router,
                        id,
                        hops: hops.clone(),
                    });
                }
            }
            for context in [Context::Spray, Context::Pointing] {
                for (&host, entry) in want.table(context) {
                    if have.table(context).get(&host) != Some(entry) {
                        operations.push(ForwardingOperation::PutEntry {
                            router,
                            context,
                            host,
                            entry: entry.clone(),
                        });
                    }
                }
                for &host in have.table(context).keys() {
                    if !want.table(context).contains_key(&host) {
                        operations.push(ForwardingOperation::DeleteEntry {
                            router,
                            context,
                            host,
                        });
                    }
                }
            }
            for &id in have.groups.keys() {
                if !want.groups.contains_key(&id) {
                    operations.push(ForwardingOperation::DeleteGroup { router, id });
                }
            }
        }
        for &router in actual
            .routers
            .keys()
            .filter(|&&r| only.is_none_or(|id| id == r))
        {
            if !desired.routers.contains_key(&router) {
                operations.push(ForwardingOperation::DeleteRouter { router });
            }
        }
        Self { operations }
    }
    pub fn apply<B: ForwardingBackend>(&self, backend: &mut B) -> Result<(), B::Error> {
        for op in &self.operations {
            backend.apply(op)?;
        }
        Ok(())
    }

    /// Partition this plan's operations by target `router` (preserving per-router operation order)
    /// so an orchestrator can push a single reverse-Kahn wave across switches concurrently.
    pub fn by_router(&self) -> BTreeMap<Id, Self> {
        let mut out: BTreeMap<Id, Vec<ForwardingOperation>> = BTreeMap::new();
        for op in &self.operations {
            let router = match op {
                ForwardingOperation::EnsureRouter { router }
                | ForwardingOperation::SetIngress { router, .. }
                | ForwardingOperation::PutGroup { router, .. }
                | ForwardingOperation::PutEntry { router, .. }
                | ForwardingOperation::DeleteEntry { router, .. }
                | ForwardingOperation::DeleteGroup { router, .. }
                | ForwardingOperation::DeleteRouter { router } => *router,
            };
            out.entry(router).or_default().push(op.clone());
        }
        out.into_iter()
            .map(|(r, operations)| (r, Self { operations }))
            .collect()
    }

    /// Plan a hitless `oFIB`-style reverse-Kahn wave schedule from `actual` to `desired`:
    /// - Wave 0: `EnsureRouter`, `SetIngress`, and safe `Context::Spray` pre-shrinking onto
    ///   `old ∩ new` surviving/non-draining neighbors that already hold live `Pointing` routes.
    /// - Waves `1..=R_max`: per-destination reverse-Kahn rank waves (`rank_new = 0, 1, ...`)
    ///   updating `Context::Pointing` from sinks outward without clobbering shared `GroupId`s,
    ///   preserving the global lexicographic Lyapunov rank (`mixedPoint_hasSinkRank`) at every
    ///   wave and every individual `ForwardingOperation` prefix.
    /// - Final wave: full `Context::Spray` convergence (opening newly restored links/routers),
    ///   canonical `GroupId` restoration, and `DeleteEntry` / `DeleteGroup` / `DeleteRouter`.
    pub fn staged_between(actual: &ForwardingState, desired: &ForwardingState) -> Vec<Self> {
        if actual == desired {
            return vec![];
        }
        if actual.routers.is_empty() {
            let plan = Self::between(actual, desired);
            return if plan.operations.is_empty() {
                vec![]
            } else {
                vec![plan]
            };
        }

        let mut sim = actual.clone();
        let mut next_scratch: BTreeMap<Id, u64> = BTreeMap::new();
        for &r in actual.routers.keys().chain(desired.routers.keys()) {
            let max_have = actual
                .routers
                .get(&r)
                .and_then(|f| f.groups.keys().next_back())
                .copied()
                .unwrap_or(0);
            let max_want = desired
                .routers
                .get(&r)
                .and_then(|f| f.groups.keys().next_back())
                .copied()
                .unwrap_or(0);
            next_scratch.insert(r, max_have.max(max_want).saturating_add(1_000_000));
        }

        let apply_and_push = |sim: &mut ForwardingState,
                              ops: &mut Vec<ForwardingOperation>,
                              op: ForwardingOperation| {
            sim.apply(&op)
                .expect("staged_between emitted invalid operation");
            ops.push(op);
        };

        let group_refs_excluding =
            |fib: &RouterFib, gid: u64, excl_ctx: Context, excl_host: Id| -> usize {
                let mut cnt = 0usize;
                for (&h, e) in &fib.spray {
                    if (Context::Spray != excl_ctx || h != excl_host)
                        && e.action == (Action::Group { id: gid })
                    {
                        cnt += 1;
                    }
                }
                for (&h, e) in &fib.pointing {
                    if (Context::Pointing != excl_ctx || h != excl_host)
                        && e.action == (Action::Group { id: gid })
                    {
                        cnt += 1;
                    }
                }
                cnt
            };

        #[allow(clippy::too_many_arguments)]
        let install_isolated =
            |sim: &mut ForwardingState,
             ops: &mut Vec<ForwardingOperation>,
             next_scratch: &mut BTreeMap<Id, u64>,
             router: Id,
             context: Context,
             host: Id,
             prefix: Prefix,
             want_action: Action,
             want_hops_opt: Option<SharedSlice<Nexthop>>| {
                let cur_entry = sim.routers[&router].table(context).get(&host).cloned();
                match want_action {
                    Action::Deliver { .. } | Action::Unreachable => {
                        let target = Entry {
                            prefix,
                            action: want_action,
                        };
                        if cur_entry.as_ref() != Some(&target) {
                            apply_and_push(
                                sim,
                                ops,
                                ForwardingOperation::PutEntry {
                                    router,
                                    context,
                                    host,
                                    entry: target,
                                },
                            );
                        }
                    }
                    Action::Group { id: want_gid } => {
                        let Some(want_hops) = want_hops_opt else {
                            return;
                        };
                        if let Some(ref ce) = cur_entry {
                            if ce.prefix == prefix {
                                if let Action::Group { id: cur_gid } = ce.action {
                                    if sim.routers[&router].groups.get(&cur_gid) == Some(&want_hops)
                                        && (cur_gid == want_gid
                                            || group_refs_excluding(
                                                &sim.routers[&router],
                                                want_gid,
                                                context,
                                                host,
                                            ) > 0)
                                    {
                                        return;
                                    }
                                }
                            }
                        }

                        let can_use_want_gid = match sim.routers[&router].groups.get(&want_gid) {
                            None => true,
                            Some(existing) if existing == &want_hops => true,
                            Some(_) => {
                                group_refs_excluding(&sim.routers[&router], want_gid, context, host)
                                    == 0
                            }
                        };
                        let chosen_gid = if can_use_want_gid {
                            if sim.routers[&router].groups.get(&want_gid) != Some(&want_hops) {
                                apply_and_push(
                                    sim,
                                    ops,
                                    ForwardingOperation::PutGroup {
                                        router,
                                        id: want_gid,
                                        hops: want_hops,
                                    },
                                );
                            }
                            want_gid
                        } else if let Some((&reuse_gid, _)) = sim.routers[&router]
                            .groups
                            .iter()
                            .find(|(_, h)| *h == &want_hops)
                        {
                            reuse_gid
                        } else {
                            let scratch = next_scratch.get_mut(&router).unwrap();
                            let tmp = *scratch;
                            *scratch = scratch.saturating_add(1);
                            apply_and_push(
                                sim,
                                ops,
                                ForwardingOperation::PutGroup {
                                    router,
                                    id: tmp,
                                    hops: want_hops,
                                },
                            );
                            tmp
                        };

                        let target_entry = Entry {
                            prefix,
                            action: Action::Group { id: chosen_gid },
                        };
                        if sim.routers[&router].table(context).get(&host) != Some(&target_entry) {
                            apply_and_push(
                                sim,
                                ops,
                                ForwardingOperation::PutEntry {
                                    router,
                                    context,
                                    host,
                                    entry: target_entry,
                                },
                            );
                        }
                    }
                }
            };

        let mut waves: Vec<Self> = Vec::new();

        // Wave 0: EnsureRouter, SetIngress, and safe Spray pre-shrinking (`old ∩ new` onto
        // neighbors that already hold active non-Unreachable Pointing routes in `actual`).
        let mut wave0 = Vec::new();
        for (&router, want) in &desired.routers {
            if !sim.routers.contains_key(&router) {
                apply_and_push(
                    &mut sim,
                    &mut wave0,
                    ForwardingOperation::EnsureRouter { router },
                );
            }
            if sim.routers[&router].ingress != want.ingress {
                apply_and_push(
                    &mut sim,
                    &mut wave0,
                    ForwardingOperation::SetIngress {
                        router,
                        ingress: want.ingress.clone(),
                    },
                );
            }
        }
        for (&router, want) in &desired.routers {
            let Some(old_fib) = actual.routers.get(&router) else {
                continue;
            };
            for (&host, want_entry) in &want.spray {
                match want_entry.action {
                    Action::Deliver { .. } | Action::Unreachable => {
                        install_isolated(
                            &mut sim,
                            &mut wave0,
                            &mut next_scratch,
                            router,
                            Context::Spray,
                            host,
                            want_entry.prefix,
                            want_entry.action.clone(),
                            None,
                        );
                    }
                    Action::Group { id: want_gid } => {
                        let Some(want_hops) = want.groups.get(&want_gid) else {
                            continue;
                        };
                        let Some(old_entry) = old_fib.spray.get(&host) else {
                            continue;
                        };
                        let Action::Group { id: old_gid } = old_entry.action else {
                            continue;
                        };
                        let Some(old_hops) = old_fib.groups.get(&old_gid) else {
                            continue;
                        };
                        let intersect: Vec<Nexthop> = want_hops
                            .iter()
                            .filter(|h| {
                                old_hops.iter().any(|oh| {
                                    oh.link == h.link
                                        && oh.interface == h.interface
                                        && oh.neighbor == h.neighbor
                                }) && actual
                                    .routers
                                    .get(&h.neighbor)
                                    .and_then(|nf| nf.pointing.get(&host))
                                    .is_some_and(|pe| pe.action != Action::Unreachable)
                            })
                            .cloned()
                            .collect();
                        if !intersect.is_empty() && intersect.as_slice() != old_hops.as_ref() {
                            let target_gid = if intersect.as_slice() == want_hops.as_ref() {
                                want_gid
                            } else {
                                let scratch = next_scratch.get_mut(&router).unwrap();
                                let tmp = *scratch;
                                *scratch = scratch.saturating_add(1);
                                tmp
                            };
                            install_isolated(
                                &mut sim,
                                &mut wave0,
                                &mut next_scratch,
                                router,
                                Context::Spray,
                                host,
                                want_entry.prefix,
                                Action::Group { id: target_gid },
                                Some(intersect.as_slice().into()),
                            );
                        }
                    }
                }
            }
        }
        if !wave0.is_empty() {
            waves.push(Self { operations: wave0 });
        }

        // Compute per-destination reverse-Kahn ranks of `desired` `Context::Pointing`.
        let all_hosts: BTreeSet<Id> = desired
            .routers
            .values()
            .flat_map(|f| f.pointing.keys().copied())
            .collect();
        let mut by_rank: BTreeMap<usize, Vec<(Id, Id)>> = BTreeMap::new();
        for host in all_hosts {
            let mut rank: BTreeMap<Id, usize> = BTreeMap::new();
            for (&r, want) in &desired.routers {
                if let Some(entry) = want.pointing.get(&host) {
                    if matches!(entry.action, Action::Deliver { .. } | Action::Unreachable) {
                        rank.insert(r, 0);
                    }
                }
            }
            loop {
                let mut newly_ranked: Vec<(Id, usize)> = Vec::new();
                for (&r, want) in &desired.routers {
                    if rank.contains_key(&r) {
                        continue;
                    }
                    let Some(entry) = want.pointing.get(&host) else {
                        continue;
                    };
                    if let Action::Group { id } = entry.action {
                        if let Some(hops) = want.groups.get(&id) {
                            let mut max_child = 0usize;
                            let mut all_ready = !hops.is_empty();
                            for h in hops.iter() {
                                if let Some(&cr) = rank.get(&h.neighbor) {
                                    max_child = max_child.max(cr);
                                } else {
                                    all_ready = false;
                                    break;
                                }
                            }
                            if all_ready {
                                newly_ranked.push((r, max_child + 1));
                            }
                        }
                    }
                }
                if newly_ranked.is_empty() {
                    break;
                }
                for (r, rk) in newly_ranked {
                    rank.insert(r, rk);
                }
            }
            let fallback = rank.values().copied().max().unwrap_or(0) + 1;
            for (&r, want) in &desired.routers {
                if want.pointing.contains_key(&host) {
                    let rk = rank.get(&r).copied().unwrap_or(fallback);
                    by_rank.entry(rk).or_default().push((r, host));
                }
            }
        }

        // Waves 1..=R_max: update `Context::Pointing` strictly in ascending `rank_new` order.
        for (_rk, entries) in by_rank {
            let mut wave_ops = Vec::new();
            for (router, host) in entries {
                let want = &desired.routers[&router];
                let want_entry = &want.pointing[&host];
                let want_hops = match want_entry.action {
                    Action::Group { id } => want.groups.get(&id).cloned(),
                    _ => None,
                };
                install_isolated(
                    &mut sim,
                    &mut wave_ops,
                    &mut next_scratch,
                    router,
                    Context::Pointing,
                    host,
                    want_entry.prefix,
                    want_entry.action.clone(),
                    want_hops,
                );
            }
            if !wave_ops.is_empty() {
                waves.push(Self {
                    operations: wave_ops,
                });
            }
        }

        // Final wave: converge full `Context::Spray`, restore canonical `GroupId`s, and garbage-collect.
        let cleanup = Self::between(&sim, desired);
        if !cleanup.operations.is_empty() {
            cleanup
                .apply(&mut sim)
                .expect("staged_between final cleanup wave failed");
            waves.push(cleanup);
        }
        debug_assert_eq!(&sim, desired);
        waves
    }

    /// Flattened reverse-Kahn wave schedule from `actual` to `desired` (`staged_between` concatenated).
    pub fn hitless_between(actual: &ForwardingState, desired: &ForwardingState) -> Self {
        let operations = Self::staged_between(actual, desired)
            .into_iter()
            .flat_map(|w| w.operations)
            .collect();
        Self { operations }
    }
}

/// A portable observed-state/operation contract. Backends may fail mid-plan;
/// callers read again and re-plan. No atomic network-wide update is promised.
pub trait ForwardingBackend {
    type Error;
    fn read(&self) -> Result<ForwardingState, Self::Error>;
    fn apply(&mut self, operation: &ForwardingOperation) -> Result<(), Self::Error>;
}

impl ForwardingBackend for ForwardingState {
    type Error = String;
    fn read(&self) -> Result<ForwardingState, String> {
        Ok(self.clone())
    }
    fn apply(&mut self, op: &ForwardingOperation) -> Result<(), String> {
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
        if matches!(op, EnsureRouter { .. }) {
            self.routers.entry(router).or_default();
            return Ok(());
        }
        if matches!(op, DeleteRouter { .. }) {
            self.routers.remove(&router);
            return Ok(());
        }
        let fib = self.routers.get_mut(&router).ok_or("absent router")?;
        match op {
            SetIngress { ingress, .. } => fib.ingress = ingress.clone(),
            PutGroup { id, hops, .. } => {
                if hops.is_empty() {
                    return Err("empty group".into());
                }
                fib.groups.insert(*id, hops.clone());
            }
            PutEntry {
                context,
                host,
                entry,
                ..
            } => {
                if let Action::Group { id } = entry.action {
                    if !fib.groups.contains_key(&id) {
                        return Err("entry references missing group".into());
                    }
                }
                fib.table_mut(*context).insert(*host, entry.clone());
            }
            DeleteEntry { context, host, .. } => {
                fib.table_mut(*context).remove(host);
            }
            DeleteGroup { id, .. } => {
                if fib
                    .spray
                    .values()
                    .chain(fib.pointing.values())
                    .any(|e| e.action == Action::Group { id: *id })
                {
                    return Err("group still referenced".into());
                }
                fib.groups.remove(id);
            }
            EnsureRouter { .. } | DeleteRouter { .. } => unreachable!(),
        }
        Ok(())
    }
}
