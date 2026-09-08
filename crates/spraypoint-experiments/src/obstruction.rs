//! Fixed p=h=levels=1 study. Static flags are necessary conditions for the
//! observed empty-inner-ring obstruction, not substitute routing decisions.
use crate::*;

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct Risk {
    pub router: core::Id,
    pub residual_disconnected: bool,
    pub small_shallow_components: usize,
    pub shallow_choice_risk: bool,
}

pub fn risk(profile: &graph::NeighborhoodProfile) -> Risk {
    let active_parents = profile
        .boundary_neighbors
        .values()
        .filter(|v| !v.is_empty())
        .count();
    // W1 contains at most one choice per active parent. For its boundary to
    // vanish, each selected residual component must fit inside that budget
    // and consist entirely of distance-two vertices.
    let candidates: Vec<_> = profile
        .residual_components
        .iter()
        .filter(|c| c.nodes.len() <= active_parents && c.distance_histogram.keys().all(|d| *d == 2))
        .collect();
    let possible: BTreeSet<_> = candidates
        .iter()
        .flat_map(|c| c.nodes.iter().copied())
        .collect();
    let residual_disconnected = profile.residual_components.len() > 1;
    let shallow_choice_risk = residual_disconnected
        && active_parents > 0
        && profile
            .boundary_neighbors
            .values()
            .filter(|v| !v.is_empty())
            .all(|neighbors| neighbors.iter().any(|v| possible.contains(v)));
    Risk {
        router: profile.router,
        residual_disconnected,
        small_shallow_components: candidates.len(),
        shallow_choice_risk,
    }
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct OmissionTest {
    pub omitted_component: Vec<core::Id>,
    /// Parents with no candidate in a small shallow component other than the
    /// omitted one. Such a parent prevents this proposed omission.
    pub blocking_parents: Vec<core::Id>,
    /// min(remaining eligible choices - 1) over active parents. None means
    /// there are no active parents; zero suffices for this necessary test.
    pub minimum_choice_slack: Option<i64>,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct CoverageRisk {
    pub router: core::Id,
    pub shallow_choice_risk: bool,
    pub avoidable_component_risk: bool,
    pub omissions: Vec<OmissionTest>,
}

/// Refines the topology-only necessary condition without choosing waypoints,
/// consulting hash seeds, or invoking the routing calculator.
pub fn coverage_risk(profile: &graph::NeighborhoodProfile) -> CoverageRisk {
    let old = risk(profile);
    let parents: Vec<_> = profile
        .boundary_neighbors
        .iter()
        .filter(|(_, v)| !v.is_empty())
        .collect();
    let possible: BTreeSet<_> = profile
        .residual_components
        .iter()
        .filter(|c| c.nodes.len() <= parents.len() && c.distance_histogram.keys().all(|d| *d == 2))
        .flat_map(|c| c.nodes.iter().copied())
        .collect();
    let omissions: Vec<_> = profile
        .residual_components
        .iter()
        .map(|component| {
            let omitted: BTreeSet<_> = component.nodes.iter().copied().collect();
            let counts: Vec<_> = parents
                .iter()
                .map(|(parent, neighbors)| {
                    (
                        **parent,
                        neighbors
                            .iter()
                            .filter(|v| possible.contains(v) && !omitted.contains(v))
                            .count(),
                    )
                })
                .collect();
            OmissionTest {
                omitted_component: component.nodes.clone(),
                blocking_parents: counts
                    .iter()
                    .filter(|(_, count)| *count == 0)
                    .map(|(parent, _)| *parent)
                    .collect(),
                minimum_choice_slack: counts.iter().map(|(_, count)| *count as i64 - 1).min(),
            }
        })
        .collect();
    CoverageRisk {
        router: profile.router,
        shallow_choice_risk: old.shallow_choice_risk,
        avoidable_component_risk: old.shallow_choice_risk
            && omissions.iter().any(|o| o.blocking_parents.is_empty()),
        omissions,
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct CoverageAudit {
    pub version: u32,
    pub graph_id: String,
    pub risks: Vec<CoverageRisk>,
    pub observed_failures: Vec<(u64, core::Id)>,
    pub original_trials: usize,
}

pub fn refine_saved(audit: &GraphAudit) -> Result<CoverageAudit, String> {
    let risks: Vec<_> = audit.profiles.iter().map(coverage_risk).collect();
    let mut observed_failures = vec![];
    for trial in &audit.trials {
        if let Some(error) = &trial.error {
            let core::CalculationError::Unsupported {
                destination,
                reason,
                ..
            } = error
            else {
                return Err(format!("unexpected archived error: {error:?}"));
            };
            if reason != "outer ring has no inner-ring target"
                || !risks
                    .iter()
                    .any(|r| r.router == *destination && r.avoidable_component_risk)
            {
                return Err(format!(
                    "coverage counterexample graph={} seed={} destination={destination}",
                    audit.graph_id, trial.seed
                ));
            }
            observed_failures.push((trial.seed, *destination));
        }
    }
    Ok(CoverageAudit {
        version: 1,
        graph_id: audit.graph_id.clone(),
        risks,
        observed_failures,
        original_trials: audit.trials.len(),
    })
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct RingAudit {
    pub destination: core::Id,
    pub inner_size: usize,
    pub outer_size: usize,
    pub selected_components: usize,
    pub selected_whole_components: bool,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Trial {
    pub seed: u64,
    pub error: Option<core::CalculationError>,
    pub forwarding_digest: Option<String>,
    /// Only the error destination is retained; successful traces are checked
    /// but not serialized. Whole-graph construction stops at its first error.
    pub rejected_ring: Option<RingAudit>,
    /// Post-construction diagnostics, never topology-only predictors. Later
    /// destinations are censored after the first whole-graph rejection.
    pub slack: Vec<ConstructionSlack>,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct ConstructionSlack {
    pub destination: core::Id,
    pub inner_candidates: usize,
    pub residual_requiring_attachment: usize,
    /// Descriptive count balance, NOT a capacity or feasibility deficit: inner
    /// targets are reusable and need not match outer routers one-to-one.
    pub inner_outer_balance: i64,
    /// Margin to the nonempty-inner requirement when outer routers exist.
    /// None means no outer attachment is required; zero is sufficient here.
    pub inner_nonempty_margin: Option<i64>,
    /// eligible candidates - p, ordered by parent ID; negative values indicate
    /// bounded-policy shortening, not necessarily construction failure.
    pub waypoint_choice_slack: BTreeMap<core::Id, i64>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct GraphAudit {
    pub graph_id: String,
    pub profiles: Vec<graph::NeighborhoodProfile>,
    pub risks: Vec<Risk>,
    pub trials: Vec<Trial>,
}

pub fn audit(row: &campaign::CatalogRow, config: &campaign::Config) -> Result<GraphAudit, String> {
    let profiles = graph::neighborhood_profiles(&row.graph)?;
    let risks: Vec<_> = profiles.iter().map(risk).collect();
    let mut trials = vec![];
    for &seed in &config.routing_seeds {
        let task = campaign::Scheduled {
            routing: Routing::Spraypoint,
            seed,
            params: core::Params {
                p: 1,
                h: 1,
                levels: Some(1),
                design_degree: *row.scores.degrees.keys().max().unwrap_or(&1),
            },
            failures: vec![],
            traffic: None,
            flow_ids: 0,
        };
        let case = campaign::case(row, config, &task)?;
        let observed = trace(&case)?;
        let mut rejected_ring = None;
        let mut slack = vec![];
        let mut choices: BTreeMap<core::Id, BTreeMap<core::Id, i64>> = BTreeMap::new();
        for event in &observed.trace.events {
            if let core::ConstructionEvent::Candidates {
                destination,
                router,
                stage,
                ranked,
                limit,
                ..
            } = event
            {
                if stage == "waypoint" {
                    choices
                        .entry(*destination)
                        .or_default()
                        .insert(*router, ranked.len() as i64 - *limit as i64);
                }
            }
            if let core::ConstructionEvent::Rings {
                destination,
                waypoints,
                inner,
                outer,
            } = event
            {
                slack.push(ConstructionSlack {
                    destination: *destination,
                    inner_candidates: inner.len(),
                    residual_requiring_attachment: outer.len(),
                    inner_outer_balance: inner.len() as i64 - outer.len() as i64,
                    inner_nonempty_margin: (!outer.is_empty()).then_some(inner.len() as i64 - 1),
                    waypoint_choice_slack: choices.remove(destination).unwrap_or_default(),
                });
                // Bounded empty-frontier behavior can stop at W0; that is not
                // a selected subset of the residual graph and is not a trap.
                if inner.is_empty() && !outer.is_empty() {
                    let profile = profiles.iter().find(|p| p.router == *destination).unwrap();
                    let flag = risks.iter().find(|p| p.router == *destination).unwrap();
                    let selected: BTreeSet<_> = waypoints.last().unwrap().iter().copied().collect();
                    let selected_components = profile
                        .residual_components
                        .iter()
                        .filter(|c| c.nodes.iter().all(|v| selected.contains(v)))
                        .count();
                    let selected_whole_components = profile.residual_components.iter().all(|c| {
                        let count = c.nodes.iter().filter(|v| selected.contains(v)).count();
                        count == 0 || count == c.nodes.len()
                    });
                    if waypoints.len() != 2
                        || !selected_whole_components
                        || selected_components == 0
                        || !flag.shallow_choice_risk
                    {
                        return Err(format!("obstruction counterexample graph={} seed={seed} destination={destination}", row.id));
                    }
                    rejected_ring = Some(RingAudit {
                        destination: *destination,
                        inner_size: inner.len(),
                        outer_size: outer.len(),
                        selected_components,
                        selected_whole_components,
                    });
                }
            }
        }
        let error = observed.trace.result.as_ref().err().cloned();
        if let Some(error) = &error {
            if !matches!(error, core::CalculationError::Unsupported { reason, .. } if reason == "outer ring has no inner-ring target")
                || rejected_ring.is_none()
            {
                return Err(format!(
                    "unexpected rejection graph={} seed={seed}: {error:?}",
                    row.id
                ));
            }
        }
        trials.push(Trial {
            seed,
            error,
            rejected_ring,
            slack,
            forwarding_digest: observed
                .trace
                .result
                .as_ref()
                .ok()
                .map(|c| core::digest("experiment-fib-v1", &c.forwarding).unwrap()),
        });
    }
    Ok(GraphAudit {
        graph_id: row.id.clone(),
        profiles,
        risks,
        trials,
    })
}
