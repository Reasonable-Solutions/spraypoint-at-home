use crate::*;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Clone, Copy, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Params {
    pub p: usize,
    pub h: usize,
    /// Explicit levels support experimental p=1 profiles.
    pub levels: Option<usize>,
    /// Fixed design degree, never silently recalculated after a failure.
    pub design_degree: usize,
}
impl Params {
    pub fn level_count(self, n: usize) -> Result<usize, CalculationError> {
        if self.p == 0 || self.h == 0 || self.design_degree == 0 {
            return Err(invalid("p, h, design_degree must be positive"));
        }
        if let Some(l) = self.levels {
            return if l > 0 && l <= n.max(1) {
                Ok(l)
            } else {
                Err(invalid("levels must be in 1..=router_count"))
            };
        }
        if self.p < 2 {
            return Err(invalid("p=1 requires explicit levels"));
        }
        let mut l = 1;
        let mut covered = 2u128
            .saturating_mul(self.design_degree as u128)
            .saturating_mul(self.design_degree as u128)
            .saturating_mul(self.p as u128);
        while covered < n as u128 {
            covered = covered.saturating_mul(self.p as u128);
            l += 1;
        }
        Ok(l)
    }
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum Strategy {
    Spraypoint { params: Params },
    SpfEcmp,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct DestinationLevels {
    pub destination: Id,
    pub waypoints: Vec<Vec<Id>>,
    pub inner: Vec<Id>,
    pub outer: Vec<Id>,
}
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct Calculation {
    pub forwarding: ForwardingState,
    pub levels: Vec<DestinationLevels>,
    pub warnings: Vec<String>,
}

fn select<T: Clone>(values: &[T], count: usize, score: impl Fn(&T) -> (u64, Id)) -> Vec<T> {
    let mut ranked = values.to_vec();
    ranked.sort_by_cached_key(score);
    ranked.truncate(count);
    ranked
}
fn unsupported(t: Id, r: Option<Id>, reason: &str) -> CalculationError {
    CalculationError::Unsupported {
        destination: t,
        router: r,
        reason: reason.into(),
    }
}

type Parents = BTreeMap<Id, Vec<Nexthop>>;
fn pointing(
    g: &Graph,
    bfs: &mut crate::index::Bfs,
    t: Id,
    seed: u64,
    params: Params,
    count: usize,
) -> Result<(Parents, DestinationLevels), CalculationError> {
    let reachable = bfs.distances([t]);
    let first: BTreeSet<_> = g.adj[&t].iter().map(|h| h.neighbor).collect();
    let mut used = first.clone();
    used.insert(t);
    let mut levels = vec![first];
    for l in 1..=count {
        let mut next = BTreeSet::new();
        for &parent in &levels[l - 1] {
            let candidates: Vec<_> = g.adj[&parent]
                .iter()
                .map(|h| h.neighbor)
                .filter(|v| !used.contains(v))
                .collect();
            if candidates.len() < params.p {
                return Err(unsupported(
                    t,
                    Some(parent),
                    "insufficient waypoint candidates",
                ));
            }
            for v in select(&candidates, params.p, |v| {
                (
                    hash(seed, &[t as u64, parent as u64, *v as u64, l as u64]),
                    *v,
                )
            }) {
                next.insert(v);
            }
        }
        // Empty levels are only harmless when the entire reachable component is covered.
        if next.is_empty() && reachable.keys().any(|v| !used.contains(v)) {
            return Err(unsupported(t, None, "empty waypoint frontier"));
        }
        used.extend(&next);
        levels.push(next);
    }
    let last = levels.last().unwrap();
    let inner: BTreeSet<_> = last
        .iter()
        .flat_map(|u| g.adj[u].iter().map(|h| h.neighbor))
        .filter(|v| !used.contains(v))
        .collect();
    let outer: BTreeSet<_> = reachable
        .keys()
        .copied()
        .filter(|v| !used.contains(v) && !inner.contains(v))
        .collect();
    if !outer.is_empty() && inner.is_empty() {
        return Err(unsupported(t, None, "outer ring has no inner-ring target"));
    }
    let distances = bfs.distances(inner.iter().copied());
    let mut parents = BTreeMap::new();
    for &u in reachable.keys().filter(|&&u| u != t) {
        let (candidates, domain): (Vec<_>, u64) = if levels[0].contains(&u) {
            (
                g.adj[&u]
                    .iter()
                    .filter(|h| h.neighbor == t)
                    .cloned()
                    .collect(),
                0,
            )
        } else if let Some(l) = (1..levels.len()).find(|&l| levels[l].contains(&u)) {
            (
                g.adj[&u]
                    .iter()
                    .filter(|h| levels[l - 1].contains(&h.neighbor))
                    .cloned()
                    .collect(),
                2,
            )
        } else if inner.contains(&u) {
            (
                g.adj[&u]
                    .iter()
                    .filter(|h| last.contains(&h.neighbor))
                    .cloned()
                    .collect(),
                3,
            )
        } else {
            let d = *distances
                .get(&u)
                .ok_or_else(|| unsupported(t, Some(u), "inner ring unreachable"))?;
            (
                g.adj[&u]
                    .iter()
                    .filter(|h| {
                        distances
                            .get(&h.neighbor)
                            .is_some_and(|&next| next + 1 == d)
                    })
                    .cloned()
                    .collect(),
                4,
            )
        };
        if candidates.is_empty() {
            return Err(unsupported(t, Some(u), "empty pointing group"));
        }
        let mut chosen = select(&candidates, params.h, |h| {
            (
                hash(seed, &[t as u64, u as u64, h.neighbor as u64, domain]),
                h.neighbor,
            )
        });
        chosen.sort();
        parents.insert(u, chosen);
    }
    Ok((
        parents,
        DestinationLevels {
            destination: t,
            waypoints: levels
                .into_iter()
                .map(|l| l.into_iter().collect())
                .collect(),
            inner: inner.into_iter().collect(),
            outer: outer.into_iter().collect(),
        },
    ))
}

pub fn calculate(
    topology: &Topology,
    hosts: &[Host],
    seed: u64,
    strategy: &Strategy,
) -> Result<Calculation, CalculationError> {
    topology.validate(hosts)?;
    let g = topology.graph();
    let mut bfs = crate::index::Bfs::new(&g);
    let count = match strategy {
        Strategy::Spraypoint { params } => params.level_count(topology.routers.len())?,
        _ => 0,
    };
    let mut state = ForwardingState::default();
    for &u in g.adj.keys() {
        state.routers.insert(u, RouterFib::default());
    }
    for i in g.interfaces.values().filter(|i| i.up) {
        if let Some(fib) = state.routers.get_mut(&i.router) {
            fib.ingress.insert(i.id, i.context);
        }
    }
    let destinations: BTreeSet<_> = hosts
        .iter()
        .filter(|h| g.host_up(h))
        .map(|h| h.router)
        .collect();
    let mut by_destination = BTreeMap::new();
    let mut levels = vec![];
    for t in destinations {
        let parents = match strategy {
            Strategy::Spraypoint { params } => {
                let (p, l) = pointing(&g, &mut bfs, t, seed, *params, count)?;
                levels.push(l);
                p
            }
            Strategy::SpfEcmp => {
                let distances = bfs.distances([t]);
                distances
                    .iter()
                    .filter(|(&u, _)| u != t)
                    .map(|(&u, &d)| {
                        (
                            u,
                            g.adj[&u]
                                .iter()
                                .filter(|h| {
                                    distances.get(&h.neighbor).is_some_and(|&nd| nd + 1 == d)
                                })
                                .cloned()
                                .collect(),
                        )
                    })
                    .collect()
            }
        };
        by_destination.insert(t, parents);
    }
    let mut ordered = hosts.to_vec();
    ordered.sort_by_key(|h| h.id);
    for (&u, fib) in &mut state.routers {
        for h in &ordered {
            let parents = by_destination.get(&h.router).and_then(|p| p.get(&u));
            let point = if !g.host_up(h) {
                Action::Unreachable
            } else if h.router == u {
                Action::Deliver {
                    host: h.id,
                    interface: h.interface,
                }
            } else if let Some(hops) = parents {
                let id = h.id as u64 + 1;
                fib.groups.insert(id, hops.clone());
                Action::Group { id }
            } else {
                Action::Unreachable
            };
            let spray = if matches!(point, Action::Group { .. })
                && matches!(strategy, Strategy::Spraypoint { .. })
            {
                fib.groups.entry(0).or_insert_with(|| g.adj[&u].clone());
                Action::Group { id: 0 }
            } else {
                point.clone()
            };
            fib.spray.insert(
                h.id,
                Entry {
                    prefix: h.prefix,
                    action: spray,
                },
            );
            fib.pointing.insert(
                h.id,
                Entry {
                    prefix: h.prefix,
                    action: point,
                },
            );
        }
    }
    // Independent all-choices verifier catches cycles even if each local rule looks plausible.
    validate_forwarding(topology, hosts, &state)
        .map_err(|detail| CalculationError::InvalidForwarding { detail })?;
    let mut warnings = vec![];
    if let Strategy::Spraypoint { params } = strategy {
        if params.p == 1 || params.design_degree < 16 {
            warnings.push("experimental sparse/small profile; paper asymptotic performance bounds are not asserted".into());
        }
        if g.adj.values().any(|v| v.len() != params.design_degree) {
            warnings.push("irregular active graph; automatic levels use the fixed design degree and declared router count".into());
        }
    }
    Ok(Calculation {
        forwarding: state,
        levels,
        warnings,
    })
}

pub fn calculate_spraypoint(
    topology: &Topology,
    hosts: &[Host],
    seed: u64,
    params: Params,
) -> Result<Calculation, CalculationError> {
    calculate(topology, hosts, seed, &Strategy::Spraypoint { params })
}
pub fn calculate_spf_ecmp(
    topology: &Topology,
    hosts: &[Host],
) -> Result<Calculation, CalculationError> {
    calculate(topology, hosts, 0, &Strategy::SpfEcmp)
}
