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

const fn is_false(b: &bool) -> bool {
    !*b
}

/// First-hop Spray group weight policy over permitted SprayPoint nexthops.
/// Weights lie in `1..=255` so Linux `NHA_GROUP` (`nexthop_grp.weight = w - 1`)
/// and `RTA_MULTIPATH` (`rtnh_hops = w - 1`) encode them without clamping.
#[derive(Clone, Copy, Debug, Default, Serialize, Deserialize, PartialEq, Eq)]
#[serde(tag = "mode", rename_all = "snake_case", deny_unknown_fields)]
pub enum SprayWeights {
    #[default]
    Uniform,
    ShortestBias {
        shortest: u8,
        detour: u8,
    },
    HopDecay {
        max_weight: u8,
        decay: u8,
    },
    /// Hop-class multiplicity-normalized geometric decay: allocates class mass
    /// proportional to `decay^(-excess)` and divides equally across the `c_excess`
    /// ports in that hop class, quantized into `1..=max_weight` via exact `u128`
    /// integer arithmetic so high-radix detour multiplicity never swamps shortest paths.
    /// When `prune_subquantum` is true, detour classes (`excess > min_excess`) whose
    /// ideal rounded weight rounds to `0` (`< 0.5`) are omitted instead of clamped to `1`,
    /// eliminating the `O(c_excess)` 1-byte weight floor on high-radix (`d >= 16`) switches.
    NormalizedHopDecay {
        max_weight: u8,
        decay: u8,
        #[serde(default, skip_serializing_if = "is_false")]
        prune_subquantum: bool,
    },
    /// Router-local adaptive class-normalized decay: pure `calculate` realizes
    /// the resting `base_decay` deterministically, while `spraypointd` adjusts
    /// each router's local `decay` within `min_decay..=max_decay` in place via
    /// `NHA_GROUP` replacements without altering `Pointing` DAGs.
    AdaptiveHopDecay {
        max_weight: u8,
        min_decay: u8,
        base_decay: u8,
        max_decay: u8,
        #[serde(default, skip_serializing_if = "is_false")]
        prune_subquantum: bool,
    },
}
impl SprayWeights {
    pub fn validate(self) -> Result<(), CalculationError> {
        match self {
            Self::Uniform => Ok(()),
            Self::ShortestBias { shortest, detour } => {
                if shortest == 0 || detour == 0 {
                    Err(invalid("spray weights must be in 1..=255"))
                } else {
                    Ok(())
                }
            }
            Self::HopDecay { max_weight, decay }
            | Self::NormalizedHopDecay {
                max_weight, decay, ..
            } => {
                if max_weight == 0 || decay < 2 {
                    Err(invalid(
                        "hop_decay requires max_weight in 1..=255 and decay >= 2",
                    ))
                } else {
                    Ok(())
                }
            }
            Self::AdaptiveHopDecay {
                max_weight,
                min_decay,
                base_decay,
                max_decay,
                ..
            } => {
                if max_weight == 0
                    || min_decay < 2
                    || min_decay > base_decay
                    || base_decay > max_decay
                {
                    Err(invalid(
                        "adaptive_hop_decay requires max_weight in 1..=255 and 2 <= min_decay <= base_decay <= max_decay",
                    ))
                } else {
                    Ok(())
                }
            }
        }
    }

    pub const fn with_active_decay(self, decay: u8) -> Self {
        match self {
            Self::AdaptiveHopDecay {
                max_weight,
                min_decay,
                max_decay,
                prune_subquantum,
                ..
            } => {
                let clamped = if decay < min_decay {
                    min_decay
                } else if decay > max_decay {
                    max_decay
                } else {
                    decay
                };
                Self::NormalizedHopDecay {
                    max_weight,
                    decay: clamped,
                    prune_subquantum,
                }
            }
            other => other,
        }
    }

    pub fn weight_for_excess(self, excess_hops: usize) -> u32 {
        match self {
            Self::Uniform => 1,
            Self::ShortestBias { shortest, detour } => {
                if excess_hops == 0 {
                    shortest as u32
                } else {
                    detour as u32
                }
            }
            Self::HopDecay { max_weight, decay }
            | Self::NormalizedHopDecay {
                max_weight, decay, ..
            }
            | Self::AdaptiveHopDecay {
                max_weight,
                base_decay: decay,
                ..
            } => {
                let mut w = max_weight as u32;
                let d = decay as u32;
                for _ in 0..excess_hops {
                    w /= d;
                    if w <= 1 {
                        return 1;
                    }
                }
                w.max(1)
            }
        }
    }

