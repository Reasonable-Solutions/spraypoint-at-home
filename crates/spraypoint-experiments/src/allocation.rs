//! Fixed-FIB traffic/hash replication. Routing and flow interpretation remain
//! in the existing calculator and measurement path; no allocation optimizer.
use crate::*;

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Request {
    pub version: u32,
    pub graph: graph::Network,
    pub routing_seeds: Vec<u64>,
    pub traffic_seeds: Vec<u64>,
    pub flow_seeds: Vec<u64>,
    pub flow_counts: Vec<u32>,
    /// Optional diagnostic projection; false preserves allocation-v1 output.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub include_construction: bool,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct Treatment {
    pub routing: Routing,
    pub h: usize,
    pub routing_seed: u64,
    pub traffic: String,
    pub traffic_seed: u64,
    pub flow_seed: u64,
    pub flow_ids: u32,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Metrics {
    pub max_utilization: graph::Rational,
    pub offered_demand: graph::Rational,
    pub delivered_demand: graph::Rational,
    pub delivered_flows: usize,
    pub mean_hops: f64,
    pub mean_sampled_paths: f64,
    pub mean_permitted_paths: f64,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Observation {
    pub treatment: Treatment,
    pub case_digest: String,
    pub graph_digest: String,
    pub matrix_digest: String,
    pub forwarding_digest: Option<String>,
    pub error: Option<core::CalculationError>,
    pub metrics: Option<Metrics>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub construction: Option<Construction>,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct Construction {
    /// One entry per destination, in calculator order; requested ell is 1.
    pub achieved_levels: Vec<usize>,
    pub warnings: Vec<String>,
}

fn unique<T: Ord + Copy>(values: &[T]) -> bool {
    !values.is_empty() && values.iter().copied().collect::<BTreeSet<_>>().len() == values.len()
}

pub fn schedule(request: &Request) -> Result<Vec<Treatment>, String> {
    if request.version != 1
        || !unique(&request.routing_seeds)
        || !unique(&request.traffic_seeds)
        || !unique(&request.flow_seeds)
        || !unique(&request.flow_counts)
        || request.flow_counts.contains(&0)
    {
        return Err("allocation v1 requires nonempty unique seeds and positive flow counts".into());
    }
    let (topology, _) = adapt(&request.graph)?;
    if request.graph.nodes.len() < 2
        || request.graph.nodes.iter().any(|n| !n.up)
        || request.graph.edges.iter().any(|e| !e.up)
        || topology
            .graph()
            .distances([request.graph.nodes[0].id])
            .len()
            != request.graph.nodes.len()
    {
        return Err(
            "allocation v1 requires an intact connected graph with at least two nodes".into(),
        );
    }
    let mut tasks = vec![];
    for &routing_seed in &request.routing_seeds {
        for (routing, h) in [
            (Routing::Spraypoint, 1),
            (Routing::Spraypoint, 2),
            (Routing::SpfEcmp, 1),
            (Routing::SpfSingle, 1),
        ] {
            for traffic in ["all-pairs", "hub", "permutation"] {
                // All-pairs is independent of traffic seed. Do not manufacture
                // repeated observations and label them independent matrices.
                let seeds = if traffic == "all-pairs" {
                    &request.traffic_seeds[..1]
                } else {
                    &request.traffic_seeds[..]
                };
                for &traffic_seed in seeds {
                    for &flow_ids in &request.flow_counts {
                        for &flow_seed in &request.flow_seeds {
                            tasks.push(Treatment {
                                routing: routing.clone(),
                                h,
                                routing_seed,
                                traffic: traffic.into(),
                                traffic_seed,
                                flow_seed,
                                flow_ids,
                            });
                        }
                    }
                }
            }
        }
    }
    Ok(tasks)
}

pub fn case(request: &Request, task: &Treatment) -> Result<Case, String> {
    let (topology, hosts) = adapt(&request.graph)?;
    let flows =
        spraypoint_sim::traffic_matrix(&hosts, task.flow_ids, task.traffic_seed, &task.traffic)?;
    let demand: u128 = flows.iter().map(|f| f.demand as u128).sum();
    let degree = topology
        .graph()
        .adj
        .values()
        .map(Vec::len)
        .max()
        .unwrap_or(1);
    let mut case = Case {
        version: 1,
        graph: request.graph.clone(),
        routing: task.routing.clone(),
        policy: core::ConstructionPolicy::BoundedSmallV1,
        params: core::Params {
            p: if task.routing == Routing::Spraypoint {
                2
            } else {
                1
            },
            h: task.h,
            levels: Some(if task.routing == Routing::Spraypoint {
                1
            } else {
                0
            }),
            design_degree: degree,
        },
        routing_seed: task.routing_seed,
        flow_seed: task.flow_seed,
        endpoints: hosts.iter().map(|h| h.id).collect(),
        flows,
        failures: vec![],
        demand_scale: graph::Rational::new(hosts.len() as u128, demand),
        path_budget: 100_000,
        packing_budget: 1_000_000,
    };
    normalize_case(&mut case)?;
    Ok(case)
}

/// Stream observations, retaining only one calculation/path cache at a time.
pub fn execute(
    request: &Request,
    mut emit: impl FnMut(Observation) -> Result<(), String>,
) -> Result<(), String> {
    let tasks = schedule(request)?;
    let mut previous = None;
    let mut calculation = None;
    let mut forwarding_digest = None;
    let mut paths = BTreeMap::new();
    for task in tasks {
        let case = case(request, &task)?;
        let key = (task.routing.clone(), task.h, task.routing_seed);
        if previous.as_ref() != Some(&key) {
            calculation = Some(calculate(&case, &case.graph));
            if let Some(Err(error)) = &calculation {
                if !matches!(error, core::CalculationError::Unsupported { .. })
                    || task.routing != Routing::Spraypoint
                {
                    return Err(format!(
                        "unexpected calculation failure {error:?}; complete case: {}",
                        String::from_utf8(graph::json(&case)?).unwrap()
                    ));
                }
            }
            forwarding_digest = calculation
                .as_ref()
                .unwrap()
                .as_ref()
                .ok()
                .map(|c| core::digest("experiment-fib-v1", &c.forwarding))
                .transpose()
                .map_err(|e| e.to_string())?;
            paths.clear();
            previous = Some(key);
        }
        let calc = calculation.as_ref().unwrap();
        let metrics = if let Ok(calc) = calc {
            let m = measure_cached(&case, &case.graph, &calc.forwarding, &mut paths)?;
            if m.offered_demand != m.delivered_demand
                || m.pairs.iter().any(|p| !p.permitted.complete)
            {
                return Err(format!(
                    "incomplete allocation measurement; complete case: {}",
                    String::from_utf8(graph::json(&case)?).unwrap()
                ));
            }
            Some(Metrics {
                max_utilization: m.max_utilization,
                offered_demand: m.offered_demand,
                delivered_demand: m.delivered_demand,
                delivered_flows: m.delivered_flows,
                mean_hops: m.hop_histogram.iter().map(|(h, n)| h * n).sum::<usize>() as f64
                    / m.delivered_flows as f64,
                mean_sampled_paths: m.pairs.iter().map(|p| p.sampled_paths).sum::<usize>() as f64
                    / m.pairs.len() as f64,
                mean_permitted_paths: m
                    .pairs
                    .iter()
                    .map(|p| p.permitted.path_count)
                    .sum::<usize>() as f64
                    / m.pairs.len() as f64,
            })
        } else {
            None
        };
        emit(Observation {
            case_digest: graph::digest(&case)?,
            graph_digest: case.graph.digest()?,
            matrix_digest: graph::digest(&(&case.flows, case.demand_scale))?,
            forwarding_digest: forwarding_digest.clone(),
            error: calc.as_ref().err().cloned(),
            metrics,
            construction: if request.include_construction {
                calc.as_ref().ok().map(|c| Construction {
                    achieved_levels: c.levels.iter().map(|l| l.waypoints.len() - 1).collect(),
                    warnings: c.warnings.clone(),
                })
            } else {
                None
            },
            treatment: task,
        })?;
    }
    Ok(())
}
