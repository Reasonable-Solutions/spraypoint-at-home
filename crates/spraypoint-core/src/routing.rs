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
    /// Tier-free WCMP-generalized class-normalized hop decay: computes bottom-up
    /// effective pointing-DAG capacity `C(u, t)` over any verified `PointingDag`,
    /// weights `POINTING_TABLE` proportionally to `C(v, t)`, and weights hop-1
    /// `SPRAY_TABLE` proportionally to `C(v, t)` *within* each `Δ` hop class while
    /// decaying `decay^(-Δ)` *across* `Δ` classes. Recovers Google WCMP on damaged
    /// Clos/Fat-Tree fabrics with zero tier metadata while safely unlocking
    /// loop-free valley paths under failure.
    CapacityHopDecay {
        max_weight: u8,
        decay: u8,
        #[serde(default, skip_serializing_if = "is_false")]
        prune_subquantum: bool,
    },
    /// Router-local adaptive variant of `CapacityHopDecay`: adjusts `decay`
    /// within `min_decay..=max_decay` via in-place `SPRAY_TABLE` `PutGroup`
    /// replacements while keeping `POINTING_TABLE` capacity weights invariant.
    AdaptiveCapacityHopDecay {
        max_weight: u8,
        min_decay: u8,
        base_decay: u8,
        max_decay: u8,
        #[serde(default, skip_serializing_if = "is_false")]
        prune_subquantum: bool,
    },
}
impl SprayWeights {
    pub const fn is_capacity_weighted(self) -> bool {
        matches!(
            self,
            Self::CapacityHopDecay { .. } | Self::AdaptiveCapacityHopDecay { .. }
        )
    }

    pub const fn max_weight_budget(self) -> u8 {
        match self {
            Self::HopDecay { max_weight, .. }
            | Self::NormalizedHopDecay { max_weight, .. }
            | Self::AdaptiveHopDecay { max_weight, .. }
            | Self::CapacityHopDecay { max_weight, .. }
            | Self::AdaptiveCapacityHopDecay { max_weight, .. } => max_weight,
            Self::Uniform | Self::ShortestBias { .. } => 252,
        }
    }