    pub fn weights_for_excesses(self, excesses: &[usize]) -> Vec<u32> {
        match self {
            Self::NormalizedHopDecay {
                max_weight,
                decay,
                prune_subquantum,
            }
            | Self::AdaptiveHopDecay {
                max_weight,
                base_decay: decay,
                prune_subquantum,
                ..
            } => {
                if excesses.is_empty() {
                    return vec![];
                }
                // Clamp exponent at 8: even for decay=2, 2^8 = 256 > 255 (floors to 1),
                // and for decay=255, 255^8 * c_delta << u128::MAX.
                let mut counts = [0usize; 9];
                let mut min_ex = 8usize;
                for &ex in excesses {
                    let c = ex.min(8);
                    counts[c] += 1;
                    if c < min_ex {
                        min_ex = c;
                    }
                }
                let mut denoms = [u128::MAX; 9];
                let mut pow = 1u128;
                let d = decay as u128;
                for (delta, &c) in counts.iter().enumerate() {
                    if c > 0 {
                        denoms[delta] = pow.saturating_mul(c as u128);
                    }
                    pow = pow.saturating_mul(d);
                }
                let min_denom = denoms.into_iter().min().unwrap_or(1).max(1);
                let mw = max_weight as u128;
                excesses
                    .iter()
                    .map(|&ex| {
                        let c = ex.min(8);
                        let denom = denoms[c];
                        let num = mw.saturating_mul(min_denom).saturating_add(denom / 2);
                        let raw = num / denom;
                        if prune_subquantum && c > min_ex && raw == 0 {
                            0
                        } else {
                            raw.clamp(1, mw) as u32
                        }
                    })
                    .collect()
            }
            other => excesses
                .iter()
                .map(|&ex| other.weight_for_excess(ex))
                .collect(),
        }
    }
}

/// Pure router-local log-convex adaptive decay observation.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct AdaptiveObservation {
    pub hotspot: f64,
    pub diffuse: f64,
    pub peak_tx_util: f64,
    pub other_tx_util: f64,
    pub other_rx_load: f64,
    pub ln_target: f64,
    pub target_decay: u8,
}

/// Evaluates the router-local adaptive decay law from dimensionless EWMA utilizations:
/// - `host_rx_util`: local host ingress rate divided by per-link capacity `C` (`>= 0.0`).
/// - `fabric_tx_rx_utils`: `(tx_util, rx_util)` in `[0.0, 1.0]` for each active fabric port.
///
/// By flow conservation, `sum_{k != k*} u_rx[k] / max(host_rx_util, 0.55) ~ f * L_bar`
/// is radix- and rate-invariant, separating sparse hotspot workloads (`<= 0.5`) from
/// global permutations and collectives (`>= 1.4`) without cross-router coordination.
pub fn evaluate_adaptive_decay(
    min_decay: u8,
    base_decay: u8,
    max_decay: u8,
    host_rx_util: f64,
    fabric_tx_rx_utils: &[(f64, f64)],
) -> AdaptiveObservation {
    let d = fabric_tx_rx_utils.len();
    if d < 2 {
        let ln_target = (base_decay as f64).ln();
        return AdaptiveObservation {
            hotspot: 0.0,
            diffuse: 0.0,
            peak_tx_util: fabric_tx_rx_utils
                .first()
                .map_or(0.0, |&(tx, _)| tx.clamp(0.0, 1.0)),
            other_tx_util: 0.0,
            other_rx_load: 0.0,
            ln_target,
            target_decay: base_decay,
        };
    }
    let mut k_star = 0usize;
    let mut peak_tx = fabric_tx_rx_utils[0].0.clamp(0.0, 1.0);
    for (idx, &(tx, _)) in fabric_tx_rx_utils.iter().enumerate().skip(1) {
        let clamped = tx.clamp(0.0, 1.0);
        if clamped > peak_tx {
            peak_tx = clamped;
            k_star = idx;
        }
    }
    let mut sum_other_tx = 0.0f64;
    let mut other_rx_load = 0.0f64;
    for (idx, &(tx, rx)) in fabric_tx_rx_utils.iter().enumerate() {
        if idx != k_star {
            sum_other_tx += tx.clamp(0.0, 1.0);
            other_rx_load += rx.clamp(0.0, 1.0);
        }
    }
    let other_tx = sum_other_tx / (d - 1) as f64;
    let h_hot = ((peak_tx - 0.65) / 0.25).clamp(0.0, 1.0);
    let h_skew = ((peak_tx - other_tx - 0.15) / 0.45).clamp(0.0, 1.0);
    let hotspot = h_hot * h_skew;

    let denom = host_rx_util.max(0.55);
    let rho = other_rx_load / denom;
    let diffuse = ((rho - 0.60) / 0.75).clamp(0.0, 1.0);

    let w_min = hotspot * (1.0 - diffuse);
    let w_base = (1.0 - hotspot) * (1.0 - diffuse);
    let w_max = diffuse;
    let ln_target = w_min * (min_decay as f64).ln()
        + w_base * (base_decay as f64).ln()
        + w_max * (max_decay as f64).ln();
    let target_decay = ln_target
        .exp()
        .round()
        .clamp(min_decay as f64, max_decay as f64) as u8;
    AdaptiveObservation {
        hotspot,
        diffuse,
        peak_tx_util: peak_tx,
        other_tx_util: other_tx,
        other_rx_load,
        ln_target,
        target_decay,
    }
}

