use crate::*;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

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

fn unsupported(t: Id, r: Option<Id>, reason: &str) -> CalculationError {
    CalculationError::Unsupported {
        destination: t,
        router: r,
        reason: reason.into(),
    }
}

// Keys include the external node ID, retaining deterministic tie-breaking.
// Partitioning avoids sorting candidates that will never be selected.
fn keep_best(ranked: &mut Vec<(u64, Id, usize)>, count: usize) {
    if ranked.len() > count {
        ranked.select_nth_unstable(count);
        ranked.truncate(count);
    }
}

struct RoutingWorkspace {
    parents: Vec<Vec<Nexthop>>,
    level: Vec<usize>,
    inner: Vec<bool>,
    pending: Vec<bool>,
    frontier: Vec<usize>,
    next: Vec<usize>,
    ranked: Vec<(u64, Id, usize)>,
    bfs: crate::index::Bfs,
}

impl RoutingWorkspace {
    fn new(size: usize) -> Self {
        Self {
            parents: vec![vec![]; size],
            level: vec![usize::MAX; size],
            inner: vec![false; size],
            pending: vec![false; size],
            frontier: Vec::with_capacity(size),
            next: Vec::with_capacity(size),
            ranked: vec![],
            bfs: crate::index::Bfs::new(size),
        }
    }

    fn clear_parents(&mut self) {
        for parents in &mut self.parents {
            parents.clear();
        }
    }

    fn spf(&mut self, graph: &crate::index::DenseGraph<'_>, t: usize) {
        self.clear_parents();
        self.bfs.run(graph, [t]);
        for (u, &distance) in self.bfs.distances.iter().enumerate() {
            if distance == usize::MAX || u == t {
                continue;
            }
            for (&v, hop) in graph.neighbors[u].iter().zip(graph.hops[u]) {
                if self.bfs.distances[v].checked_add(1) == Some(distance) {
                    self.parents[u].push(hop.clone());
                }
            }
        }
    }

    fn pointing(
        &mut self,
        graph: &crate::index::DenseGraph<'_>,
        t: usize,
        seed: u64,
        params: Params,
        count: usize,
    ) -> Result<DestinationLevels, CalculationError> {
        self.clear_parents();
        self.level.fill(usize::MAX);
        self.inner.fill(false);
        self.pending.fill(false);
        self.frontier.clear();
        self.frontier.extend_from_slice(&graph.neighbors[t]);
        // Exclude the destination without assigning it a waypoint level.
        self.level[t] = usize::MAX - 1;
        for &u in &self.frontier {
            self.level[u] = 0;
        }
        let destination = graph.ids[t];
        let component = graph.components[t];
        let mut waypoints = vec![self.frontier.iter().map(|&u| graph.ids[u]).collect()];
        for level in 1..=count {
            self.next.clear();
            for &parent in &self.frontier {
                self.ranked.clear();
                for (edge, &v) in graph.neighbors[parent].iter().enumerate() {
                    if self.level[v] == usize::MAX {
                        self.ranked.push((
                            hash(
                                seed,
                                &[
                                    destination as u64,
                                    graph.ids[parent] as u64,
                                    graph.ids[v] as u64,
                                    level as u64,
                                ],
                            ),
                            graph.ids[v],
                            edge,
                        ));
                    }
                }
                if self.ranked.len() < params.p {
                    return Err(unsupported(
                        destination,
                        Some(graph.ids[parent]),
                        "insufficient waypoint candidates",
                    ));
                }
                keep_best(&mut self.ranked, params.p);
                for &(_, _, edge) in &self.ranked {
                    let v = graph.neighbors[parent][edge];
                    // Union only after every parent has selected: peers may select
                    // the same node in the new level.
                    if !self.pending[v] {
                        self.pending[v] = true;
                        self.next.push(v);
                    }
                }
            }
            if self.next.is_empty()
                && (0..graph.ids.len())
                    .any(|u| graph.components[u] == component && self.level[u] == usize::MAX)
            {
                return Err(unsupported(destination, None, "empty waypoint frontier"));
            }
            self.next.sort_unstable();
            for &u in &self.next {
                self.level[u] = level;
                self.pending[u] = false;
            }
            waypoints.push(self.next.iter().map(|&u| graph.ids[u]).collect());
            std::mem::swap(&mut self.frontier, &mut self.next);
        }
        for &u in &self.frontier {
            for &v in &graph.neighbors[u] {
                if self.level[v] == usize::MAX {
                    self.inner[v] = true;
                }
            }
        }
        let inner: Vec<_> = (0..graph.ids.len()).filter(|&u| self.inner[u]).collect();
        let outer: Vec<_> = (0..graph.ids.len())
            .filter(|&u| {
                graph.components[u] == component && self.level[u] == usize::MAX && !self.inner[u]
            })
            .collect();
        if !outer.is_empty() {
            if inner.is_empty() {
                return Err(unsupported(
                    destination,
                    None,
                    "outer ring has no inner-ring target",
                ));
            }
            self.bfs.run(graph, inner.iter().copied());
        }
        for u in 0..graph.ids.len() {
            if u == t || graph.components[u] != component {
                continue;
            }
            let level = self.level[u];
            let domain = if level == 0 {
                0
            } else if level != usize::MAX {
                2
            } else if self.inner[u] {
                3
            } else {
                4
            };
            if domain == 4 && self.bfs.distances[u] == usize::MAX {
                return Err(unsupported(
                    destination,
                    Some(graph.ids[u]),
                    "inner ring unreachable",
                ));
            }
            self.ranked.clear();
            for (edge, &v) in graph.neighbors[u].iter().enumerate() {
                let eligible = match domain {
                    0 => v == t,
                    2 => self.level[v] == level - 1,
                    3 => self.level[v] == count,
                    _ => self.bfs.distances[v].checked_add(1) == Some(self.bfs.distances[u]),
                };
                if eligible {
                    self.ranked.push((
                        hash(
                            seed,
                            &[
                                destination as u64,
                                graph.ids[u] as u64,
                                graph.ids[v] as u64,
                                domain,
                            ],
                        ),
                        graph.ids[v],
                        edge,
                    ));
                }
            }
            if self.ranked.is_empty() {
                return Err(unsupported(
                    destination,
                    Some(graph.ids[u]),
                    "empty pointing group",
                ));
            }
            keep_best(&mut self.ranked, params.h);
            self.parents[u].extend(
                self.ranked
                    .iter()
                    .map(|&(_, _, edge)| graph.hops[u][edge].clone()),
            );
            self.parents[u].sort();
        }
        Ok(DestinationLevels {
            destination,
            waypoints,
            inner: inner.into_iter().map(|u| graph.ids[u]).collect(),
            outer: outer.into_iter().map(|u| graph.ids[u]).collect(),
        })
    }
}