    /// Returns `(max_weight, min_decay, base_decay, max_decay, prune_subquantum, capacity_weighted)`
    /// for adaptive spray weight modes.
    pub const fn adaptive_bounds(self) -> Option<(u8, u8, u8, u8, bool, bool)> {
        match self {
            Self::AdaptiveHopDecay {
                max_weight,
                min_decay,
                base_decay,
                max_decay,
                prune_subquantum,
            } => Some((
                max_weight,
                min_decay,
                base_decay,
                max_decay,
                prune_subquantum,
                false,
            )),
            Self::AdaptiveCapacityHopDecay {
                max_weight,
                min_decay,
                base_decay,
                max_decay,
                prune_subquantum,
            } => Some((
                max_weight,
                min_decay,
                base_decay,
                max_decay,
                prune_subquantum,
                true,
            )),
            _ => None,
        }
    }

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
            }
            | Self::CapacityHopDecay {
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
            }
            | Self::AdaptiveCapacityHopDecay {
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
            Self::AdaptiveCapacityHopDecay {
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
                Self::CapacityHopDecay {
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
            | Self::CapacityHopDecay {
                max_weight, decay, ..
            }
            | Self::AdaptiveHopDecay {
                max_weight,
                base_decay: decay,
                ..
            }
            | Self::AdaptiveCapacityHopDecay {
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
        let caps = vec![1u64; excesses.len()];
        self.weights_for_excesses_and_caps(excesses, &caps)
    }

    pub fn weights_for_excesses_and_caps(self, excesses: &[usize], caps: &[u64]) -> Vec<u32> {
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
            Self::CapacityHopDecay {
                max_weight,
                decay,
                prune_subquantum,
            }
            | Self::AdaptiveCapacityHopDecay {
                max_weight,
                base_decay: decay,
                prune_subquantum,
                ..
            } => {
                if excesses.is_empty() {
                    return vec![];
                }
                let max_cap = caps.iter().copied().max().unwrap_or(1).max(1);
                // Keep per-port capacities in `1..=1_000_000` so exact `u128`
                // cross-multiplication never overflows even for high-capacity links.
                let norm_caps: Vec<u128> = caps
                    .iter()
                    .map(|&c| {
                        let c = c.max(1);
                        if max_cap <= 1_000_000 {
                            c as u128
                        } else {
                            ((c as u128).saturating_mul(1_000_000) / (max_cap as u128)).max(1)
                        }
                    })
                    .collect();
                let mut class_cap_sum = [0u128; 9];
                let mut min_ex = 8usize;
                for (&ex, &nc) in excesses.iter().zip(&norm_caps) {
                    let c = ex.min(8);
                    class_cap_sum[c] = class_cap_sum[c].saturating_add(nc);
                    if c < min_ex {
                        min_ex = c;
                    }
                }
                const POW_CUTOFF: u128 = 1_000_000_000_000;
                let mut d_pows = [u128::MAX; 9];
                let mut pow = 1u128;
                let d = decay as u128;
                for dp in &mut d_pows {
                    *dp = pow;
                    pow = pow.saturating_mul(d);
                }
                // Ideal ratio for port i in class c is `norm_caps[i] / (d_pows[c] * class_cap_sum[c])`.
                // Find the port achieving the maximum rational ratio.
                let mut best_num = 0u128;
                let mut best_den = 1u128;
                for (&ex, &nc) in excesses.iter().zip(&norm_caps) {
                    let c = ex.min(8);
                    let dp = d_pows[c];
                    if dp > POW_CUTOFF {
                        continue;
                    }
                    let den = dp.saturating_mul(class_cap_sum[c].max(1));
                    if best_num == 0 || nc.saturating_mul(best_den) > best_num.saturating_mul(den) {
                        best_num = nc;
                        best_den = den;
                    }
                }
                if best_num == 0 {
                    return vec![1; excesses.len()];
                }
                let mw = max_weight as u128;
                excesses
                    .iter()
                    .zip(&norm_caps)
                    .map(|(&ex, &nc)| {
                        let c = ex.min(8);
                        let dp = d_pows[c];
                        let raw = if dp > POW_CUTOFF {
                            0
                        } else {
                            let den = dp.saturating_mul(class_cap_sum[c].max(1));
                            let q_den = best_num.saturating_mul(den).max(1);
                            let q_num = mw
                                .saturating_mul(nc)
                                .saturating_mul(best_den)
                                .saturating_add(q_den / 2);
                            q_num / q_den
                        };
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

/// Link weight metric used by `PointingDag::WeightedSpfDag`.
#[derive(Clone, Copy, Debug, Default, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum LinkMetric {
    /// Minimize sum of link propagation latencies (`link.latency.max(1)`).
    #[default]
    Latency,
    /// Minimize sum of inverse link capacities (`scale / link.capacity.max(1)`),
    /// steering downhill paths onto higher-bandwidth links on heterogeneous fabrics.
    InverseCapacity,
}

/// Pluggable destination-rooted acyclic `POINTING_TABLE` constructor for the
/// two-context (`Spray -> Pointing`) forwarding architecture.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(tag = "mode", rename_all = "snake_case", deny_unknown_fields)]
pub enum PointingDag {
    /// Original AWS SprayPoint `(p, h, l)` multi-level waypoint rings (`WP0..WP_l -> IR -> OR`).
    WaypointRings { params: Params },
    /// Exact BFS shortest-path sink DAG (`dist(v, t) == dist(u, t) - 1`).
    /// 100% admissible and loop-free on every connected undirected graph, with zero
    /// Pointing-phase hop inflation. Optional `max_fanout` caps pointing ECMP group
    /// size deterministically via SplitMix64 ranking (matching `WaypointRings`'s `h` cap).
    ShortestPathDag {
        #[serde(default, skip_serializing_if = "Option::is_none")]
        max_fanout: Option<usize>,
    },
    /// Deterministic shell-anchor 1-slack DAG: direct neighbors (`D_1`) point to `t`;
    /// in shells `D_k` (`k >= 2`), hash-chosen anchors point strictly to `D_{k-1}`
    /// while non-anchors point to `D_{k-1}` plus neighboring anchors in `D_k`.
    /// 100% admissible and loop-free on every connected undirected graph, adding hop-2+
    /// fan-in diversity inside `POINTING_TABLE` with at most one lateral step per shell.
    Slack1Dag {
        #[serde(default, skip_serializing_if = "Option::is_none")]
        max_fanout: Option<usize>,
    },
    /// Greedy min-in-degree balanced fan-in BFS DAG: processes shells `D_1, D_2, ...`
    /// and selects up to `max_fanout` parents in `D_{k-1}` with lowest current in-degree
    /// to prevent parent hot-spotting at tight ASIC ECMP caps without waypoint rings.
    BalancedSpfDag {
        #[serde(default, skip_serializing_if = "Option::is_none")]
        max_fanout: Option<usize>,
    },
    /// MARA (Ohara, Imahori, Van Meter — IEEE INFOCOM 2009): constructs a sink DAG via
    /// Maximum-Adjacency ordering (`shortest_first = false`, MARA-MC, maximizing minimum
    /// out-degree for zero-blackhole single-link failover) or shortest-path extension
    /// (`shortest_first = true`, MARA-SPE, preserving all shortest-path edges first).
    MaraDag {
        #[serde(default, skip_serializing_if = "Option::is_none")]
        max_fanout: Option<usize>,
        #[serde(default, skip_serializing_if = "is_false")]
        shortest_first: bool,
    },
    /// Exact integer Dijkstra sink DAG minimizing cumulative physical link `latency`
    /// or `inverse_capacity` on heterogeneous-speed / multi-room fabrics.
    WeightedSpfDag {
        #[serde(default, skip_serializing_if = "Option::is_none")]
        max_fanout: Option<usize>,
        #[serde(default)]
        metric: LinkMetric,
    },
    /// Discrete potential-theory / electrical-flow sink DAG: solves the graph Laplacian
    /// `L phi = 1` (`phi(t) = 0`) via Jacobi-preconditioned Conjugate Gradient and orients
    /// edges strictly down potential (`phi(v) < phi(u)`), selecting top-`max_fanout`
    /// highest-current exits. 100% admissible and loop-free by the discrete maximum principle.
    HarmonicDag {
        #[serde(default, skip_serializing_if = "Option::is_none")]
        max_fanout: Option<usize>,
        #[serde(default, skip_serializing_if = "is_false")]
        conductance_weighted: bool,
    },
    /// Graceful maintenance-drain sink DAG: routes strictly on healthy subgraphs avoiding
    /// `drained_routers` whenever a healthy path exists (0% transit into drained switches),
    /// falling back loop-freely through drained switches only if they are bridges or sinks.
    DrainRankDag {
        #[serde(default)]
        drained_routers: Vec<Id>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        max_fanout: Option<usize>,
    },
    /// Shared-Risk Link Group (failure-domain) diverse downhill DAG: selects up to
    /// `max_fanout` downhill parents round-robin across distinct failure domains
    /// (`failure_domains[id]` or `id % domain_count`) to avoid correlated power/fiber cuts.
    SrlgDiverseDag {
        domain_count: u32,
        #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
        failure_domains: BTreeMap<Id, u32>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        max_fanout: Option<usize>,
        #[serde(default, skip_serializing_if = "is_false")]
        allow_slack1: bool,
    },
}
impl PointingDag {
    pub fn validate(&self, router_count: usize) -> Result<usize, CalculationError> {
        match self {
            Self::WaypointRings { params } => params.level_count(router_count),
            Self::ShortestPathDag { max_fanout }
            | Self::Slack1Dag { max_fanout }
            | Self::BalancedSpfDag { max_fanout }
            | Self::MaraDag { max_fanout, .. }
            | Self::WeightedSpfDag { max_fanout, .. }
            | Self::HarmonicDag { max_fanout, .. }
            | Self::DrainRankDag { max_fanout, .. } => {
                if *max_fanout == Some(0) {
                    return Err(invalid("pointing dag max_fanout must be positive"));
                }
                Ok(0)
            }
            Self::SrlgDiverseDag {
                domain_count,
                max_fanout,
                ..
            } => {
                if *domain_count == 0 {
                    return Err(invalid("srlg_diverse_dag domain_count must be positive"));
                }
                if *max_fanout == Some(0) {
                    return Err(invalid("pointing dag max_fanout must be positive"));
                }
                Ok(0)
            }
        }
    }
}

const fn default_max_weight_252() -> u8 {
    252
}

const fn default_true() -> bool {
    true
}

const fn is_zero_or_one_u32(v: &u32) -> bool {
    *v <= 1
}

/// Two-counter traffic-class sketch `(sum_d, sum_d2)` for `Strategy::ChernoffReweight`.
/// Integer-scaled so `RoutingInput` remains deterministically hashable and `Eq`.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct FlowSketchSpec {
    /// Source router ID injecting the traffic class.
    pub src_router: Id,
    /// Destination host ID receiving the traffic class.
    pub dst_host: Id,
    /// Scaled first moment (`sum_r d_r > 0`, e.g., bytes or Mbps * 1000).
    pub sum_d: u64,
    /// Scaled second moment (`sum_r d_r^2 > 0`).
    pub sum_d2: u64,
    /// Optional closed-loop elastic subflow parallelism (`Q >= 2` for multi-QP RoCEv2 or
    /// MPTCP subflows), activating the slack split-share bound `x_a <= beta / min(Q, K_eff)`
    /// so `Chernoff-MM` never collapses parallel elastic subflows onto a single link.
    #[serde(default, skip_serializing_if = "is_zero_or_one_u32")]
    pub elastic_streams: u32,
}

/// Pre-resolved controller-computed group weights for a single `(router, dst_host, context)`
/// entry, validated by every switch daemon against the base strategy's verified DAG.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct ResolvedGroupWeight {
    pub router: Id,
    pub dst_host: Id,
    pub context: Context,
    /// `(link_id, neighbor_id, weight)` entries (strict subset of base group, `1..=max_weight`).
    pub hops: Vec<(Id, Id, u32)>,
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
    /// Factored two-context (`Spray -> Pointing`) strategy over any pluggable
    /// destination-rooted `PointingDag` constructor and hop-1 `SprayWeights` policy.
    SprayDag {
        dag: PointingDag,
        weights: SprayWeights,
    },
    /// Tier-based Google WCMP (Zhou et al., EuroSys 2014): valley-free up/down
    /// routing weighted proportionally to downstream up/down path capacity
    /// (with tiers inferred via BFS from host-attached leaves, and shortest-path
    /// fallback only for dead-end switches that have zero up/down paths).
    Wcmp,
    SpfEcmp,
    /// Zero-hyperparameter Chernoff cumulant-generating-function Majorization-Minimization
    /// weight optimizer over any verified base strategy's permitted forwarding DAG.
    /// Rewrites only nexthop group weights (`1..=max_weight`) on strict subsets of the
    /// base strategy's verified DAG, preserving loop-freedom by construction.
    ChernoffReweight {
        base: Box<Strategy>,
        #[serde(default)]
        sketches: Vec<FlowSketchSpec>,
        #[serde(default = "default_max_weight_252")]
        max_weight: u8,
        #[serde(default = "default_true")]
        prune_subquantum: bool,
        /// Optional controller-resolved weights verified locally against the base DAG so
        /// switch daemons apply weights in `O(1)` without redundantly re-solving the LP.
        #[serde(default, skip_serializing_if = "Vec::is_empty")]
        resolved: Vec<ResolvedGroupWeight>,
    },
}
impl Strategy {
    pub const fn spraypoint_params(&self) -> Option<(Params, SprayWeights)> {
        match self {
            Self::Spraypoint { params } => Some((*params, SprayWeights::Uniform)),
            Self::SpraypointWeighted { params, weights } => Some((*params, *weights)),
            Self::SprayDag {
                dag: PointingDag::WaypointRings { params },
                weights,
            } => Some((*params, *weights)),
            Self::SprayDag { .. } | Self::Wcmp | Self::SpfEcmp | Self::ChernoffReweight { .. } => {
                None
            }
        }
    }

    pub fn spray_config(&self) -> Option<(PointingDag, SprayWeights)> {
        match self {
            Self::Spraypoint { params } => Some((
                PointingDag::WaypointRings { params: *params },
                SprayWeights::Uniform,
            )),
            Self::SpraypointWeighted { params, weights } => {
                Some((PointingDag::WaypointRings { params: *params }, *weights))
            }
            Self::SprayDag { dag, weights } => Some((dag.clone(), *weights)),
            Self::Wcmp | Self::SpfEcmp | Self::ChernoffReweight { .. } => None,
        }
    }

    pub fn with_spray_weights(self, weights: SprayWeights) -> Self {
        match self {
            Self::Spraypoint { params } | Self::SpraypointWeighted { params, .. } => {
                Self::SpraypointWeighted { params, weights }
            }
            Self::SprayDag { dag, .. } => Self::SprayDag { dag, weights },
            Self::Wcmp => Self::Wcmp,
            Self::SpfEcmp => Self::SpfEcmp,
            Self::ChernoffReweight {
                base,
                sketches,
                max_weight,
                prune_subquantum,
                resolved,
            } => Self::ChernoffReweight {
                base: Box::new(base.with_spray_weights(weights)),
                sketches,
                max_weight,
                prune_subquantum,
                resolved,
            },
        }
    }
}

/// Explicit research extension, never selected implicitly by graph size.
/// Strict remains the contract of `calculate` and serialized RoutingInput.
#[derive(Clone, Copy, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "kebab-case")]
pub enum ConstructionPolicy {
    Strict,
    BoundedSmallV1,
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

/// Opt-in observations of the real construction. Candidate copies are sorted
/// for serialization, never used to drive selection or mutate its scratch.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
pub struct RankedCandidate {
    pub hash: u64,
    pub router: Id,
    pub link: Id,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum ConstructionEvent {
    Frontier {
        destination: Id,
        level: usize,
        routers: Vec<Id>,
    },
    Candidates {
        destination: Id,
        router: Id,
        stage: String,
        level: Option<usize>,
        limit: usize,
        ranked: Vec<RankedCandidate>,
    },
    Selected {
        destination: Id,
        router: Id,
        stage: String,
        level: Option<usize>,
        ranked: Vec<RankedCandidate>,
    },
    EmptyFrontier {
        destination: Id,
        attempted_level: usize,
    },
    Rings {
        destination: Id,
        waypoints: Vec<Vec<Id>>,
        inner: Vec<Id>,
        outer: Vec<Id>,
    },
    Rejected {
        error: CalculationError,
    },
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct TracedCalculation {
    pub version: u32,
    /// Same success or first error as ordinary calculation; partial events
    /// survive rejection. Later destinations are not evaluated after an error.
    pub result: Result<Calculation, CalculationError>,
    pub events: Vec<ConstructionEvent>,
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
    dag_cap: Vec<u64>,
    level: Vec<usize>,
    inner: Vec<bool>,
    pending: Vec<bool>,
    frontier: Vec<usize>,
    next: Vec<usize>,
    ranked: Vec<(u64, Id, usize)>,
    bfs: crate::index::Bfs,
}

struct Construction<'a> {
    policy: ConstructionPolicy,
    diagnostics: &'a mut Vec<String>,
    trace: &'a mut Option<Vec<ConstructionEvent>>,
}

impl Construction<'_> {
    fn record(&mut self, event: impl FnOnce() -> ConstructionEvent) {
        if let Some(trace) = self.trace.as_mut() {
            trace.push(event());
        }
    }
}

fn ranked_snapshot(
    graph: &crate::index::DenseGraph<'_>,
    router: usize,
    ranked: &[(u64, Id, usize)],
) -> Vec<RankedCandidate> {
    let mut snapshot: Vec<_> = ranked
        .iter()
        .map(|&(hash, id, edge)| RankedCandidate {
            hash,
            router: id,
            link: graph.hops[router][edge].link,
        })
        .collect();
    snapshot.sort();
    snapshot
}

impl RoutingWorkspace {
    fn new(size: usize) -> Self {
        Self {
            parents: vec![vec![]; size],
            point_hops: vec![usize::MAX; size],
            dag_cap: vec![0; size],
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
        self.dag_cap.fill(0);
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

    /// Compute bottom-up effective pointing-DAG capacities `dag_cap[u]` and apply
    /// capacity-proportional integer weights (`1..=max_weight`) to `self.parents[u]`.
    fn compute_dag_capacities(
        &mut self,
        graph: &crate::index::DenseGraph<'_>,
        link_meta: &BTreeMap<Id, (u64, u64)>,
        t: usize,
        max_weight: u8,
    ) {
        let cap_of =
            |link_id: Id| -> u64 { link_meta.get(&link_id).map_or(1000, |&(cap, _)| cap).max(1) };
        self.dag_cap.fill(0);
        self.dag_cap[t] = u64::MAX / 4;
        loop {
            let mut progress = false;
            for u in 0..graph.ids.len() {
                if self.dag_cap[u] > 0 || self.parents[u].is_empty() {
                    continue;
                }
                let mut sum = 0u64;
                let mut ready = true;
                for hop in &self.parents[u] {
                    let v = graph.indices[&hop.neighbor];
                    if self.dag_cap[v] == 0 {
                        ready = false;
                        break;
                    }
                    sum = sum.saturating_add(cap_of(hop.link).min(self.dag_cap[v]));
                }
                if ready {
                    self.dag_cap[u] = sum.max(1);
                    progress = true;
                }
            }
            if !progress {
                break;
            }
        }
        let mw = (max_weight.max(1)) as u128;
        for u in 0..graph.ids.len() {
            if self.parents[u].len() <= 1 {
                continue;
            }
            let raw: Vec<u64> = self.parents[u]
                .iter()
                .map(|hop| {
                    let v = graph.indices[&hop.neighbor];
                    self.dag_cap[v].max(1)
                })
                .collect();
            let min_c = raw.iter().copied().min().unwrap_or(1);
            let max_c = raw.iter().copied().max().unwrap_or(1).max(1);
            if min_c == max_c {
                for hop in &mut self.parents[u] {
                    hop.weight = 1;
                }
            } else {
                for (hop, c) in self.parents[u].iter_mut().zip(raw) {
                    let scaled = ((c as u128)
                        .saturating_mul(mw)
                        .saturating_add((max_c as u128) / 2)
                        / (max_c as u128))
                        .clamp(1, mw) as u32;
                    hop.weight = scaled;
                }
                self.parents[u].sort();
            }
        }
    }

    fn wcmp_updown(
        &mut self,
        graph: &crate::index::DenseGraph<'_>,
        link_meta: &BTreeMap<Id, (u64, u64)>,
        tiers: &[usize],
        t: usize,
    ) {
        self.clear_parents();
        self.bfs.run(graph, [t]);
        let n = graph.ids.len();
        let cap_of =
            |link_id: Id| -> u64 { link_meta.get(&link_id).map_or(1000, |&(cap, _)| cap).max(1) };
        let max_tier = tiers
            .iter()
            .copied()
            .filter(|&tr| tr != usize::MAX)
            .max()
            .unwrap_or(0);

        let mut down_cap = vec![0u64; n];
        down_cap[t] = u64::MAX / 4;
        for tier in 1..=max_tier {
            for u in 0..n {
                if tiers[u] != tier {
                    continue;
                }
                let mut cap = 0u64;
                for (&v, hop) in graph.neighbors[u].iter().zip(graph.hops[u]) {
                    if tiers[v] < tier && down_cap[v] > 0 {
                        cap = cap.saturating_add(cap_of(hop.link).min(down_cap[v]));
                    }
                }
                down_cap[u] = cap;
            }
        }

        let mut updown_cap = vec![0u64; n];
        for tier in (0..=max_tier).rev() {
            for u in 0..n {
                if tiers[u] != tier {
                    continue;
                }
                if down_cap[u] > 0 {
                    updown_cap[u] = down_cap[u];
                } else {
                    let mut cap = 0u64;
                    for (&v, hop) in graph.neighbors[u].iter().zip(graph.hops[u]) {
                        if tiers[v] > tier && tiers[v] != usize::MAX && updown_cap[v] > 0 {
                            cap = cap.saturating_add(cap_of(hop.link).min(updown_cap[v]));
                        }
                    }
                    updown_cap[u] = cap;
                }
            }
        }

        for u in 0..n {
            if u == t || self.bfs.distances[u] == usize::MAX {
                continue;
            }
            let r_tier = tiers[u];
            let mut cands: Vec<(Nexthop, u64)> = Vec::new();
            if down_cap[u] > 0 {
                for (&v, hop) in graph.neighbors[u].iter().zip(graph.hops[u]) {
                    if tiers[v] < r_tier && down_cap[v] > 0 {
                        cands.push((hop.clone(), down_cap[v]));
                    }
                }
            } else if updown_cap[u] > 0 {
                for (&v, hop) in graph.neighbors[u].iter().zip(graph.hops[u]) {
                    if tiers[v] > r_tier && tiers[v] != usize::MAX && updown_cap[v] > 0 {
                        cands.push((hop.clone(), updown_cap[v]));
                    }
                }
            } else {
                // Dead-end switch with zero up/down paths (e.g., damaged spine never
                // entered by up/down traffic, or pod severed from destination):
                // fall back to loop-free shortest path so global reachability holds.
                let du = self.bfs.distances[u];
                for (&v, hop) in graph.neighbors[u].iter().zip(graph.hops[u]) {
                    if self.bfs.distances[v].checked_add(1) == Some(du) {
                        cands.push((hop.clone(), 1));
                    }
                }
            }
            let min_c = cands.iter().map(|(_, c)| *c).min().unwrap_or(1);
            let max_c = cands.iter().map(|(_, c)| *c).max().unwrap_or(1).max(1);
            for (mut hop, c) in cands {
                hop.weight = if min_c == max_c {
                    1
                } else {
                    ((c as u128)
                        .saturating_mul(252)
                        .saturating_add((max_c as u128) / 2)
                        / (max_c as u128))
                        .clamp(1, 252) as u32
                };
                self.parents[u].push(hop);
            }
            self.parents[u].sort();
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

    fn spf_capped(
        &mut self,
        graph: &crate::index::DenseGraph<'_>,
        t: usize,
        seed: u64,
        max_fanout: Option<usize>,
    ) {
        self.clear_parents();
        self.bfs.run(graph, [t]);
        let destination = graph.ids[t] as u64;
        for (u, &distance) in self.bfs.distances.iter().enumerate() {
            if distance == usize::MAX || u == t {
                continue;
            }
            if let Some(limit) = max_fanout {
                self.ranked.clear();
                for (edge, &v) in graph.neighbors[u].iter().enumerate() {
                    if self.bfs.distances[v].checked_add(1) == Some(distance) {
                        self.ranked.push((
                            hash(
                                seed,
                                &[
                                    destination,
                                    graph.ids[u] as u64,
                                    graph.ids[v] as u64,
                                    0x5bf0_da60,
                                ],
                            ),
                            graph.ids[v],
                            edge,
                        ));
                    }
                }
                keep_best(&mut self.ranked, limit);
                self.parents[u].extend(
                    self.ranked
                        .iter()
                        .map(|&(_, _, edge)| graph.hops[u][edge].clone()),
                );
                self.parents[u].sort();
            } else {
                for (&v, hop) in graph.neighbors[u].iter().zip(graph.hops[u]) {
                    if self.bfs.distances[v].checked_add(1) == Some(distance) {
                        self.parents[u].push(hop.clone());
                    }
                }
            }
        }
    }

    fn slack1_dag(
        &mut self,
        graph: &crate::index::DenseGraph<'_>,
        t: usize,
        seed: u64,
        max_fanout: Option<usize>,
    ) {
        self.clear_parents();
        self.bfs.run(graph, [t]);
        let destination = graph.ids[t] as u64;
        let is_anchor = |node: usize| -> bool {
            let d = self.bfs.distances[node];
            d >= 2 && (hash(seed, &[destination, graph.ids[node] as u64, 0x51ac_1da6]) & 1 == 0)
        };
        for (u, &distance) in self.bfs.distances.iter().enumerate() {
            if distance == usize::MAX || u == t {
                continue;
            }
            let allow_lateral = distance >= 2 && !is_anchor(u);
            if let Some(limit) = max_fanout {
                self.ranked.clear();
                for (edge, &v) in graph.neighbors[u].iter().enumerate() {
                    let dv = self.bfs.distances[v];
                    if dv.checked_add(1) == Some(distance)
                        || (allow_lateral && dv == distance && is_anchor(v))
                    {
                        self.ranked.push((
                            hash(
                                seed,
                                &[
                                    destination,
                                    graph.ids[u] as u64,
                                    graph.ids[v] as u64,
                                    0x51ac_1ca9,
                                ],
                            ),
                            graph.ids[v],
                            edge,
                        ));
                    }
                }
                keep_best(&mut self.ranked, limit);
                self.parents[u].extend(
                    self.ranked
                        .iter()
                        .map(|&(_, _, edge)| graph.hops[u][edge].clone()),
                );
                self.parents[u].sort();
            } else {
                for (&v, hop) in graph.neighbors[u].iter().zip(graph.hops[u]) {
                    let dv = self.bfs.distances[v];
                    if dv.checked_add(1) == Some(distance)
                        || (allow_lateral && dv == distance && is_anchor(v))
                    {
                        self.parents[u].push(hop.clone());
                    }
                }
                self.parents[u].sort();
            }
        }
    }

    fn balanced_spf_dag(
        &mut self,
        graph: &crate::index::DenseGraph<'_>,
        t: usize,
        seed: u64,
        max_fanout: Option<usize>,
    ) {
        self.clear_parents();
        self.bfs.run(graph, [t]);
        let n = graph.ids.len();
        let destination = graph.ids[t] as u64;
        let max_dist = self
            .bfs
            .distances
            .iter()
            .copied()
            .filter(|&d| d != usize::MAX)
            .max()
            .unwrap_or(0);
        let mut shells: Vec<Vec<usize>> = vec![vec![]; max_dist + 1];
        for (u, &d) in self.bfs.distances.iter().enumerate() {
            if d != usize::MAX && u != t {
                shells[d].push(u);
            }
        }
        let mut indegree = vec![0usize; n];
        for (d, shell) in shells.iter_mut().enumerate().skip(1) {
            shell.sort_by_key(|&u| {
                (
                    hash(seed, &[destination, graph.ids[u] as u64, 0xba1a_ced0]),
                    graph.ids[u],
                )
            });
            for &u in shell.iter() {
                let mut cands: Vec<(usize, u64, Id, usize)> = Vec::new();
                for (edge, &v) in graph.neighbors[u].iter().enumerate() {
                    if self.bfs.distances[v].checked_add(1) == Some(d) {
                        cands.push((
                            indegree[v],
                            hash(
                                seed,
                                &[
                                    destination,
                                    graph.ids[u] as u64,
                                    graph.ids[v] as u64,
                                    0xba1a_ced1,
                                ],
                            ),
                            graph.ids[v],
                            edge,
                        ));
                    }
                }
                if let Some(limit) = max_fanout {
                    if cands.len() > limit {
                        cands.select_nth_unstable(limit);
                        cands.truncate(limit);
                    }
                }
                for &(_, _, _, edge) in &cands {
                    let v = graph.neighbors[u][edge];
                    indegree[v] += 1;
                    self.parents[u].push(graph.hops[u][edge].clone());
                }
                self.parents[u].sort();
            }
        }
    }

    fn mara_dag(
        &mut self,
        graph: &crate::index::DenseGraph<'_>,
        t: usize,
        seed: u64,
        max_fanout: Option<usize>,
        shortest_first: bool,
    ) {
        self.clear_parents();
        self.bfs.run(graph, [t]);
        let n = graph.ids.len();
        let destination = graph.ids[t] as u64;
        let component = graph.components[t];
        let mut placed = vec![false; n];
        let mut rank = vec![usize::MAX; n];
        let mut adj_placed = vec![0usize; n];
        let mut order: Vec<usize> = Vec::with_capacity(n);

        placed[t] = true;
        rank[t] = 0;
        order.push(t);
        for &v in &graph.neighbors[t] {
            adj_placed[v] += 1;
        }
        let comp_size = (0..n).filter(|&u| graph.components[u] == component).count();
        for step in 1..comp_size {
            let mut best: Option<usize> = None;
            let mut best_key = (usize::MAX, 0usize, u64::MAX, Id::MAX);
            for u in 0..n {
                if placed[u] || graph.components[u] != component || adj_placed[u] == 0 {
                    continue;
                }
                let h = hash(seed, &[destination, graph.ids[u] as u64, 0xaa4a_0001]);
                let key = if shortest_first {
                    (
                        self.bfs.distances[u],
                        usize::MAX - adj_placed[u],
                        h,
                        graph.ids[u],
                    )
                } else {
                    (
                        usize::MAX - adj_placed[u],
                        self.bfs.distances[u],
                        h,
                        graph.ids[u],
                    )
                };
                if best.is_none() || key < best_key {
                    best = Some(u);
                    best_key = key;
                }
            }
            let Some(u) = best else {
                break;
            };
            placed[u] = true;
            rank[u] = step;
            order.push(u);
            for &v in &graph.neighbors[u] {
                if !placed[v] {
                    adj_placed[v] += 1;
                }
            }
        }
        for &u in order.iter().skip(1) {
            let mut cands: Vec<(usize, usize, u64, Id, usize)> = Vec::new();
            for (edge, &v) in graph.neighbors[u].iter().enumerate() {
                if rank[v] < rank[u] {
                    cands.push((
                        self.bfs.distances[v],
                        rank[v],
                        hash(
                            seed,
                            &[
                                destination,
                                graph.ids[u] as u64,
                                graph.ids[v] as u64,
                                0xaa4a_0002,
                            ],
                        ),
                        graph.ids[v],
                        edge,
                    ));
                }
            }
            if let Some(limit) = max_fanout {
                if cands.len() > limit {
                    cands.select_nth_unstable(limit);
                    cands.truncate(limit);
                }
            }
            for &(_, _, _, _, edge) in &cands {
                self.parents[u].push(graph.hops[u][edge].clone());
            }
            self.parents[u].sort();
        }
    }

    #[allow(clippy::too_many_arguments)]
    fn weighted_spf_dag(
        &mut self,
        graph: &crate::index::DenseGraph<'_>,
        link_meta: &BTreeMap<Id, (u64, u64)>,
        max_cap: u64,
        t: usize,
        seed: u64,
        max_fanout: Option<usize>,
        metric: LinkMetric,
    ) {
        use std::cmp::Reverse;
        use std::collections::BinaryHeap;

        self.clear_parents();
        let n = graph.ids.len();
        let destination = graph.ids[t] as u64;
        let edge_cost = |link_id: Id| -> u64 {
            let (cap, lat) = link_meta.get(&link_id).copied().unwrap_or((1000, 1));
            match metric {
                LinkMetric::Latency => lat.max(1),
                LinkMetric::InverseCapacity => {
                    let scale = (max_cap.max(1) as u128).saturating_mul(1000);
                    (scale / (cap.max(1) as u128)).max(1).min(u64::MAX as u128) as u64
                }
            }
        };
        let mut dist = vec![u64::MAX; n];
        let mut heap: BinaryHeap<Reverse<(u64, usize)>> = BinaryHeap::new();
        dist[t] = 0;
        heap.push(Reverse((0, t)));
        while let Some(Reverse((d, u))) = heap.pop() {
            if d != dist[u] {
                continue;
            }
            for (&v, hop) in graph.neighbors[u].iter().zip(graph.hops[u]) {
                let nd = d.saturating_add(edge_cost(hop.link));
                if nd < dist[v] {
                    dist[v] = nd;
                    heap.push(Reverse((nd, v)));
                }
            }
        }
        for u in 0..n {
            if u == t || dist[u] == u64::MAX {
                continue;
            }
            let mut cands: Vec<(u64, Id, usize)> = Vec::new();
            for (edge, (&v, hop)) in graph.neighbors[u].iter().zip(graph.hops[u]).enumerate() {
                if dist[v] != u64::MAX && dist[v].saturating_add(edge_cost(hop.link)) == dist[u] {
                    cands.push((
                        hash(
                            seed,
                            &[
                                destination,
                                graph.ids[u] as u64,
                                graph.ids[v] as u64,
                                0xde1a_0001,
                            ],
                        ),
                        graph.ids[v],
                        edge,
                    ));
                }
            }
            if let Some(limit) = max_fanout {
                keep_best(&mut cands, limit);
            }
            for &(_, _, edge) in &cands {
                self.parents[u].push(graph.hops[u][edge].clone());
            }
            self.parents[u].sort();
        }
    }

    fn harmonic_dag(
        &mut self,
        graph: &crate::index::DenseGraph<'_>,
        link_meta: &BTreeMap<Id, (u64, u64)>,
        t: usize,
        seed: u64,
        max_fanout: Option<usize>,
        conductance_weighted: bool,
    ) {
        self.clear_parents();
        self.bfs.run(graph, [t]);
        let n = graph.ids.len();
        let destination = graph.ids[t] as u64;
        let component = graph.components[t];

        let mut comp_idx = vec![usize::MAX; n];
        let mut comp_nodes = Vec::new();
        for (u, slot) in comp_idx.iter_mut().enumerate().take(n) {
            if u != t && graph.components[u] == component {
                *slot = comp_nodes.len();
                comp_nodes.push(u);
            }
        }
        let m = comp_nodes.len();
        if m == 0 {
            return;
        }
        let cond_raw = |link_id: Id| -> f64 {
            if !conductance_weighted {
                return 1.0;
            }
            let (cap, lat) = link_meta.get(&link_id).copied().unwrap_or((1000, 1));
            (cap.max(1) as f64) / (lat.max(1) as f64)
        };
        let mut mean_cond = 0.0f64;
        let mut edge_cnt = 0usize;
        for &u in &comp_nodes {
            for hop in graph.hops[u] {
                mean_cond += cond_raw(hop.link);
                edge_cnt += 1;
            }
        }
        let norm = if edge_cnt > 0 && mean_cond > 0.0 {
            edge_cnt as f64 / mean_cond
        } else {
            1.0
        };
        let cond = |link_id: Id| -> f64 { (cond_raw(link_id) * norm).max(1e-9) };

        let mut diag = vec![0.0f64; m];
        let mut adj_c: Vec<Vec<(usize, f64)>> = vec![vec![]; m];
        for (iu, &u) in comp_nodes.iter().enumerate() {
            let mut sum_g = 0.0f64;
            for (&v, hop) in graph.neighbors[u].iter().zip(graph.hops[u]) {
                let g = cond(hop.link);
                sum_g += g;
                let iv = comp_idx[v];
                if iv != usize::MAX {
                    adj_c[iu].push((iv, g));
                }
            }
            diag[iu] = sum_g.max(1e-9);
        }

        // Solve L_{!t} * phi = 1 with Jacobi-preconditioned Conjugate Gradient.
        let mut x = vec![0.0f64; m];
        let mut r = vec![1.0f64; m];
        let mut z: Vec<f64> = (0..m).map(|i| r[i] / diag[i]).collect();
        let mut p = z.clone();
        let mut ap = vec![0.0f64; m];
        let mut rz: f64 = r.iter().zip(&z).map(|(a, b)| a * b).sum();
        let max_iter = (m * 4).clamp(64, 2000);
        for _ in 0..max_iter {
            let max_r = r.iter().fold(0.0f64, |acc, &v| acc.max(v.abs()));
            if max_r < 1e-10 || rz <= 1e-30 {
                break;
            }
            for i in 0..m {
                let mut val = diag[i] * p[i];
                for &(j, g) in &adj_c[i] {
                    val -= g * p[j];
                }
                ap[i] = val;
            }
            let pap: f64 = p.iter().zip(&ap).map(|(a, b)| a * b).sum();
            if pap <= 1e-30 {
                break;
            }
            let alpha = rz / pap;
            for i in 0..m {
                x[i] += alpha * p[i];
                r[i] -= alpha * ap[i];
                z[i] = r[i] / diag[i];
            }
            let rz_new: f64 = r.iter().zip(&z).map(|(a, b)| a * b).sum();
            let beta = rz_new / rz;
            for i in 0..m {
                p[i] = z[i] + beta * p[i];
            }
            rz = rz_new;
        }
        let mut phi = vec![f64::INFINITY; n];
        phi[t] = 0.0;
        for (iu, &u) in comp_nodes.iter().enumerate() {
            phi[u] = x[iu];
        }
        for &u in &comp_nodes {
            let pu = phi[u];
            let mut cands: Vec<(u64, u64, Id, usize)> = Vec::new();
            for (edge, (&v, hop)) in graph.neighbors[u].iter().zip(graph.hops[u]).enumerate() {
                let pv = phi[v];
                if pv < pu {
                    let current = cond(hop.link) * (pu - pv);
                    let rev_bits = (!current.to_bits()) ^ 0x8000_0000_0000_0000;
                    cands.push((
                        rev_bits,
                        hash(
                            seed,
                            &[
                                destination,
                                graph.ids[u] as u64,
                                graph.ids[v] as u64,
                                0x4a4a_0001,
                            ],
                        ),
                        graph.ids[v],
                        edge,
                    ));
                }
            }
            if cands.is_empty() {
                for (edge, &v) in graph.neighbors[u].iter().enumerate() {
                    if self.bfs.distances[v].checked_add(1) == Some(self.bfs.distances[u]) {
                        cands.push((0, 0, graph.ids[v], edge));
                    }
                }
            }
            if let Some(limit) = max_fanout {
                if cands.len() > limit {
                    cands.select_nth_unstable(limit);
                    cands.truncate(limit);
                }
            }
            for &(_, _, _, edge) in &cands {
                self.parents[u].push(graph.hops[u][edge].clone());
            }
            self.parents[u].sort();
        }
    }

    fn drain_rank_dag(
        &mut self,
        graph: &crate::index::DenseGraph<'_>,
        t: usize,
        seed: u64,
        drained_routers: &[Id],
        max_fanout: Option<usize>,
    ) {
        use std::collections::VecDeque;

        self.clear_parents();
        let n = graph.ids.len();
        let destination = graph.ids[t] as u64;
        let mut is_drained = vec![false; n];
        for &rid in drained_routers {
            if let Some(&idx) = graph.indices.get(&rid) {
                if idx != t {
                    is_drained[idx] = true;
                }
            }
        }
        let mut dist_healthy = vec![usize::MAX; n];
        let mut q = VecDeque::with_capacity(n);
        dist_healthy[t] = 0;
        q.push_back(t);
        while let Some(u) = q.pop_front() {
            let nd = dist_healthy[u] + 1;
            for &v in &graph.neighbors[u] {
                if !is_drained[v] && dist_healthy[v] == usize::MAX {
                    dist_healthy[v] = nd;
                    q.push_back(v);
                }
            }
        }
        self.bfs.run(graph, [t]);
        let rank_of = |u: usize| -> (u8, usize) {
            if dist_healthy[u] != usize::MAX {
                (0, dist_healthy[u])
            } else {
                (1, self.bfs.distances[u])
            }
        };
        for u in 0..n {
            if u == t || self.bfs.distances[u] == usize::MAX {
                continue;
            }
            let ru = rank_of(u);
            let mut cands: Vec<((u8, usize), u64, Id, usize)> = Vec::new();
            for (edge, &v) in graph.neighbors[u].iter().enumerate() {
                if self.bfs.distances[v] == usize::MAX {
                    continue;
                }
                let rv = rank_of(v);
                let eligible = if ru.0 == 0 {
                    rv.0 == 0 && rv.1.checked_add(1) == Some(ru.1)
                } else {
                    self.bfs.distances[v].checked_add(1) == Some(self.bfs.distances[u])
                };
                if eligible && rv < ru {
                    cands.push((
                        rv,
                        hash(
                            seed,
                            &[
                                destination,
                                graph.ids[u] as u64,
                                graph.ids[v] as u64,
                                0xd4a1_0001,
                            ],
                        ),
                        graph.ids[v],
                        edge,
                    ));
                }
            }
            if let Some(limit) = max_fanout {
                if cands.len() > limit {
                    cands.select_nth_unstable(limit);
                    cands.truncate(limit);
                }
            }
            for &(_, _, _, edge) in &cands {
                self.parents[u].push(graph.hops[u][edge].clone());
            }
            self.parents[u].sort();
        }
    }

    #[allow(clippy::too_many_arguments)]
    fn srlg_diverse_dag(
        &mut self,
        graph: &crate::index::DenseGraph<'_>,
        t: usize,
        seed: u64,
        domain_count: u32,
        failure_domains: &BTreeMap<Id, u32>,
        max_fanout: Option<usize>,
        allow_slack1: bool,
    ) {
        self.clear_parents();
        self.bfs.run(graph, [t]);
        let n = graph.ids.len();
        let destination = graph.ids[t] as u64;
        let dom_of = |v: usize| -> u32 {
            let id = graph.ids[v];
            failure_domains
                .get(&id)
                .copied()
                .unwrap_or(id % domain_count.max(1))
        };
        let is_anchor = |node: usize| -> bool {
            let d = self.bfs.distances[node];
            d >= 2 && (hash(seed, &[destination, graph.ids[node] as u64, 0x51ac_1da6]) & 1 == 0)
        };
        for u in 0..n {
            let d = self.bfs.distances[u];
            if u == t || d == usize::MAX {
                continue;
            }
            let allow_lat = allow_slack1 && d >= 2 && !is_anchor(u);
            let mut by_dom: BTreeMap<u32, Vec<(usize, u64, Id, usize)>> = BTreeMap::new();
            for (edge, &v) in graph.neighbors[u].iter().enumerate() {
                let dv = self.bfs.distances[v];
                if dv.checked_add(1) == Some(d) || (allow_lat && dv == d && is_anchor(v)) {
                    by_dom.entry(dom_of(v)).or_default().push((
                        dv,
                        hash(
                            seed,
                            &[
                                destination,
                                graph.ids[u] as u64,
                                graph.ids[v] as u64,
                                0x5419_0001,
                            ],
                        ),
                        graph.ids[v],
                        edge,
                    ));
                }
            }
            for list in by_dom.values_mut() {
                list.sort_unstable();
            }
            let mut dom_order: Vec<(usize, u64, u32)> = by_dom
                .iter()
                .map(|(&dom, list)| (list[0].0, list[0].1, dom))
                .collect();
            dom_order.sort_unstable();

            let limit = max_fanout.unwrap_or(usize::MAX);
            let mut round = 0usize;
            while self.parents[u].len() < limit {
                let mut added = false;
                for &(_, _, dom) in &dom_order {
                    if self.parents[u].len() >= limit {
                        break;
                    }
                    if let Some(&(_, _, _, edge)) = by_dom[&dom].get(round) {
                        self.parents[u].push(graph.hops[u][edge].clone());
                        added = true;
                    }
                }
                if !added {
                    break;
                }
                round += 1;
            }
            self.parents[u].sort();
        }
    }

    fn pointing(
        &mut self,
        graph: &crate::index::DenseGraph<'_>,
        t: usize,
        seed: u64,
        params: Params,
        count: usize,
        construction: &mut Construction<'_>,
    ) -> Result<DestinationLevels, CalculationError> {
        let policy = construction.policy;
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
        let mut waypoints: Vec<Vec<Id>> =
            vec![self.frontier.iter().map(|&u| graph.ids[u]).collect()];
        construction.record(|| ConstructionEvent::Frontier {
            destination,
            level: 0,
            routers: waypoints[0].clone(),
        });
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
                construction.record(|| ConstructionEvent::Candidates {
                    destination,
                    router: graph.ids[parent],
                    stage: "waypoint".into(),
                    level: Some(level),
                    limit: params.p,
                    ranked: ranked_snapshot(graph, parent, &self.ranked),
                });
                if self.ranked.len() < params.p && policy == ConstructionPolicy::Strict {
                    return Err(unsupported(
                        destination,
                        Some(graph.ids[parent]),
                        "insufficient waypoint candidates",
                    ));
                }
                if self.ranked.len() < params.p {
                    construction.diagnostics.push(format!("bounded-small-v1 destination={destination} parent={} level={level} requested_p={} achieved_p={}", graph.ids[parent], params.p, self.ranked.len()));
                }
                keep_best(&mut self.ranked, params.p);
                construction.record(|| ConstructionEvent::Selected {
                    destination,
                    router: graph.ids[parent],
                    stage: "waypoint".into(),
                    level: Some(level),
                    ranked: ranked_snapshot(graph, parent, &self.ranked),
                });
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
            if self.next.is_empty() && policy == ConstructionPolicy::BoundedSmallV1 {
                construction.diagnostics.push(format!("bounded-small-v1 destination={destination} requested_levels={count} achieved_levels={} stop=empty_frontier", waypoints.len() - 1));
                construction.record(|| ConstructionEvent::EmptyFrontier {
                    destination,
                    attempted_level: level,
                });
                break;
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
            construction.record(|| ConstructionEvent::Frontier {
                destination,
                level,
                routers: waypoints.last().unwrap().clone(),
            });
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
        construction.record(|| ConstructionEvent::Rings {
            destination,
            waypoints: waypoints.clone(),
            inner: inner.iter().map(|&u| graph.ids[u]).collect(),
            outer: outer.iter().map(|&u| graph.ids[u]).collect(),
        });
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
                    3 => self.level[v] == waypoints.len() - 1,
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
            construction.record(|| ConstructionEvent::Candidates {
                destination,
                router: graph.ids[u],
                stage: "pointing".into(),
                level: (level < usize::MAX - 1).then_some(level),
                limit: params.h,
                ranked: ranked_snapshot(graph, u, &self.ranked),
            });
            if self.ranked.is_empty() {
                return Err(unsupported(
                    destination,
                    Some(graph.ids[u]),
                    "empty pointing group",
                ));
            }
            keep_best(&mut self.ranked, params.h);
            construction.record(|| ConstructionEvent::Selected {
                destination,
                router: graph.ids[u],
                stage: "pointing".into(),
                level: (level < usize::MAX - 1).then_some(level),
                ranked: ranked_snapshot(graph, u, &self.ranked),
            });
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
    calculate_with_policy(topology, hosts, seed, strategy, ConstructionPolicy::Strict)
}

pub fn calculate_with_policy(
    topology: &Topology,
    hosts: &[Host],
    seed: u64,
    strategy: &Strategy,
    policy: ConstructionPolicy,
) -> Result<Calculation, CalculationError> {
    calculate_observed(topology, hosts, seed, strategy, policy, &mut None)
}

/// Unbounded diagnostic capture intended for small counterexamples, not the
/// production path. No wall clock or extra random decisions are introduced.
pub fn calculate_traced(
    topology: &Topology,
    hosts: &[Host],
    seed: u64,
    strategy: &Strategy,
    policy: ConstructionPolicy,
) -> TracedCalculation {
    let mut events = Some(Vec::new());
    let result = calculate_observed(topology, hosts, seed, strategy, policy, &mut events);
    let mut events = events.unwrap();
    if let Err(error) = &result {
        events.push(ConstructionEvent::Rejected {
            error: error.clone(),
        });
    }
    TracedCalculation {
        version: 1,
        result,
        events,
    }
}

fn calculate_observed(
    topology: &Topology,
    hosts: &[Host],
    seed: u64,
    strategy: &Strategy,
    policy: ConstructionPolicy,
    trace: &mut Option<Vec<ConstructionEvent>>,
) -> Result<Calculation, CalculationError> {
    if let Strategy::ChernoffReweight {
        base,
        sketches,
        max_weight,
        prune_subquantum,
        resolved,
    } = strategy
    {
        if *max_weight == 0 {
            return Err(invalid("chernoff_reweight max_weight must be in 1..=255"));
        }
        let mut calc = calculate_observed(topology, hosts, seed, base, policy, trace)?;
        if !resolved.is_empty() {
            apply_resolved_group_weights(&mut calc.forwarding, resolved, *max_weight)?;
        } else {
            reweight_forwarding_chernoff(
                topology,
                hosts,
                &mut calc.forwarding,
                sketches,
                *max_weight,
                *prune_subquantum,
                seed,
            )?;
        }
        return Ok(calc);
    }
    topology.validate(hosts)?;
    let g = topology.graph();
    let (count, spray_weights) = match strategy.spray_config() {
        Some((PointingDag::WaypointRings { params }, weights))
            if policy == ConstructionPolicy::BoundedSmallV1 && params.levels == Some(0) =>
        {
            weights.validate()?;
            if params.p == 0 || params.h == 0 || params.design_degree == 0 {
                return Err(invalid("p, h, design_degree must be positive"));
            }
            (0, weights)
        }
        Some((dag, weights)) => {
            weights.validate()?;
            (dag.validate(topology.routers.len())?, weights)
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
    let link_meta: BTreeMap<Id, (u64, u64)> = topology
        .links
        .iter()
        .map(|l| (l.id, (l.capacity, l.latency)))
        .collect();
    let max_link_cap = topology
        .links
        .iter()
        .map(|l| l.capacity)
        .max()
        .unwrap_or(1000);
    let mut levels = vec![];
    let mut warnings = vec![];
    {
        let graph = crate::index::DenseGraph::new(&g);
        let mut workspace = RoutingWorkspace::new(graph.ids.len());
        let wcmp_tiers: Vec<usize> = if matches!(strategy, Strategy::Wcmp) {
            let host_seeds: Vec<usize> = attached
                .keys()
                .filter_map(|r| graph.indices.get(r).copied())
                .collect();
            workspace.bfs.run(&graph, host_seeds);
            workspace.bfs.distances.clone()
        } else {
            vec![]
        };
        // Deduplicate by structural `(interface, hop_excess, cap_key)` signature so
        // group IDs in `SPRAY_TABLE` remain invariant across live `decay` updates
        // and `ReconcilePlan` emits only `PutGroup`.
        type SpraySig = Vec<(Id, usize, u64)>;
        let mut spray_dedup: Vec<BTreeMap<SpraySig, u64>> = vec![BTreeMap::new(); graph.ids.len()];
        let mut next_spray_id = vec![spray_id_base; graph.ids.len()];
        // Process destinations in external ID order, including deterministic errors.
        // Reuse parent scratch; retain each group once in a compact shared slice.
        // Multiple hosts on one router share both calculation and group storage.
        for (destination, hosts) in attached {
            let last_up = hosts.iter().rposition(|(_, up)| *up);
            if last_up.is_some() {
                let t = graph.indices[&destination];
                match strategy.spray_config() {
                    Some((PointingDag::WaypointRings { params }, _)) => {
                        levels.push(workspace.pointing(
                            &graph,
                            t,
                            seed,
                            params,
                            count,
                            &mut Construction {
                                policy,
                                diagnostics: &mut warnings,
                                trace,
                            },
                        )?);
                    }
                    Some((PointingDag::ShortestPathDag { max_fanout }, _)) => {
                        workspace.spf_capped(&graph, t, seed, max_fanout);
                    }
                    Some((PointingDag::Slack1Dag { max_fanout }, _)) => {
                        workspace.slack1_dag(&graph, t, seed, max_fanout);
                    }
                    Some((PointingDag::BalancedSpfDag { max_fanout }, _)) => {
                        workspace.balanced_spf_dag(&graph, t, seed, max_fanout);
                    }
                    Some((
                        PointingDag::MaraDag {
                            max_fanout,
                            shortest_first,
                        },
                        _,
                    )) => {
                        workspace.mara_dag(&graph, t, seed, max_fanout, shortest_first);
                    }
                    Some((PointingDag::WeightedSpfDag { max_fanout, metric }, _)) => {
                        workspace.weighted_spf_dag(
                            &graph,
                            &link_meta,
                            max_link_cap,
                            t,
                            seed,
                            max_fanout,
                            metric,
                        );
                    }
                    Some((
                        PointingDag::HarmonicDag {
                            max_fanout,
                            conductance_weighted,
                        },
                        _,
                    )) => {
                        workspace.harmonic_dag(
                            &graph,
                            &link_meta,
                            t,
                            seed,
                            max_fanout,
                            conductance_weighted,
                        );
                    }
                    Some((
                        PointingDag::DrainRankDag {
                            drained_routers,
                            max_fanout,
                        },
                        _,
                    )) => {
                        workspace.drain_rank_dag(&graph, t, seed, &drained_routers, max_fanout);
                    }
                    Some((
                        PointingDag::SrlgDiverseDag {
                            domain_count,
                            failure_domains,
                            max_fanout,
                            allow_slack1,
                        },
                        _,
                    )) => {
                        workspace.srlg_diverse_dag(
                            &graph,
                            t,
                            seed,
                            domain_count,
                            &failure_domains,
                            max_fanout,
                            allow_slack1,
                        );
                    }
                    None if matches!(strategy, Strategy::Wcmp) => {
                        workspace.wcmp_updown(&graph, &link_meta, &wcmp_tiers, t);
                    }
                    None => workspace.spf(&graph, t),
                }
                if strategy.spray_config().is_some() && spray_weights != SprayWeights::Uniform {
                    workspace.compute_point_hops(&graph, t);
                    if spray_weights.is_capacity_weighted() {
                        workspace.compute_dag_capacities(
                            &graph,
                            &link_meta,
                            t,
                            spray_weights.max_weight_budget(),
                        );
                    }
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
                    let drained_owned: Vec<Id> = match strategy.spray_config() {
                        Some((
                            PointingDag::DrainRankDag {
                                drained_routers, ..
                            },
                            _,
                        )) => drained_routers,
                        _ => vec![],
                    };
                    let drained_set: Option<&[Id]> =
                        (!drained_owned.is_empty()).then_some(drained_owned.as_slice());
                    let spray = if matches!(point, Action::Group { .. })
                        && strategy.spray_config().is_some()
                    {
                        let adj_all = &g.adj[&router];
                        let has_drained_neighbor = drained_set.is_some_and(|dr| {
                            adj_all
                                .iter()
                                .any(|h| h.neighbor != destination && dr.contains(&h.neighbor))
                        });
                        if spray_weights == SprayWeights::Uniform && !has_drained_neighbor {
                            fib.groups
                                .entry(0)
                                .or_insert_with(|| adj_all.as_slice().into());
                            Action::Group { id: 0 }
                        } else {
                            let id = *weighted_spray_id.get_or_insert_with(|| {
                                let filtered: Vec<Nexthop> = if let Some(dr) = drained_set {
                                    let keep: Vec<Nexthop> = adj_all
                                        .iter()
                                        .filter(|h| {
                                            h.neighbor == destination || !dr.contains(&h.neighbor)
                                        })
                                        .cloned()
                                        .collect();
                                    if keep.is_empty() {
                                        adj_all.clone()
                                    } else {
                                        keep
                                    }
                                } else {
                                    adj_all.clone()
                                };
                                let excesses: Vec<usize> = if spray_weights == SprayWeights::Uniform
                                {
                                    vec![0; filtered.len()]
                                } else {
                                    let hop_lens: Vec<usize> = filtered
                                        .iter()
                                        .map(|hop| {
                                            workspace.point_hops[graph.indices[&hop.neighbor]]
                                                .saturating_add(1)
                                        })
                                        .collect();
                                    let min_hops = hop_lens.iter().copied().min().unwrap_or(1);
                                    hop_lens
                                        .into_iter()
                                        .map(|len| len.saturating_sub(min_hops).min(8))
                                        .collect()
                                };
                                let caps: Vec<u64> = if spray_weights.is_capacity_weighted() {
                                    filtered
                                        .iter()
                                        .map(|hop| {
                                            workspace.dag_cap[graph.indices[&hop.neighbor]].max(1)
                                        })
                                        .collect()
                                } else {
                                    vec![1; filtered.len()]
                                };
                                let sig: Vec<(Id, usize, u64)> = filtered
                                    .iter()
                                    .zip(&excesses)
                                    .zip(&caps)
                                    .map(|((h, &ex), &cap)| (h.interface, ex, cap))
                                    .collect();
                                if let Some(&existing) = spray_dedup[u].get(&sig) {
                                    existing
                                } else {
                                    let computed = spray_weights
                                        .weights_for_excesses_and_caps(&excesses, &caps);
                                    let mut weighted: Vec<Nexthop> = filtered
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
                                    spray_dedup[u].insert(sig, alloc);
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

/// Validate and apply controller-resolved group weights against an already-verified base
/// `ForwardingState`. Rejects any nexthop not present in the base strategy's permitted group.
fn apply_resolved_group_weights(
    state: &mut ForwardingState,
    resolved: &[ResolvedGroupWeight],
    max_weight: u8,
) -> Result<(), CalculationError> {
    use std::collections::BTreeSet;

    let mut by_router: BTreeMap<Id, Vec<&ResolvedGroupWeight>> = BTreeMap::new();
    for entry in resolved {
        by_router.entry(entry.router).or_default().push(entry);
    }

    for (router, updates) in by_router {
        let Some(fib_shared) = state.routers.get_mut(&router) else {
            return Err(invalid("resolved weight references unknown router"));
        };
        let fib: &mut RouterFib = fib_shared;
        let mut next_gid = fib
            .groups
            .keys()
            .copied()
            .max()
            .unwrap_or(0)
            .saturating_add(1);
        let mut dedup: BTreeMap<Vec<Nexthop>, u64> = fib
            .groups
            .iter()
            .map(|(&gid, hops)| (hops.to_vec(), gid))
            .collect();

        for upd in updates {
            let old_gid = match fib.table(upd.context).get(&upd.dst_host).map(|e| &e.action) {
                Some(Action::Group { id }) => *id,
                _ => continue,
            };
            let Some(old_hops) = fib.groups.get(&old_gid).cloned() else {
                continue;
            };
            if upd.hops.is_empty() {
                return Err(invalid("resolved weight group must be non-empty"));
            }
            let mut new_hops: Vec<Nexthop> = Vec::with_capacity(upd.hops.len());
            for &(link, neighbor, weight) in &upd.hops {
                if weight == 0 || weight > max_weight as u32 {
                    return Err(invalid("resolved weight out of 1..=max_weight range"));
                }
                let Some(base_hop) = old_hops
                    .iter()
                    .find(|h| h.link == link && h.neighbor == neighbor)
                else {
                    return Err(invalid(
                        "resolved weight references nexthop outside verified base DAG",
                    ));
                };
                let mut h = base_hop.clone();
                h.weight = weight;
                new_hops.push(h);
            }
            new_hops.sort();
            if new_hops.as_slice() == old_hops.as_ref() {
                continue;
            }
            let gid = *dedup.entry(new_hops.clone()).or_insert_with(|| {
                let id = next_gid;
                next_gid = next_gid.saturating_add(1);
                fib.groups.insert(id, new_hops.as_slice().into());
                id
            });
            let table = match upd.context {
                Context::Spray => &mut fib.spray,
                Context::Pointing => &mut fib.pointing,
            };
            if let Some(entry) = table.get_mut(&upd.dst_host) {
                entry.action = Action::Group { id: gid };
            }
        }

        let mut used: BTreeSet<u64> = BTreeSet::new();
        for entry in fib.spray.values().chain(fib.pointing.values()) {
            if let Action::Group { id } = entry.action {
                used.insert(id);
            }
        }
        fib.groups.retain(|gid, _| used.contains(gid));
    }
    Ok(())
}

/// Optimize nexthop group weights of an already-calculated, verified `ForwardingState`
/// using zero-hyperparameter `Chernoff-MM` from 2-counter `(sum_d, sum_d2)` flow sketches.
fn reweight_forwarding_chernoff(
    topology: &Topology,
    hosts: &[Host],
    state: &mut ForwardingState,
    sketches: &[FlowSketchSpec],
    max_weight: u8,
    prune_subquantum: bool,
    seed: u64,
) -> Result<(), CalculationError> {
    use std::collections::BTreeSet;

    if sketches.is_empty() {
        return Ok(());
    }

    let g = topology.graph();
    let host_router: BTreeMap<Id, Id> = hosts.iter().map(|h| (h.id, h.router)).collect();

    // Map directed physical edges (link_id, from_router, to_router) -> edge_idx
    let mut edge_index: BTreeMap<(Id, Id, Id), usize> = BTreeMap::new();
    let mut edge_capacities: Vec<f64> = Vec::new();
    for (&u, hops) in &g.adj {
        for hop in hops {
            let key = (hop.link, u, hop.neighbor);
            if let std::collections::btree_map::Entry::Vacant(e) = edge_index.entry(key) {
                let cap = topology
                    .links
                    .iter()
                    .find(|l| l.id == hop.link)
                    .map_or(1.0, |l| l.capacity.max(1) as f64);
                let idx = edge_capacities.len();
                e.insert(idx);
                edge_capacities.push(cap);
            }
        }
    }

    // Group positive sketches by destination host
    let mut by_dst: BTreeMap<Id, Vec<(Id, chernoff_mm::FlowSketch, usize)>> = BTreeMap::new();
    for sk in sketches {
        if sk.sum_d == 0 || sk.sum_d2 == 0 {
            continue;
        }
        let Some(&dst_r) = host_router.get(&sk.dst_host) else {
            continue;
        };
        if sk.src_router == dst_r || !state.routers.contains_key(&sk.src_router) {
            continue;
        }
        by_dst.entry(sk.dst_host).or_default().push((
            sk.src_router,
            chernoff_mm::FlowSketch::from_moments(sk.sum_d as f64, sk.sum_d2 as f64),
            sk.elastic_streams.max(1) as usize,
        ));
    }
    if by_dst.is_empty() {
        return Ok(());
    }

    // Encode `(router, ctx)` as a compact state id `router * 2 + ctx_bit`
    let encode_state = |r: Id, ctx: Context| -> usize {
        (r as usize) * 2
            + match ctx {
                Context::Spray => 0,
                Context::Pointing => 1,
            }
    };

    let mut dag_arcs: Vec<chernoff_mm::DagArc> = Vec::new();
    let mut arc_meta: Vec<(Id, Id, Context, Id, Id)> = Vec::new(); // (dst_host, router, ctx, link, neighbor)
    let mut dag_demands: Vec<chernoff_mm::DagDemand> = Vec::new();

    for (&dst_host, src_list) in &by_dst {
        let dst_r = host_router[&dst_host];
        let mut visited: BTreeSet<(Id, Context)> = BTreeSet::new();
        let mut stack: Vec<(Id, Context)> = Vec::new();
        let mut valid_srcs: Vec<(Id, chernoff_mm::FlowSketch, usize)> = Vec::new();

        for &(src_r, sk, q_el) in src_list {
            // Only include pairs whose source has a Group route to dst_host
            if let Some(fib) = state.routers.get(&src_r) {
                if let Some(entry) = fib.spray.get(&dst_host) {
                    if matches!(entry.action, Action::Group { .. }) {
                        valid_srcs.push((src_r, sk, q_el));
                        stack.push((src_r, Context::Spray));
                    }
                }
            }
        }
        if valid_srcs.is_empty() {
            continue;
        }
        for (src_r, sk, q_el) in valid_srcs {
            dag_demands.push(chernoff_mm::DagDemand::with_elastic_streams(
                dst_host as usize,
                encode_state(src_r, Context::Spray),
                sk,
                q_el,
            ));
        }

        while let Some((u, ctx)) = stack.pop() {
            if u == dst_r || !visited.insert((u, ctx)) {
                continue;
            }
            let Some(fib) = state.routers.get(&u) else {
                continue;
            };
            let Some(entry) = fib.table(ctx).get(&dst_host) else {
                continue;
            };
            let Action::Group { id: gid } = entry.action else {
                continue;
            };
            let Some(hops) = fib.groups.get(&gid) else {
                continue;
            };
            for hop in hops.iter() {
                let Some(&e_idx) = edge_index.get(&(hop.link, u, hop.neighbor)) else {
                    continue;
                };
                let to_state = if hop.neighbor == dst_r {
                    None
                } else {
                    stack.push((hop.neighbor, Context::Pointing));
                    Some(encode_state(hop.neighbor, Context::Pointing))
                };
                dag_arcs.push(chernoff_mm::DagArc {
                    dst: dst_host as usize,
                    from_state: encode_state(u, ctx),
                    to_state,
                    edge: e_idx,
                });
                arc_meta.push((dst_host, u, ctx, hop.link, hop.neighbor));
            }
        }
    }

    if dag_arcs.is_empty() || dag_demands.is_empty() {
        return Ok(());
    }

    let prob = chernoff_mm::DagProblem {
        edge_capacities,
        arcs: dag_arcs,
        demands: dag_demands,
    };
    let cfg = chernoff_mm::ChernoffConfig {
        continuation_scales: vec![0.25, 1.0],
        stage_iters: 1,
        polish_iters: 4,
        multi_starts: 2,
        seed,
        elastic_slack_beta: chernoff_mm::DEFAULT_ELASTIC_SLACK_BETA,
    };
    let Ok(sol) = chernoff_mm::solve_dag_sketch(&prob, &cfg) else {
        // Fallback safely to the verified base forwarding state if LP fails numerically
        return Ok(());
    };

    // Collect optimized transition flows per (router, dst_host, ctx)
    type HopFlowMap = BTreeMap<(Id, Id), f64>;
    let mut state_flows: BTreeMap<(Id, Id, Context), HopFlowMap> = BTreeMap::new();
    for (idx, &(dst_host, router, ctx, link, neighbor)) in arc_meta.iter().enumerate() {
        *state_flows
            .entry((router, dst_host, ctx))
            .or_default()
            .entry((link, neighbor))
            .or_insert(0.0) += sol.arc_flows[idx].max(0.0);
    }

    let budget = max_weight as f64;
    let prune_cutoff = 0.5 / budget;

    // Install quantized 1..=max_weight groups per router and prune orphaned groups
    let mut per_router_updates: BTreeMap<Id, Vec<(Id, Context, HopFlowMap)>> = BTreeMap::new();
    for ((router, dst_host, ctx), flows) in state_flows {
        per_router_updates
            .entry(router)
            .or_default()
            .push((dst_host, ctx, flows));
    }

    for (router, updates) in per_router_updates {
        let Some(fib_shared) = state.routers.get_mut(&router) else {
            continue;
        };
        let fib: &mut RouterFib = fib_shared;
        let mut next_gid = fib
            .groups
            .keys()
            .copied()
            .max()
            .unwrap_or(0)
            .saturating_add(1);
        let mut dedup: BTreeMap<Vec<Nexthop>, u64> = fib
            .groups
            .iter()
            .map(|(&gid, hops)| (hops.to_vec(), gid))
            .collect();

        for (dst_host, ctx, flows) in updates {
            let old_gid = match fib.table(ctx).get(&dst_host).map(|e| &e.action) {
                Some(Action::Group { id }) => *id,
                _ => continue,
            };
            let Some(old_hops) = fib.groups.get(&old_gid).cloned() else {
                continue;
            };
            if old_hops.len() <= 1 {
                continue;
            }
            let raw: Vec<f64> = old_hops
                .iter()
                .map(|h| flows.get(&(h.link, h.neighbor)).copied().unwrap_or(0.0))
                .collect();
            let max_f = raw.iter().copied().fold(0.0f64, f64::max);
            if max_f <= 1e-12 {
                continue;
            }
            let mut new_hops: Vec<Nexthop> = Vec::with_capacity(old_hops.len());
            let mut argmax_idx = 0usize;
            for (k, &f) in raw.iter().enumerate() {
                if f > raw[argmax_idx] {
                    argmax_idx = k;
                }
            }
            for (k, (hop, &f)) in old_hops.iter().zip(&raw).enumerate() {
                let ratio = f / max_f;
                if prune_subquantum && ratio < prune_cutoff && k != argmax_idx {
                    continue;
                }
                let mut h = hop.clone();
                h.weight = (ratio * budget).round().clamp(1.0, budget) as u32;
                new_hops.push(h);
            }
            if new_hops.is_empty() {
                let mut h = old_hops[argmax_idx].clone();
                h.weight = max_weight as u32;
                new_hops.push(h);
            }
            new_hops.sort();
            if new_hops.as_slice() == old_hops.as_ref() {
                continue;
            }
            let gid = *dedup.entry(new_hops.clone()).or_insert_with(|| {
                let id = next_gid;
                next_gid = next_gid.saturating_add(1);
                fib.groups.insert(id, new_hops.as_slice().into());
                id
            });
            let table = match ctx {
                Context::Spray => &mut fib.spray,
                Context::Pointing => &mut fib.pointing,
            };
            if let Some(entry) = table.get_mut(&dst_host) {
                entry.action = Action::Group { id: gid };
            }
        }

        // Prune unreferenced groups to keep kernel nexthop tables minimal
        let mut used: BTreeSet<u64> = BTreeSet::new();
        for entry in fib.spray.values().chain(fib.pointing.values()) {
            if let Action::Group { id } = entry.action {
                used.insert(id);
            }
        }
        fib.groups.retain(|gid, _| used.contains(gid));
    }

    Ok(())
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

    fn clos_fixture(leaves: u32, spines: u32) -> (Topology, Vec<Host>) {
        let mut routers = vec![];
        let mut interfaces = vec![];
        let mut links = vec![];
        let mut hosts = vec![];
        let mut next_if = 0u32;
        for l in 0..leaves {
            routers.push(Router { id: l, up: true });
            let h_if = next_if;
            next_if += 1;
            interfaces.push(Interface {
                id: h_if,
                router: l,
                context: Context::Spray,
                up: true,
            });
            hosts.push(Host {
                id: l,
                router: l,
                interface: h_if,
                prefix: Prefix {
                    network: 0x0a00_0000 | (l << 8),
                    length: 24,
                },
                address: 0x0a00_0001 | (l << 8),
            });
        }
        for s in 0..spines {
            routers.push(Router {
                id: leaves + s,
                up: true,
            });
        }
        let mut link_id = 0u32;
        for l in 0..leaves {
            for s in 0..spines {
                let ia = next_if;
                let ib = next_if + 1;
                next_if += 2;
                interfaces.push(Interface {
                    id: ia,
                    router: l,
                    context: Context::Pointing,
                    up: true,
                });
                interfaces.push(Interface {
                    id: ib,
                    router: leaves + s,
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
        (
            Topology {
                routers,
                interfaces,
                links,
            },
            hosts,
        )
    }

    #[test]
    fn pluggable_pointing_dags_support_clos_and_preserve_adaptive_put_group_invariants() {
        // 1. On a 2-tier Clos(4, 2), strict WaypointRings (l >= 1) rejects, whereas
        // ShortestPathDag and Slack1Dag both succeed and match Clos ECMP on all leaf->leaf paths.
        let (clos_topo, clos_hosts) = clos_fixture(4, 2);
        let strict_clos = calculate(
            &clos_topo,
            &clos_hosts,
            1,
            &Strategy::Spraypoint {
                params: Params {
                    p: 2,
                    h: 2,
                    levels: Some(1),
                    design_degree: 2,
                },
            },
        );
        assert!(strict_clos.is_err());

        let spf_clos = calculate(&clos_topo, &clos_hosts, 1, &Strategy::SpfEcmp).unwrap();
        for dag in [
            PointingDag::ShortestPathDag { max_fanout: None },
            PointingDag::ShortestPathDag {
                max_fanout: Some(2),
            },
            PointingDag::Slack1Dag { max_fanout: None },
            PointingDag::Slack1Dag {
                max_fanout: Some(2),
            },
        ] {
            for weights in [
                SprayWeights::Uniform,
                SprayWeights::NormalizedHopDecay {
                    max_weight: 252,
                    decay: 8,
                    prune_subquantum: true,
                },
                SprayWeights::AdaptiveHopDecay {
                    max_weight: 252,
                    min_decay: 2,
                    base_decay: 8,
                    max_decay: 16,
                    prune_subquantum: true,
                },
            ] {
                let calc = calculate(
                    &clos_topo,
                    &clos_hosts,
                    1,
                    &Strategy::SprayDag {
                        dag: dag.clone(),
                        weights,
                    },
                )
                .unwrap();
                // Every leaf has identical spine next-hop set (both spines tied at excess=0).
                for l in 0..4u32 {
                    let fib = &calc.forwarding.routers[&l];
                    let spf_fib = &spf_clos.forwarding.routers[&l];
                    for dst in 0..4u32 {
                        if l == dst {
                            continue;
                        }
                        let Action::Group { id: g1 } = fib.spray[&dst].action else {
                            panic!("expected spray group");
                        };
                        let Action::Group { id: g2 } = spf_fib.spray[&dst].action else {
                            panic!("expected spf group");
                        };
                        let n1: Vec<_> = fib.groups[&g1].iter().map(|h| h.neighbor).collect();
                        let n2: Vec<_> = spf_fib.groups[&g2].iter().map(|h| h.neighbor).collect();
                        assert_eq!(n1, n2);
                        // All spines sit at equal excess=0, so every spine gets identical weight.
                        let w0 = fib.groups[&g1][0].weight;
                        assert!(fib.groups[&g1].iter().all(|h| h.weight == w0));
                    }
                }
            }
        }

        // 2. On the 8-router cube, both ShortestPathDag and Slack1Dag emit ONLY PutGroup
        // operations across adaptive decay transitions and stay 100% loop-free under
        // arbitrary heterogeneous per-router decay choices.
        let (cube_topo, cube_hosts, _) = cube_fixture();
        for dag in [
            PointingDag::ShortestPathDag { max_fanout: None },
            PointingDag::ShortestPathDag {
                max_fanout: Some(2),
            },
            PointingDag::Slack1Dag { max_fanout: None },
            PointingDag::Slack1Dag {
                max_fanout: Some(2),
            },
        ] {
            let calc_d2 = calculate(
                &cube_topo,
                &cube_hosts,
                42,
                &Strategy::SprayDag {
                    dag: dag.clone(),
                    weights: SprayWeights::NormalizedHopDecay {
                        max_weight: 252,
                        decay: 2,
                        prune_subquantum: false,
                    },
                },
            )
            .unwrap();
            let calc_d8 = calculate(
                &cube_topo,
                &cube_hosts,
                42,
                &Strategy::SprayDag {
                    dag: dag.clone(),
                    weights: SprayWeights::NormalizedHopDecay {
                        max_weight: 252,
                        decay: 8,
                        prune_subquantum: false,
                    },
                },
            )
            .unwrap();
            let calc_d16 = calculate(
                &cube_topo,
                &cube_hosts,
                42,
                &Strategy::SprayDag {
                    dag: dag.clone(),
                    weights: SprayWeights::NormalizedHopDecay {
                        max_weight: 252,
                        decay: 16,
                        prune_subquantum: false,
                    },
                },
            )
            .unwrap();
            let plan = ReconcilePlan::between(&calc_d16.forwarding, &calc_d2.forwarding);
            assert!(!plan.operations.is_empty());
            assert!(
                plan.operations
                    .iter()
                    .all(|op| matches!(op, ForwardingOperation::PutGroup { .. })),
                "dag={dag:?} decay transition touched routes or deleted groups: {:?}",
                plan.operations
            );

            let mut heterogeneous = ForwardingState::default();
            for &r in calc_d8.forwarding.routers.keys() {
                let src = match r % 3 {
                    0 => &calc_d2.forwarding,
                    1 => &calc_d8.forwarding,
                    _ => &calc_d16.forwarding,
                };
                heterogeneous.routers.insert(r, src.routers[&r].clone());
            }
            validate_forwarding(&cube_topo, &cube_hosts, &heterogeneous).unwrap();

            // JSON roundtrip check.
            let strat = Strategy::SprayDag {
                dag,
                weights: SprayWeights::AdaptiveHopDecay {
                    max_weight: 252,
                    min_decay: 2,
                    base_decay: 8,
                    max_decay: 16,
                    prune_subquantum: true,
                },
            };
            let encoded = serde_json::to_string(&strat).unwrap();
            let decoded: Strategy = serde_json::from_str(&encoded).unwrap();
            assert_eq!(decoded, strat);
        }

        // 3. Verify Slack1Dag actually adds lateral pointing edges on a graph with
        // same-distance edges in D_2 (two triangles glued by a single edge / ring of 6 with chords).
        // On the cube, every edge flips parity so D_k is an independent set; build a 6-node graph
        // with edges (0,1), (0,2), (1,3), (2,4), (3,4), (3,5), (4,5): from t=0, D_1={1,2}, D_2={3,4}
        // with lateral edge (3,4)!
        let mut routers = vec![];
        let mut interfaces = vec![];
        let mut links = vec![];
        let mut hosts = vec![];
        let mut next_if = 0u32;
        for r in 0..6u32 {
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
        for (lid, &(a, b)) in [(0u32, 1u32), (0, 2), (1, 3), (2, 4), (3, 4), (3, 5), (4, 5)]
            .iter()
            .enumerate()
        {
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
                id: lid as u32,
                a: ia,
                b: ib,
                capacity: 1000,
                latency: 1,
                up: true,
            });
        }
        let tri_topo = Topology {
            routers,
            interfaces,
            links,
        };
        let spf_dag = calculate(
            &tri_topo,
            &hosts,
            1,
            &Strategy::SprayDag {
                dag: PointingDag::ShortestPathDag { max_fanout: None },
                weights: SprayWeights::Uniform,
            },
        )
        .unwrap();
        let mut saw_extra_lateral = false;
        for seed in 0..16u64 {
            let slack = calculate(
                &tri_topo,
                &hosts,
                seed,
                &Strategy::SprayDag {
                    dag: PointingDag::Slack1Dag { max_fanout: None },
                    weights: SprayWeights::Uniform,
                },
            )
            .unwrap();
            let count_pointing = |st: &ForwardingState| -> usize {
                (3..=4u32)
                    .map(|r| {
                        let Action::Group { id } = st.routers[&r].pointing[&0].action else {
                            return 0;
                        };
                        st.routers[&r].groups[&id].len()
                    })
                    .sum()
            };
            if count_pointing(&slack.forwarding) > count_pointing(&spf_dag.forwarding) {
                saw_extra_lateral = true;
                break;
            }
        }
        assert!(
            saw_extra_lateral,
            "Slack1Dag should add a lateral pointing edge in D_2 when an anchor/non-anchor pair shares an edge"
        );
    }

    #[test]
    fn extended_pointing_dag_zoo_invariants_hold() {
        let (cube_topo, cube_hosts, _) = cube_fixture();
        let adaptive = SprayWeights::AdaptiveHopDecay {
            max_weight: 252,
            min_decay: 2,
            base_decay: 8,
            max_decay: 16,
            prune_subquantum: true,
        };

        // 1. All new constructors succeed on the cube, round-trip JSON, and emit PutGroup-only
        // updates across decay transitions.
        let zoo = [
            PointingDag::BalancedSpfDag {
                max_fanout: Some(2),
            },
            PointingDag::MaraDag {
                max_fanout: None,
                shortest_first: false,
            },
            PointingDag::MaraDag {
                max_fanout: Some(2),
                shortest_first: true,
            },
            PointingDag::WeightedSpfDag {
                max_fanout: None,
                metric: LinkMetric::Latency,
            },
            PointingDag::WeightedSpfDag {
                max_fanout: Some(2),
                metric: LinkMetric::InverseCapacity,
            },
            PointingDag::HarmonicDag {
                max_fanout: Some(2),
                conductance_weighted: false,
            },
            PointingDag::HarmonicDag {
                max_fanout: None,
                conductance_weighted: true,
            },
            PointingDag::DrainRankDag {
                drained_routers: vec![3],
                max_fanout: None,
            },
            PointingDag::SrlgDiverseDag {
                domain_count: 2,
                failure_domains: BTreeMap::new(),
                max_fanout: Some(2),
                allow_slack1: false,
            },
        ];
        for dag in &zoo {
            let strat = Strategy::SprayDag {
                dag: dag.clone(),
                weights: adaptive,
            };
            let calc = calculate(&cube_topo, &cube_hosts, 7, &strat).unwrap();
            validate_forwarding(&cube_topo, &cube_hosts, &calc.forwarding).unwrap();
            let encoded = serde_json::to_string(&strat).unwrap();
            let decoded: Strategy = serde_json::from_str(&encoded).unwrap();
            assert_eq!(decoded, strat);

            let d2 = calculate(
                &cube_topo,
                &cube_hosts,
                7,
                &Strategy::SprayDag {
                    dag: dag.clone(),
                    weights: SprayWeights::NormalizedHopDecay {
                        max_weight: 252,
                        decay: 2,
                        prune_subquantum: false,
                    },
                },
            )
            .unwrap();
            let d16 = calculate(
                &cube_topo,
                &cube_hosts,
                7,
                &Strategy::SprayDag {
                    dag: dag.clone(),
                    weights: SprayWeights::NormalizedHopDecay {
                        max_weight: 252,
                        decay: 16,
                        prune_subquantum: false,
                    },
                },
            )
            .unwrap();
            let plan = ReconcilePlan::between(&d16.forwarding, &d2.forwarding);
            assert!(
                plan.operations
                    .iter()
                    .all(|op| matches!(op, ForwardingOperation::PutGroup { .. })),
                "dag={dag:?} non-PutGroup op: {:?}",
                plan.operations
            );
        }

        // 2. MARA-MC guarantees out-degree >= 2 on every non-neighbor of dst on the
        // 3-connected bipartite cube (direct neighbors of dst share no triangles with dst).
        let mara = calculate(
            &cube_topo,
            &cube_hosts,
            1,
            &Strategy::SprayDag {
                dag: PointingDag::MaraDag {
                    max_fanout: None,
                    shortest_first: false,
                },
                weights: SprayWeights::Uniform,
            },
        )
        .unwrap();
        for dst in 0..8u32 {
            for r in 0..8u32 {
                if r == dst || (r ^ dst).count_ones() == 1 {
                    continue;
                }
                let Action::Group { id } = mara.forwarding.routers[&r].pointing[&dst].action else {
                    panic!("expected pointing group");
                };
                assert!(
                    mara.forwarding.routers[&r].groups[&id].len() >= 2,
                    "MARA-MC non-neighbor {r} of dst={dst} on 3-cube had out-degree < 2"
                );
            }
        }

        // 3. DrainRankDag prevents ANY healthy router on the cube from pointing into drained
        // router 3 when destination != 3.
        let drained = calculate(
            &cube_topo,
            &cube_hosts,
            1,
            &Strategy::SprayDag {
                dag: PointingDag::DrainRankDag {
                    drained_routers: vec![3],
                    max_fanout: None,
                },
                weights: SprayWeights::Uniform,
            },
        )
        .unwrap();
        for dst in 0..8u32 {
            if dst == 3 {
                continue;
            }
            for r in 0..8u32 {
                if r == dst || r == 3 {
                    continue;
                }
                let Action::Group { id } = drained.forwarding.routers[&r].pointing[&dst].action
                else {
                    panic!("expected pointing group");
                };
                assert!(
                    drained.forwarding.routers[&r].groups[&id]
                        .iter()
                        .all(|h| h.neighbor != 3),
                    "healthy router {r} pointed into drained router 3 for dst={dst}"
                );
            }
        }

        // 4. WeightedSpfDag routes around a high-latency direct link (0--1 latency=100) via
        // 3-hop 1ms path on the cube.
        let mut lat_topo = cube_topo.clone();
        for l in &mut lat_topo.links {
            let ra = lat_topo
                .interfaces
                .iter()
                .find(|i| i.id == l.a)
                .unwrap()
                .router;
            let rb = lat_topo
                .interfaces
                .iter()
                .find(|i| i.id == l.b)
                .unwrap()
                .router;
            if (ra == 0 && rb == 1) || (ra == 1 && rb == 0) {
                l.latency = 100;
            }
        }
        let wlat = calculate(
            &lat_topo,
            &cube_hosts,
            1,
            &Strategy::SprayDag {
                dag: PointingDag::WeightedSpfDag {
                    max_fanout: None,
                    metric: LinkMetric::Latency,
                },
                weights: SprayWeights::Uniform,
            },
        )
        .unwrap();
        let Action::Group { id } = wlat.forwarding.routers[&0].pointing[&1].action else {
            panic!("expected group");
        };
        assert!(
            wlat.forwarding.routers[&0].groups[&id]
                .iter()
                .all(|h| h.neighbor != 1),
            "WeightedSpfDag(Latency) should avoid 100ms direct link 0--1"
        );

        // 5. SrlgDiverseDag with max_fanout=2 on Clos(4, 4) with 2 failure domains
        // (spines 4,6 -> dom 0; spines 5,7 -> dom 1) always selects 1 spine from each domain!
        let (clos_topo, clos_hosts) = clos_fixture(4, 4);
        let srlg = calculate(
            &clos_topo,
            &clos_hosts,
            1,
            &Strategy::SprayDag {
                dag: PointingDag::SrlgDiverseDag {
                    domain_count: 2,
                    failure_domains: BTreeMap::new(),
                    max_fanout: Some(2),
                    allow_slack1: false,
                },
                weights: SprayWeights::Uniform,
            },
        )
        .unwrap();
        for l in 0..4u32 {
            for dst in 0..4u32 {
                if l == dst {
                    continue;
                }
                let Action::Group { id } = srlg.forwarding.routers[&l].pointing[&dst].action else {
                    panic!("expected group");
                };
                let doms: std::collections::BTreeSet<u32> = srlg.forwarding.routers[&l].groups[&id]
                    .iter()
                    .map(|h| h.neighbor % 2)
                    .collect();
                assert_eq!(
                    doms.len(),
                    2,
                    "SrlgDiverseDag must span both failure domains"
                );
            }
        }
    }

    #[test]
    fn capacity_hop_decay_and_wcmp_preserve_put_group_and_recover_wcmp_ratios() {
        // 1. Exact weight-quantization checks:
        //    (a) 3-tier Fat-Tree pod Aggs all in delta=0 with caps [2000, 3000, 3000] -> [168, 252, 252] (2:3:3).
        let cap_d2 = SprayWeights::CapacityHopDecay {
            max_weight: 252,
            decay: 2,
            prune_subquantum: false,
        };
        assert_eq!(
            cap_d2.weights_for_excesses_and_caps(&[0, 0, 0], &[2000, 3000, 3000]),
            vec![168, 252, 252]
        );
        //    (b) 2-tier Clos disjoint failure: two delta=0 spines (cap=1000 each) + one delta=2
        //        valley spine (cap=14000) -> class-normalized [252, 252, 126] (zero swamping!).
        assert_eq!(
            cap_d2.weights_for_excesses_and_caps(&[0, 0, 2], &[1000, 1000, 14_000]),
            vec![252, 252, 126]
        );

        // 2. Damaged 2-tier Clos(6, 4) with disjoint failure (leaf 0, sp 7) and (sp 6, leaf 1):
        //    - Strategy::Wcmp routes leaf 0 -> leaf 1 strictly over spines {8, 9} (2-hop up/down)
        //    - CapacityHopDecay keeps spine 6 at Δ=2 with exact 252:252:126 ratio (20% valley)
        //    - AdaptiveCapacityHopDecay transition γ=16 -> γ=2 emits ONLY PutGroup ops!
        let (mut topo, hosts) = clos_fixture(6, 4);
        let iface_router: BTreeMap<Id, Id> =
            topo.interfaces.iter().map(|i| (i.id, i.router)).collect();
        for lnk in &mut topo.links {
            let ra = iface_router[&lnk.a];
            let rb = iface_router[&lnk.b];
            if (ra == 0 && rb == 7)
                || (ra == 7 && rb == 0)
                || (ra == 1 && rb == 6)
                || (ra == 6 && rb == 1)
            {
                lnk.up = false;
            }
        }
        let wcmp = calculate(&topo, &hosts, 1, &Strategy::Wcmp).unwrap();
        let Action::Group { id: wid } = wcmp.forwarding.routers[&0].spray[&1].action else {
            panic!("expected Wcmp group on leaf 0 -> leaf 1");
        };
        let w_nbrs: Vec<Id> = wcmp.forwarding.routers[&0].groups[&wid]
            .iter()
            .map(|h| h.neighbor)
            .collect();
        assert_eq!(w_nbrs, vec![8, 9], "WCMP must use only direct spines 8, 9");

        let adaptive_cap = Strategy::SprayDag {
            dag: PointingDag::ShortestPathDag { max_fanout: None },
            weights: SprayWeights::AdaptiveCapacityHopDecay {
                max_weight: 252,
                min_decay: 2,
                base_decay: 8,
                max_decay: 16,
                prune_subquantum: false,
            },
        };
        let s16 = calculate(
            &topo,
            &hosts,
            1,
            &adaptive_cap
                .clone()
                .with_spray_weights(adaptive_cap.spray_config().unwrap().1.with_active_decay(16)),
        )
        .unwrap();
        let s2 = calculate(
            &topo,
            &hosts,
            1,
            &adaptive_cap
                .clone()
                .with_spray_weights(adaptive_cap.spray_config().unwrap().1.with_active_decay(2)),
        )
        .unwrap();
        let Action::Group { id: sid } = s2.forwarding.routers[&0].spray[&1].action else {
            panic!("expected SprayDag group on leaf 0 -> leaf 1");
        };
        let s2_weights: Vec<(Id, u32)> = s2.forwarding.routers[&0].groups[&sid]
            .iter()
            .map(|h| (h.neighbor, h.weight))
            .collect();
        assert_eq!(
            s2_weights,
            vec![(6, 126), (8, 252), (9, 252)],
            "CapacityHopDecay(d=2) must weight valley spine 6 at 126 vs direct spines 8,9 at 252"
        );
        let plan = ReconcilePlan::between(&s16.forwarding, &s2.forwarding);
        assert!(
            !plan.operations.is_empty(),
            "adaptive decay transition must update spray groups"
        );
        assert!(
            plan.operations
                .iter()
                .all(|op| matches!(op, ForwardingOperation::PutGroup { .. })),
            "AdaptiveCapacityHopDecay transition must emit ONLY PutGroup operations, got: {:?}",
            plan.operations
        );
    }

    #[test]
    fn chernoff_reweight_verifies_and_separates_elephants_on_damaged_clos() {
        let (mut topo, hosts) = clos_fixture(6, 4);
        let iface_router: BTreeMap<Id, Id> =
            topo.interfaces.iter().map(|i| (i.id, i.router)).collect();
        for lnk in &mut topo.links {
            let ra = iface_router[&lnk.a];
            let rb = iface_router[&lnk.b];
            if (ra == 0 && rb == 7)
                || (ra == 7 && rb == 0)
                || (ra == 1 && rb == 6)
                || (ra == 6 && rb == 1)
            {
                lnk.up = false;
            }
        }
        // 4 colliding single-elephant pairs across the damaged 6-leaf x 4-spine Clos
        let sketches = vec![
            FlowSketchSpec {
                src_router: 0,
                dst_host: 1,
                sum_d: 100,
                sum_d2: 10_000,
                elastic_streams: 0,
            },
            FlowSketchSpec {
                src_router: 2,
                dst_host: 1,
                sum_d: 100,
                sum_d2: 10_000,
                elastic_streams: 0,
            },
            FlowSketchSpec {
                src_router: 3,
                dst_host: 1,
                sum_d: 100,
                sum_d2: 10_000,
                elastic_streams: 0,
            },
            FlowSketchSpec {
                src_router: 4,
                dst_host: 5,
                sum_d: 100,
                sum_d2: 10_000,
                elastic_streams: 0,
            },
        ];
        // Legacy JSON without `elastic_streams` deserializes identically and omits the field on serialize.
        let legacy_json = r#"{"src_router":0,"dst_host":1,"sum_d":100,"sum_d2":10000}"#;
        let parsed_sk: FlowSketchSpec = serde_json::from_str(legacy_json).unwrap();
        assert_eq!(parsed_sk, sketches[0]);
        assert_eq!(serde_json::to_string(&sketches[0]).unwrap(), legacy_json);
        for base in [
            Strategy::Wcmp,
            Strategy::SprayDag {
                dag: PointingDag::ShortestPathDag { max_fanout: None },
                weights: SprayWeights::CapacityHopDecay {
                    max_weight: 252,
                    decay: 2,
                    prune_subquantum: false,
                },
            },
        ] {
            let strat = Strategy::ChernoffReweight {
                base: Box::new(base.clone()),
                sketches: sketches.clone(),
                max_weight: 252,
                prune_subquantum: true,
                resolved: vec![],
            };
            let calc =
                calculate(&topo, &hosts, 1, &strat).expect("ChernoffReweight should calculate");
            validate_forwarding(&topo, &hosts, &calc.forwarding)
                .expect("ChernoffReweight forwarding must pass loop-free verification");
            // Verify controller-resolved weight roundtrip matches bit-for-bit (including group IDs)
            let mut resolved = Vec::new();
            for (&rid, fib) in &calc.forwarding.routers {
                for &dst_host in fib.spray.keys() {
                    for ctx in [Context::Spray, Context::Pointing] {
                        if let Some(Action::Group { id }) =
                            fib.table(ctx).get(&dst_host).map(|e| &e.action)
                        {
                            let hops = fib.groups[id]
                                .iter()
                                .map(|h| (h.link, h.neighbor, h.weight))
                                .collect();
                            resolved.push(ResolvedGroupWeight {
                                router: rid,
                                dst_host,
                                context: ctx,
                                hops,
                            });
                        }
                    }
                }
            }
            let strat_resolved = Strategy::ChernoffReweight {
                base: Box::new(base),
                sketches: sketches.clone(),
                max_weight: 252,
                prune_subquantum: true,
                resolved,
            };
            let calc_res = calculate(&topo, &hosts, 1, &strat_resolved)
                .expect("resolved ChernoffReweight should calculate");
            assert_eq!(
                calc_res.forwarding, calc.forwarding,
                "controller-resolved ChernoffReweight must reproduce solved FIB bit-for-bit"
            );
            // Check that colliding elephant sources 0, 2, 3 heading to dst 1 have coarsened groups
            // (snapping away from uniform 4-way splitting).
            let mut total_hops = 0usize;
            for src in [0u32, 2, 3] {
                if let Action::Group { id } = calc.forwarding.routers[&src].spray[&1].action {
                    total_hops += calc.forwarding.routers[&src].groups[&id].len();
                }
            }
            assert!(
                total_hops <= 4,
                "ChernoffReweight should coarsen colliding elephant sources (got {total_hops} total nexthops across 3 sources)"
            );
        }

        // Elastic 4-QP permutation on damaged Clos(6, 4): `elastic_streams = 4` prevents
        // single-spine collapse (`>= 2` active spines on every source, `>= 3` on healthy sources),
        // and `prune_subquantum = false` retains 1-quantum backup nexthops for FlowCut escape.
        let elastic_sketches: Vec<FlowSketchSpec> = (0..6u32)
            .map(|r| FlowSketchSpec {
                src_router: r,
                dst_host: (r + 1) % 6,
                sum_d: 100,
                sum_d2: 2_500, // 4 x 25^2 => n_eff = 4
                elastic_streams: 4,
            })
            .collect();
        for prune in [true, false] {
            let strat_el = Strategy::ChernoffReweight {
                base: Box::new(Strategy::SprayDag {
                    dag: PointingDag::ShortestPathDag { max_fanout: None },
                    weights: SprayWeights::CapacityHopDecay {
                        max_weight: 252,
                        decay: 2,
                        prune_subquantum: false,
                    },
                }),
                sketches: elastic_sketches.clone(),
                max_weight: 252,
                prune_subquantum: prune,
                resolved: vec![],
            };
            let calc_el =
                calculate(&topo, &hosts, 1, &strat_el).expect("elastic ChernoffReweight solves");
            validate_forwarding(&topo, &hosts, &calc_el.forwarding).unwrap();
            for r in 0..6u32 {
                let dst = (r + 1) % 6;
                let Action::Group { id } = calc_el.forwarding.routers[&r].spray[&dst].action else {
                    panic!("expected spray group");
                };
                let grp = &calc_el.forwarding.routers[&r].groups[&id];
                assert!(
                    grp.len() >= 2,
                    "4-QP elastic source {r} -> {dst} must never collapse to 1 spine (got {grp:?})"
                );
                if !prune && r >= 2 {
                    assert_eq!(
                        grp.len(),
                        4,
                        "FlowCut prune_subquantum=false must retain all 4 uplinks on healthy leaf {r}"
                    );
                }
            }
        }
    }

    fn end_to_end_edge_probs(
        fwd: &ForwardingState,
        src_router: Id,
        dst_host: Id,
    ) -> (f64, BTreeMap<(Id, Id), f64>) {
        // State space `(router, Context)` is guaranteed acyclic for every validated FIB.
        let mut mass: BTreeMap<(Id, Context), f64> = BTreeMap::new();
        mass.insert((src_router, Context::Spray), 1.0);
        let mut edge_probs: BTreeMap<(Id, Id), f64> = BTreeMap::new();
        let mut delivered = 0.0f64;
        for _step in 0..(fwd.routers.len() * 2 + 2) {
            if mass.is_empty() {
                break;
            }
            let current = std::mem::take(&mut mass);
            for ((r, ctx), p) in current {
                if p <= 0.0 {
                    continue;
                }
                let fib = &fwd.routers[&r];
                match fib.table(ctx).get(&dst_host).map(|e| &e.action) {
                    Some(Action::Deliver { .. }) => {
                        delivered += p;
                    }
                    Some(Action::Group { id }) => {
                        let grp = &fib.groups[id];
                        let total_w: f64 = grp.iter().map(|h| h.weight as f64).sum();
                        for h in grp.iter() {
                            let step_p = p * (h.weight as f64) / total_w;
                            *edge_probs.entry((r, h.neighbor)).or_insert(0.0) += step_p;
                            *mass.entry((h.neighbor, Context::Pointing)).or_insert(0.0) += step_p;
                        }
                    }
                    other => {
                        panic!("unexpected action at ({r}, {ctx:?}) -> dst {dst_host}: {other:?}")
                    }
                }
            }
        }
        assert!(
            mass.is_empty(),
            "forwarding walk did not terminate within DAG bound"
        );
        (delivered, edge_probs)
    }

    fn fattree_k4_fixture() -> (Topology, Vec<Host>, BTreeMap<Id, usize>) {
        // Striped k=4 3-tier Fat-Tree:
        //   Cores: 0..4 (tier 2)
        //   Pod p in 0..4:
        //     Aggs: 4 + p*4 + {0, 1} (tier 1; Agg i connects to Cores i*2 + {0, 1})
        //     ToRs: 4 + p*4 + {2, 3} (tier 0; each ToR has 1 host and links to both pod Aggs)
        let mut routers = Vec::new();
        let mut interfaces = Vec::new();
        let mut links = Vec::new();
        let mut hosts = Vec::new();
        let mut tiers = BTreeMap::new();
        let mut next_if = 0u32;
        let mut next_link = 0u32;

        for r in 0..20u32 {
            routers.push(Router { id: r, up: true });
            let tier = if r < 4 {
                2
            } else if (r - 4) % 4 < 2 {
                1
            } else {
                0
            };
            tiers.insert(r, tier);
            if tier == 0 {
                let h_if = next_if;
                next_if += 1;
                interfaces.push(Interface {
                    id: h_if,
                    router: r,
                    context: Context::Spray,
                    up: true,
                });
                let hid = hosts.len() as u32;
                hosts.push(Host {
                    id: hid,
                    router: r,
                    interface: h_if,
                    prefix: Prefix {
                        network: 0x0a00_0000 | (hid << 8),
                        length: 24,
                    },
                    address: 0x0a00_0001 | (hid << 8),
                });
            }
        }

        let mut add_link = |a: Id, b: Id| {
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
                id: next_link,
                a: ia,
                b: ib,
                capacity: 1000,
                latency: 1,
                up: true,
            });
            next_link += 1;
        };

        for pod in 0..4u32 {
            let base = 4 + pod * 4;
            let aggs = [base, base + 1];
            let tors = [base + 2, base + 3];
            for &t in &tors {
                for &a in &aggs {
                    add_link(t, a);
                }
            }
            for (stripe, &a) in aggs.iter().enumerate() {
                for j in 0..2u32 {
                    let core = (stripe as u32) * 2 + j;
                    add_link(a, core);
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
            tiers,
        )
    }

    fn active_adj(topo: &Topology) -> BTreeMap<Id, Vec<Id>> {
        let if_router: BTreeMap<Id, Id> =
            topo.interfaces.iter().map(|i| (i.id, i.router)).collect();
        let mut adj: BTreeMap<Id, Vec<Id>> =
            topo.routers.iter().map(|r| (r.id, Vec::new())).collect();
        for l in &topo.links {
            if l.up {
                let a = if_router[&l.a];
                let b = if_router[&l.b];
                adj.get_mut(&a).unwrap().push(b);
                adj.get_mut(&b).unwrap().push(a);
            }
        }
        adj
    }

    fn tiers_preserved(
        adj: &BTreeMap<Id, Vec<Id>>,
        host_routers: &[Id],
        design_tiers: &BTreeMap<Id, usize>,
    ) -> bool {
        let mut dist: BTreeMap<Id, usize> = BTreeMap::new();
        let mut q = std::collections::VecDeque::new();
        for &hr in host_routers {
            dist.insert(hr, 0);
            q.push_back(hr);
        }
        while let Some(u) = q.pop_front() {
            let du = dist[&u];
            for &v in &adj[&u] {
                if let std::collections::btree_map::Entry::Vacant(e) = dist.entry(v) {
                    e.insert(du + 1);
                    q.push_back(v);
                }
            }
        }
        design_tiers
            .iter()
            .all(|(&r, &tr)| adj[&r].is_empty() || dist.get(&r).copied() == Some(tr))
    }

    fn has_valley_free_path(
        adj: &BTreeMap<Id, Vec<Id>>,
        tiers: &BTreeMap<Id, usize>,
        src: Id,
        dst: Id,
    ) -> bool {
        let max_tier = tiers.values().copied().max().unwrap_or(0);
        let mut down_reach = std::collections::BTreeSet::new();
        down_reach.insert(dst);
        for tr in 1..=max_tier {
            for (&u, &utr) in tiers {
                if utr == tr
                    && adj[&u]
                        .iter()
                        .any(|v| tiers[v] < tr && down_reach.contains(v))
                {
                    down_reach.insert(u);
                }
            }
        }
        let mut updown_reach = down_reach.clone();
        for tr in (0..=max_tier).rev() {
            for (&u, &utr) in tiers {
                if utr == tr
                    && !updown_reach.contains(&u)
                    && adj[&u]
                        .iter()
                        .any(|v| tiers[v] > tr && updown_reach.contains(v))
                {
                    updown_reach.insert(u);
                }
            }
        }
        updown_reach.contains(&src)
    }

    #[test]
    fn capacity_hop_decay_subsumes_and_recovers_wcmp_on_damaged_clos_and_fattrees() {
        // Formal Theorem 1 verification:
        // On striped 2-tier Clos and 3-tier Fat-Trees under arbitrary link failures where
        // physical tiers hold, tier-free `SprayDag(ShortestPathDag, CapacityHopDecay)` with
        // `prune_subquantum = true` and `decay = 64 > sqrt(2 * 252 * |P_0|)` reproduces
        // Google WCMP's exact end-to-end edge-traversal distribution across 100% of pairs
        // that retain at least one valley-free path, while automatically rescuing pairs
        // whose valley-free paths are all severed via loop-free shortest valley paths.
        let cap_recovery = Strategy::SprayDag {
            dag: PointingDag::ShortestPathDag { max_fanout: None },
            weights: SprayWeights::CapacityHopDecay {
                max_weight: 252,
                decay: 64,
                prune_subquantum: true,
            },
        };

        // Part A: Damaged 2-tier Clos(8, 4) across deterministic failure masks (including
        // asymmetric single/multi-link cuts and complete valley-free severings).
        let (base_clos, clos_hosts) = clos_fixture(8, 4);
        let clos_tiers: BTreeMap<Id, usize> =
            (0..12u32).map(|r| (r, if r < 8 { 0 } else { 1 })).collect();
        let clos_host_routers: Vec<Id> = clos_hosts.iter().map(|h| h.router).collect();
        let clos_failure_sets: &[&[(Id, Id)]] = &[
            &[],
            &[(0, 8)],
            &[(0, 8), (0, 9), (1, 10)],
            &[(0, 8), (1, 9), (2, 10), (3, 11), (4, 8), (5, 9)],
            // Sever ALL valley-free 2-hop paths between Leaf 0 and Leaf 1 (0 keeps {8,9},
            // 1 keeps {10,11}), while the graph stays connected via Leaves 2..7!
            &[(0, 10), (0, 11), (1, 8), (1, 9), (2, 8), (3, 11)],
        ];
        let mut clos_vf_matched = 0usize;
        let mut clos_valley_rescued = 0usize;
        let clos_if_router: BTreeMap<Id, Id> = base_clos
            .interfaces
            .iter()
            .map(|i| (i.id, i.router))
            .collect();
        for &down in clos_failure_sets {
            let mut topo = base_clos.clone();
            for l in &mut topo.links {
                let a = clos_if_router[&l.a];
                let b = clos_if_router[&l.b];
                if down
                    .iter()
                    .any(|&(u, v)| (a == u && b == v) || (a == v && b == u))
                {
                    l.up = false;
                }
            }
            let adj = active_adj(&topo);
            assert!(tiers_preserved(&adj, &clos_host_routers, &clos_tiers));
            let wcmp = calculate(&topo, &clos_hosts, 1, &Strategy::Wcmp).unwrap();
            let cap = calculate(&topo, &clos_hosts, 1, &cap_recovery).unwrap();
            validate_forwarding(&topo, &clos_hosts, &wcmp.forwarding).unwrap();
            validate_forwarding(&topo, &clos_hosts, &cap.forwarding).unwrap();

            for src_h in &clos_hosts {
                for dst_h in &clos_hosts {
                    if src_h.router == dst_h.router {
                        continue;
                    }
                    let (deliv_cap, probs_cap) =
                        end_to_end_edge_probs(&cap.forwarding, src_h.router, dst_h.id);
                    assert!((deliv_cap - 1.0).abs() < 1e-12);
                    if has_valley_free_path(&adj, &clos_tiers, src_h.router, dst_h.router) {
                        let (deliv_w, probs_w) =
                            end_to_end_edge_probs(&wcmp.forwarding, src_h.router, dst_h.id);
                        assert!((deliv_w - 1.0).abs() < 1e-12);
                        let all_edges: std::collections::BTreeSet<(Id, Id)> =
                            probs_w.keys().chain(probs_cap.keys()).copied().collect();
                        for e in all_edges {
                            let pw = probs_w.get(&e).copied().unwrap_or(0.0);
                            let pc = probs_cap.get(&e).copied().unwrap_or(0.0);
                            assert!(
                                (pw - pc).abs() < 1e-12,
                                "Clos WCMP mismatch on down={down:?} {}->{} edge {e:?}: wcmp={pw} vs cap={pc}",
                                src_h.router,
                                dst_h.router
                            );
                        }
                        clos_vf_matched += 1;
                    } else {
                        clos_valley_rescued += 1;
                    }
                }
            }
        }
        assert!(clos_vf_matched >= 250);
        assert!(
            clos_valley_rescued >= 2,
            "expected severed valley-free Clos pairs to be rescued loop-freely"
        );

        // Part B: Damaged 3-tier striped Fat-Tree k=4 under Agg-Core failures, ToR-Agg
        // failures, mixed ToR-Agg + Agg-Core failures, and pod valley-free severing.
        let (base_ft, ft_hosts, ft_tiers) = fattree_k4_fixture();
        let ft_host_routers: Vec<Id> = ft_hosts.iter().map(|h| h.router).collect();
        let ft_if_router: BTreeMap<Id, Id> = base_ft
            .interfaces
            .iter()
            .map(|i| (i.id, i.router))
            .collect();
        let ft_failure_sets: &[&[(Id, Id)]] = &[
            &[],
            // Asymmetric Agg-Core cuts (creates 2:1 ToR->Agg downstream capacity ratios!)
            &[(4, 0), (9, 2), (12, 1)],
            // Mixed ToR-Agg + Agg-Core cuts across multiple pods
            &[(6, 4), (4, 0), (13, 2), (18, 17), (16, 1)],
            // Pod 0 valley-free severing to Pod 1:
            // In Pod 0 (Aggs 4,5; ToRs 6,7), sever (ToR 6, Agg 5) AND sever Pod 1's Agg 8
            // from BOTH Cores {0, 1} so Core stripe {0, 1} cannot reach Pod 1!
            // Then ToR 6 -> Pod 1 has ZERO 4-hop valley-free paths, but has a 6-hop pod
            // valley path: ToR 6 -> Agg 4 -> ToR 7 -> Agg 5 -> Core {2,3} -> Agg 9 -> Pod 1!
            &[(6, 5), (8, 0), (8, 1)],
        ];
        let mut ft_vf_matched = 0usize;
        let mut ft_valley_rescued = 0usize;
        for &down in ft_failure_sets {
            let mut topo = base_ft.clone();
            for l in &mut topo.links {
                let a = ft_if_router[&l.a];
                let b = ft_if_router[&l.b];
                if down
                    .iter()
                    .any(|&(u, v)| (a == u && b == v) || (a == v && b == u))
                {
                    l.up = false;
                }
            }
            let adj = active_adj(&topo);
            assert!(tiers_preserved(&adj, &ft_host_routers, &ft_tiers));
            let wcmp = calculate(&topo, &ft_hosts, 1, &Strategy::Wcmp).unwrap();
            let cap = calculate(&topo, &ft_hosts, 1, &cap_recovery).unwrap();
            validate_forwarding(&topo, &ft_hosts, &wcmp.forwarding).unwrap();
            validate_forwarding(&topo, &ft_hosts, &cap.forwarding).unwrap();

            for src_h in &ft_hosts {
                for dst_h in &ft_hosts {
                    if src_h.router == dst_h.router {
                        continue;
                    }
                    let (deliv_cap, probs_cap) =
                        end_to_end_edge_probs(&cap.forwarding, src_h.router, dst_h.id);
                    assert!((deliv_cap - 1.0).abs() < 1e-12);
                    if has_valley_free_path(&adj, &ft_tiers, src_h.router, dst_h.router) {
                        let (deliv_w, probs_w) =
                            end_to_end_edge_probs(&wcmp.forwarding, src_h.router, dst_h.id);
                        assert!((deliv_w - 1.0).abs() < 1e-12);
                        let all_edges: std::collections::BTreeSet<(Id, Id)> =
                            probs_w.keys().chain(probs_cap.keys()).copied().collect();
                        for e in all_edges {
                            let pw = probs_w.get(&e).copied().unwrap_or(0.0);
                            let pc = probs_cap.get(&e).copied().unwrap_or(0.0);
                            assert!(
                                (pw - pc).abs() < 1e-12,
                                "Fat-Tree WCMP mismatch on down={down:?} {}->{} edge {e:?}: wcmp={pw} vs cap={pc}",
                                src_h.router,
                                dst_h.router
                            );
                        }
                        ft_vf_matched += 1;
                    } else {
                        ft_valley_rescued += 1;
                    }
                }
            }
        }
        assert!(ft_vf_matched >= 200);
        assert!(
            ft_valley_rescued >= 2,
            "expected severed valley-free Fat-Tree pairs to be rescued via 6-hop pod valley"
        );
    }
}