/// Applies scale-invariant log-space hysteresis (`deadband_ln`, e.g. `0.20`) so
/// small telemetry noise never causes `NHA_GROUP` churn.
pub fn next_decay_with_deadband(
    current_decay: u8,
    obs: &AdaptiveObservation,
    deadband_ln: f64,
) -> u8 {
    if obs.target_decay != current_decay
        && (obs.ln_target - (current_decay as f64).ln()).abs() >= deadband_ln
    {
        obs.target_decay
    } else {
        current_decay
    }
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum Strategy {
    Spraypoint {
        params: Params,
    },
    SpraypointWeighted {
        params: Params,
        weights: SprayWeights,
    },
    SpfEcmp,
}
impl Strategy {
    pub const fn spraypoint_params(&self) -> Option<(Params, SprayWeights)> {
        match *self {
            Self::Spraypoint { params } => Some((params, SprayWeights::Uniform)),
            Self::SpraypointWeighted { params, weights } => Some((params, weights)),
            Self::SpfEcmp => None,
        }
    }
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
    point_hops: Vec<usize>,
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
            point_hops: vec![usize::MAX; size],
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
        self.point_hops.fill(usize::MAX);
    }

    fn compute_point_hops(&mut self, graph: &crate::index::DenseGraph<'_>, t: usize) {
        self.point_hops.fill(usize::MAX);
        self.point_hops[t] = 0;
        loop {
            let mut progress = false;
            for u in 0..graph.ids.len() {
                if self.point_hops[u] != usize::MAX || self.parents[u].is_empty() {
                    continue;
                }
                let mut worst = 0usize;
                let mut ready = true;
                for hop in &self.parents[u] {
                    let v = graph.indices[&hop.neighbor];
                    if self.point_hops[v] == usize::MAX {
                        ready = false;
                        break;
                    }
                    worst = worst.max(self.point_hops[v].saturating_add(1));
                }
                if ready {
                    self.point_hops[u] = worst;
                    progress = true;
                }
            }
            if !progress {
                break;
            }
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
    let (count, spray_weights) = match strategy.spraypoint_params() {
        Some((params, weights)) => {
            weights.validate()?;
            (params.level_count(topology.routers.len())?, weights)
        }
        None => (0, SprayWeights::Uniform),
    };
    let mut state = ForwardingState::default();
    for &u in g.adj.keys() {
        state.routers.insert(u, RouterFib::default().into());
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
    let spray_id_base = hosts
        .iter()
        .map(|h| h.id as u64)
        .max()
        .map_or(1, |m| m.saturating_add(2));
    let mut levels = vec![];
    {
        let graph = crate::index::DenseGraph::new(&g);
        let mut workspace = RoutingWorkspace::new(graph.ids.len());
        // Deduplicate by structural hop-excess signature (clamped at 8, matching
        // `weights_for_excesses`) so group IDs in `SPRAY_TABLE` remain invariant
        // across live `decay` updates and `ReconcilePlan` emits only `PutGroup`.
        let mut spray_dedup: Vec<BTreeMap<Vec<usize>, u64>> =
            vec![BTreeMap::new(); graph.ids.len()];
        let mut next_spray_id = vec![spray_id_base; graph.ids.len()];
        // Process destinations in external ID order, including deterministic errors.
        // Reuse parent scratch; retain each group once in a compact shared slice.
        // Multiple hosts on one router share both calculation and group storage.
        for (destination, hosts) in attached {
            let last_up = hosts.iter().rposition(|(_, up)| *up);
            if last_up.is_some() {
                let t = graph.indices[&destination];
                match strategy.spraypoint_params() {
                    Some((params, _)) => {
                        levels.push(workspace.pointing(&graph, t, seed, params, count)?);
                        if spray_weights != SprayWeights::Uniform {
                            workspace.compute_point_hops(&graph, t);
                        }
                    }
                    None => workspace.spf(&graph, t),
                }
            } else {
                workspace.clear_parents();
            }
            for (u, (&router, fib)) in state.routers.iter_mut().enumerate() {
                let parents: SharedSlice<_> = workspace.parents[u].as_slice().into();
                let mut weighted_spray_id = None;
                for &(host, up) in &hosts {
                    let point = if !up {
                        Action::Unreachable
                    } else if router == destination {
                        Action::Deliver {
                            host: host.id,
                            interface: host.interface,
                        }
                    } else if !parents.is_empty() {
                        let id = host.id as u64 + 1;
                        fib.groups.insert(id, parents.clone());
                        Action::Group { id }
                    } else {
                        Action::Unreachable
                    };
                    let spray = if matches!(point, Action::Group { .. })
                        && strategy.spraypoint_params().is_some()
                    {
                        if spray_weights == SprayWeights::Uniform {
                            fib.groups
                                .entry(0)
                                .or_insert_with(|| g.adj[&router].as_slice().into());
                            Action::Group { id: 0 }
                        } else {
                            let id = *weighted_spray_id.get_or_insert_with(|| {
                                let adj = &g.adj[&router];
                                let hop_lens: Vec<usize> = adj
                                    .iter()
                                    .map(|hop| {
                                        workspace.point_hops[graph.indices[&hop.neighbor]]
                                            .saturating_add(1)
                                    })
                                    .collect();
                                let min_hops = hop_lens.iter().copied().min().unwrap_or(1);
                                let excesses: Vec<usize> = hop_lens
                                    .into_iter()
                                    .map(|len| len.saturating_sub(min_hops).min(8))
                                    .collect();
                                if let Some(&existing) = spray_dedup[u].get(&excesses) {
                                    existing
                                } else {
                                    let computed = spray_weights.weights_for_excesses(&excesses);
                                    let mut weighted: Vec<Nexthop> = adj
                                        .iter()
                                        .zip(computed)
                                        .filter(|&(_, w)| w > 0)
                                        .map(|(hop, w)| {
                                            let mut h = hop.clone();
                                            h.weight = w;
                                            h
                                        })
                                        .collect();
                                    weighted.sort();
                                    let alloc = next_spray_id[u];
                                    next_spray_id[u] += 1;
                                    let slice: SharedSlice<Nexthop> = weighted.as_slice().into();
                                    fib.groups.insert(alloc, slice);
                                    spray_dedup[u].insert(excesses, alloc);
                                    alloc
                                }
                            });
                            Action::Group { id }
                        }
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
    if let Some((params, _)) = strategy.spraypoint_params() {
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

    fn cube_fixture() -> (Topology, Vec<Host>, Params) {
        let mut routers = vec![];
        let mut interfaces = vec![];
        let mut links = vec![];
        let mut hosts = vec![];
        let mut next_if = 0u32;
        for r in 0..8u32 {
            routers.push(Router { id: r, up: true });
            let h_if = next_if;
            next_if += 1;
            interfaces.push(Interface {
                id: h_if,
                router: r,
                context: Context::Spray,
                up: true,
            });
            hosts.push(Host {
                id: r,
                router: r,
                interface: h_if,
                prefix: Prefix {
                    network: 0x0a00_0000 | (r << 8),
                    length: 24,
                },
                address: 0x0a00_0001 | (r << 8),
            });
        }
        let mut link_id = 0u32;
        for a in 0..8u32 {
            for bit in 0..3 {
                let b = a ^ (1 << bit);
                if a < b {
                    let ia = next_if;
                    let ib = next_if + 1;
                    next_if += 2;
                    interfaces.push(Interface {
                        id: ia,
                        router: a,
                        context: Context::Pointing,
                        up: true,
                    });
                    interfaces.push(Interface {
                        id: ib,
                        router: b,
                        context: Context::Pointing,
                        up: true,
                    });
                    links.push(Link {
                        id: link_id,
                        a: ia,
                        b: ib,
                        capacity: 1000,
                        latency: 1,
                        up: true,
                    });
                    link_id += 1;
                }
            }
        }
        (
            Topology {
                routers,
                interfaces,
                links,
            },
            hosts,
            Params {
                p: 1,
                h: 1,
                levels: Some(1),
                design_degree: 3,
            },
        )
    }

    #[test]
    fn weighted_spraypoint_preserves_nexthop_sets_and_biases_shortest_hops() {
        let (topology, hosts, params) = cube_fixture();
        let base = calculate(&topology, &hosts, 72555, &Strategy::Spraypoint { params }).unwrap();
        let uniform_explicit = calculate(
            &topology,
            &hosts,
            72555,
            &Strategy::SpraypointWeighted {
                params,
                weights: SprayWeights::Uniform,
            },
        )
        .unwrap();
        assert_eq!(base.forwarding, uniform_explicit.forwarding);

        let biased = calculate(
            &topology,
            &hosts,
            72555,
            &Strategy::SpraypointWeighted {
                params,
                weights: SprayWeights::ShortestBias {
                    shortest: 8,
                    detour: 1,
                },
            },
        )
        .unwrap();
        let decayed = calculate(
            &topology,
            &hosts,
            72555,
            &Strategy::SpraypointWeighted {
                params,
                weights: SprayWeights::HopDecay {
                    max_weight: 16,
                    decay: 4,
                },
            },
        )
        .unwrap();

        // Pointing entries and levels must remain identical; Spray entries keep identical
        // nexthop sets while assigning strictly higher weights to direct neighbors (1 hop).
        assert_eq!(base.levels, biased.levels);
        assert_eq!(base.levels, decayed.levels);
        for (&r, b_fib) in &base.forwarding.routers {
            for w_fib in [
                &biased.forwarding.routers[&r],
                &decayed.forwarding.routers[&r],
            ] {
                for (&dst, b_point) in &b_fib.pointing {
                    assert_eq!(b_point, &w_fib.pointing[&dst]);
                    if r == dst {
                        continue;
                    }
                    let Action::Group { id: b_gid } = b_point.action else {
                        panic!("expected group");
                    };
                    let Action::Group { id: w_gid } = w_fib.pointing[&dst].action else {
                        panic!("expected group");
                    };
                    assert_eq!(b_fib.groups[&b_gid], w_fib.groups[&w_gid]);

                    let Action::Group { id: bs_gid } = b_fib.spray[&dst].action else {
                        panic!("expected spray group");
                    };
                    let Action::Group { id: ws_gid } = w_fib.spray[&dst].action else {
                        panic!("expected weighted spray group");
                    };
                    let b_hops: Vec<_> = b_fib.groups[&bs_gid]
                        .iter()
                        .map(|h| (h.neighbor, h.interface, h.link))
                        .collect();
                    let w_hops: Vec<_> = w_fib.groups[&ws_gid]
                        .iter()
                        .map(|h| (h.neighbor, h.interface, h.link))
                        .collect();
                    assert_eq!(b_hops, w_hops);
                }
            }
            // Router 0 and router 1 are directly adjacent on the cube: the port to 1
            // takes 1 hop while the ports to 2 and 4 take >= 2 hops.
            if r == 0 {
                let Action::Group { id: sb_gid } = biased.forwarding.routers[&0].spray[&1].action
                else {
                    panic!("expected group");
                };
                for h in &biased.forwarding.routers[&0].groups[&sb_gid] {
                    assert_eq!(h.weight, if h.neighbor == 1 { 8 } else { 1 });
                }
                let Action::Group { id: hd_gid } = decayed.forwarding.routers[&0].spray[&1].action
                else {
                    panic!("expected group");
                };
                for h in &decayed.forwarding.routers[&0].groups[&hd_gid] {
                    if h.neighbor == 1 {
                        assert_eq!(h.weight, 16);
                    } else {
                        assert!(h.weight == 4 || h.weight == 1);
                    }
                }
            }
        }
    }

    #[test]
    fn invalid_spray_weights_are_rejected() {
        let (topology, hosts, params) = cube_fixture();
        for bad in [
            SprayWeights::ShortestBias {
                shortest: 0,
                detour: 1,
            },
            SprayWeights::ShortestBias {
                shortest: 8,
                detour: 0,
            },
            SprayWeights::HopDecay {
                max_weight: 0,
                decay: 2,
            },
            SprayWeights::HopDecay {
                max_weight: 16,
                decay: 1,
            },
            SprayWeights::NormalizedHopDecay {
                max_weight: 0,
                decay: 4,
                prune_subquantum: false,
            },
            SprayWeights::NormalizedHopDecay {
                max_weight: 252,
                decay: 1,
                prune_subquantum: false,
            },
            SprayWeights::AdaptiveHopDecay {
                max_weight: 0,
                min_decay: 2,
                base_decay: 8,
                max_decay: 16,
                prune_subquantum: false,
            },
            SprayWeights::AdaptiveHopDecay {
                max_weight: 252,
                min_decay: 1,
                base_decay: 8,
                max_decay: 16,
                prune_subquantum: false,
            },
            SprayWeights::AdaptiveHopDecay {
                max_weight: 252,
                min_decay: 6,
                base_decay: 4,
                max_decay: 16,
                prune_subquantum: false,
            },
            SprayWeights::AdaptiveHopDecay {
                max_weight: 252,
                min_decay: 2,
                base_decay: 12,
                max_decay: 8,
                prune_subquantum: false,
            },
        ] {
            assert!(calculate(
                &topology,
                &hosts,
                72555,
                &Strategy::SpraypointWeighted {
                    params,
                    weights: bad,
                },
            )
            .is_err());
        }
    }

    #[test]
    fn adaptive_decay_law_separates_hotspot_diffuse_and_preserves_put_group_only_invariants() {
        // 1. Idle & moderate 58% probe remain at base_decay = 8.
        let idle = evaluate_adaptive_decay(2, 8, 16, 0.0, &[(0.0, 0.0); 6]);
        assert_eq!(idle.target_decay, 8);
        let probe = evaluate_adaptive_decay(
            2,
            8,
            16,
            0.55,
            &[
                (0.58, 0.02),
                (0.02, 0.02),
                (0.01, 0.01),
                (0.0, 0.0),
                (0.0, 0.0),
                (0.0, 0.0),
            ],
        );
        assert_eq!(probe.target_decay, 8);

        // 2. Unidirectional and bidirectional elephant-pairs drop to min_decay = 2,
        // even when 2 neighbors route 0.45C detours through the sender at I_host = 2.1.
        let hotspot_uni = evaluate_adaptive_decay(
            2,
            8,
            16,
            1.4,
            &[
                (0.96, 0.03),
                (0.22, 0.04),
                (0.20, 0.03),
                (0.12, 0.02),
                (0.10, 0.02),
                (0.10, 0.02),
            ],
        );
        assert_eq!(hotspot_uni.target_decay, 2);

        let hotspot_bidir_transit = evaluate_adaptive_decay(
            2,
            8,
            16,
            2.1,
            &[
                (0.98, 0.97),
                (0.28, 0.48),
                (0.25, 0.45),
                (0.18, 0.02),
                (0.18, 0.02),
                (0.18, 0.01),
            ],
        );
        assert_eq!(hotspot_bidir_transit.target_decay, 2);

        // 3. Diffuse skewed-permutation across d=4, 6, 8 and all-pairs climb to max_decay = 16.
        let perm_d4 = evaluate_adaptive_decay(
            2,
            8,
            16,
            0.65,
            &[(0.90, 0.40), (0.30, 0.45), (0.25, 0.45), (0.20, 0.40)],
        );
        assert_eq!(perm_d4.target_decay, 16);

        let perm_d8 = evaluate_adaptive_decay(
            2,
            8,
            16,
            0.70,
            &[
                (0.88, 0.22),
                (0.18, 0.22),
                (0.16, 0.22),
                (0.15, 0.22),
                (0.14, 0.22),
                (0.12, 0.22),
                (0.10, 0.22),
                (0.10, 0.20),
            ],
        );
        assert_eq!(perm_d8.target_decay, 16);

        let all_pairs = evaluate_adaptive_decay(2, 8, 16, 0.95, &[(0.50, 0.38); 6]);
        assert_eq!(all_pairs.target_decay, 16);

        // 4. Deadband suppresses sub-20% log-jitter while passing genuine regime transitions.
        let mut slight = idle;
        slight.ln_target = (8.0f64).ln() + 0.12;
        slight.target_decay = 9;
        assert_eq!(next_decay_with_deadband(8, &slight, 0.20), 8);
        assert_eq!(next_decay_with_deadband(8, &hotspot_uni, 0.20), 2);
        assert_eq!(next_decay_with_deadband(2, &perm_d8, 0.20), 16);

        // 5. Reconciling across decay levels emits ONLY PutGroup operations, and arbitrary
        // uncoordinated per-router decay assignments remain 100% loop-free!
        let (topology, hosts, params) = cube_fixture();
        let adaptive_base = calculate(
            &topology,
            &hosts,
            72555,
            &Strategy::SpraypointWeighted {
                params,
                weights: SprayWeights::AdaptiveHopDecay {
                    max_weight: 252,
                    min_decay: 2,
                    base_decay: 8,
                    max_decay: 16,
                    prune_subquantum: false,
                },
            },
        )
        .unwrap();
        let calc_d2 = calculate(
            &topology,
            &hosts,
            72555,
            &Strategy::SpraypointWeighted {
                params,
                weights: SprayWeights::NormalizedHopDecay {
                    max_weight: 252,
                    decay: 2,
                    prune_subquantum: false,
                },
            },
        )
        .unwrap();
        let calc_d8 = calculate(
            &topology,
            &hosts,
            72555,
            &Strategy::SpraypointWeighted {
                params,
                weights: SprayWeights::NormalizedHopDecay {
                    max_weight: 252,
                    decay: 8,
                    prune_subquantum: false,
                },
            },
        )
        .unwrap();
        let calc_d16 = calculate(
            &topology,
            &hosts,
            72555,
            &Strategy::SpraypointWeighted {
                params,
                weights: SprayWeights::NormalizedHopDecay {
                    max_weight: 252,
                    decay: 16,
                    prune_subquantum: false,
                },
            },
        )
        .unwrap();
        assert_eq!(adaptive_base.forwarding, calc_d8.forwarding);

        let plan = ReconcilePlan::between(&calc_d16.forwarding, &calc_d2.forwarding);
        assert!(!plan.operations.is_empty());
        assert!(
            plan.operations
                .iter()
                .all(|op| matches!(op, ForwardingOperation::PutGroup { .. })),
            "decay transition touched routes or deleted groups: {:?}",
            plan.operations
        );

        let mut heterogeneous = ForwardingState::default();
        for (&r, fib) in &calc_d8.forwarding.routers {
            let src = match r % 3 {
                0 => &calc_d2.forwarding,
                1 => &calc_d8.forwarding,
                _ => &calc_d16.forwarding,
            };
            heterogeneous.routers.insert(r, src.routers[&r].clone());
            let _ = fib;
        }
        validate_forwarding(&topology, &hosts, &heterogeneous).unwrap();
    }

    #[test]
    fn class_normalized_hop_decay_resolves_sweep_and_prevents_high_radix_detour_swamping() {
        // Degree-6 adjacent case: c_0=1, c_1=2, c_2=3.
        let d6 = [0, 1, 1, 2, 2, 2];
        let expected_sweep = [
            (2u8, [252, 63, 63, 21, 21, 21]),
            (3u8, [252, 42, 42, 9, 9, 9]),
            (4u8, [252, 32, 32, 5, 5, 5]),
            (6u8, [252, 21, 21, 2, 2, 2]),
            (8u8, [252, 16, 16, 1, 1, 1]),
            (16u8, [252, 8, 8, 1, 1, 1]),
        ];
        for (decay, want) in expected_sweep {
            let got = SprayWeights::NormalizedHopDecay {
                max_weight: 252,
                decay,
                prune_subquantum: false,
            }
            .weights_for_excesses(&d6);
            assert_eq!(got.as_slice(), want, "decay={decay}");
        }

        // Case where c_0=3 shortest paths share class mass 1.0 while c_1=1 detour gets 1/2:
        // per-port r(0)=1/3 < r(1)=1/2, so lone detour gets 252 and each shortest gets 168,
        // giving exact 504 : 252 = 2 : 1 class-mass ratio!
        let got_multi_short = SprayWeights::NormalizedHopDecay {
            max_weight: 252,
            decay: 2,
            prune_subquantum: false,
        }
        .weights_for_excesses(&[0, 0, 0, 1]);
        assert_eq!(got_multi_short, vec![168, 168, 168, 252]);

        // High-radix d=16 (c_0=1, c_1=4, c_2=11): unnormalized 16:4:1 drops shortest share
        // to 16/(16+16+11)=37.2%, whereas class-normalized decay=4 maintains 252/327=77.1%.
        let mut d16 = vec![0];
        d16.extend(std::iter::repeat_n(1, 4));
        d16.extend(std::iter::repeat_n(2, 11));
        let unnorm = SprayWeights::HopDecay {
            max_weight: 16,
            decay: 4,
        }
        .weights_for_excesses(&d16);
        let norm = SprayWeights::NormalizedHopDecay {
            max_weight: 252,
            decay: 4,
            prune_subquantum: false,
        }
        .weights_for_excesses(&d16);
        let unnorm_short_share = unnorm[0] as f64 / unnorm.iter().sum::<u32>() as f64;
        let norm_short_share = norm[0] as f64 / norm.iter().sum::<u32>() as f64;
        assert!(unnorm_short_share < 0.40);
        assert!(norm_short_share > 0.75);

        // High-radix d=32 (c_0=1, c_1=10, c_2=21) at decay=16:
        // Unpruned clamps all 21 class-2 ports to 1 (252 / 293 = 86.0% shortest share),
        // whereas prune_subquantum=true drops sub-0.5 class-2 ports to 0 (252 / 272 = 92.6%),
        // while keeping all 32 ports active at decay=2 ([252, 13x10, 3x21]).
        let mut d32 = vec![0];
        d32.extend(std::iter::repeat_n(1, 10));
        d32.extend(std::iter::repeat_n(2, 21));
        let unpruned_16 = SprayWeights::NormalizedHopDecay {
            max_weight: 252,
            decay: 16,
            prune_subquantum: false,
        }
        .weights_for_excesses(&d32);
        let pruned_16 = SprayWeights::NormalizedHopDecay {
            max_weight: 252,
            decay: 16,
            prune_subquantum: true,
        }
        .weights_for_excesses(&d32);
        assert_eq!(unpruned_16.iter().filter(|&&w| w > 0).count(), 32);
        assert_eq!(pruned_16.iter().filter(|&&w| w > 0).count(), 11);
        let unpruned_share = unpruned_16[0] as f64 / unpruned_16.iter().sum::<u32>() as f64;
        let pruned_share = pruned_16[0] as f64 / pruned_16.iter().sum::<u32>() as f64;
        assert!((unpruned_share - 252.0 / 293.0).abs() < 1e-9);
        assert!((pruned_share - 252.0 / 272.0).abs() < 1e-9);

        let pruned_2 = SprayWeights::NormalizedHopDecay {
            max_weight: 252,
            decay: 2,
            prune_subquantum: true,
        }
        .weights_for_excesses(&d32);
        assert_eq!(pruned_2.iter().filter(|&&w| w > 0).count(), 32);

        // Serde backward-compatibility: prune_subquantum=false omits the field completely.
        let json_default = serde_json::to_string(&SprayWeights::NormalizedHopDecay {
            max_weight: 252,
            decay: 4,
            prune_subquantum: false,
        })
        .unwrap();
        assert!(!json_default.contains("prune_subquantum"));
        let decoded: SprayWeights = serde_json::from_str(&json_default).unwrap();
        assert_eq!(
            decoded,
            SprayWeights::NormalizedHopDecay {
                max_weight: 252,
                decay: 4,
                prune_subquantum: false,
            }
        );
    }
}