pub fn calculate(
    topology: &Topology,
    hosts: &[Host],
    seed: u64,
    strategy: &Strategy,
) -> Result<Calculation, CalculationError> {
    topology.validate(hosts)?;
    let g = topology.graph();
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
    let mut attached: BTreeMap<Id, Vec<(&Host, bool)>> = BTreeMap::new();
    for host in hosts {
        attached
            .entry(host.router)
            .or_default()
            .push((host, g.host_up(host)));
    }
    let mut levels = vec![];
    {
        let graph = crate::index::DenseGraph::new(&g);
        let mut workspace = RoutingWorkspace::new(graph.ids.len());
        // Process destinations in external ID order, including deterministic errors.
        // Move their parent groups into the FIB instead of retaining an all-destination
        // intermediate graph. Multiple hosts on one router still share calculation.
        for (destination, hosts) in attached {
            let last_up = hosts.iter().rposition(|(_, up)| *up);
            if last_up.is_some() {
                let t = graph.indices[&destination];
                match strategy {
                    Strategy::Spraypoint { params } => {
                        levels.push(workspace.pointing(&graph, t, seed, *params, count)?);
                    }
                    Strategy::SpfEcmp => workspace.spf(&graph, t),
                }
            } else {
                workspace.clear_parents();
            }
            for (u, (&router, fib)) in state.routers.iter_mut().enumerate() {
                for (i, &(host, up)) in hosts.iter().enumerate() {
                    let point = if !up {
                        Action::Unreachable
                    } else if router == destination {
                        Action::Deliver {
                            host: host.id,
                            interface: host.interface,
                        }
                    } else if !workspace.parents[u].is_empty() {
                        let id = host.id as u64 + 1;
                        let hops = if Some(i) == last_up {
                            std::mem::take(&mut workspace.parents[u])
                        } else {
                            workspace.parents[u].clone()
                        };
                        fib.groups.insert(id, hops);
                        Action::Group { id }
                    } else {
                        Action::Unreachable
                    };
                    let spray = if matches!(point, Action::Group { .. })
                        && matches!(strategy, Strategy::Spraypoint { .. })
                    {
                        fib.groups
                            .entry(0)
                            .or_insert_with(|| g.adj[&router].clone());
                        Action::Group { id: 0 }
                    } else {
                        point.clone()
                    };
                    fib.spray.insert(
                        host.id,
                        Entry {
                            prefix: host.prefix,
                            action: spray,
                        },
                    );
                    fib.pointing.insert(
                        host.id,
                        Entry {
                            prefix: host.prefix,
                            action: point,
                        },
                    );
                }
            }
        }
    }
    // Independent all-choices verifier catches cycles even if local rules look plausible.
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

#[cfg(test)]
mod selection_tests {
    use super::*;

    #[test]
    fn partial_selection_matches_full_sort_including_hash_ties() {
        let candidates: Vec<_> = (0..80)
            .rev()
            .map(|id| (id as u64 % 7, id, id as usize))
            .collect();
        for count in 0..=candidates.len() + 1 {
            let mut expected = candidates.clone();
            expected.sort_unstable();
            expected.truncate(count);
            let mut actual = candidates.clone();
            keep_best(&mut actual, count);
            actual.sort_unstable();
            assert_eq!(actual, expected);
        }
    }
}
