use crate::*;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum ForwardingOperation {
    EnsureRouter {
        router: Id,
    },
    SetIngress {
        router: Id,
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
