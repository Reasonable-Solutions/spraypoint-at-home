//! Family-transfer experiments with independently controlled pair/flow skew.
//! Reuses the calculator, flow tracer, allowed-path cache and FIB ensemble.
use crate::*;

/// Workload-only entrypoint; callers choose routing parameters separately.
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TrafficRequest {
    pub version: u32,
    pub graph: graph::Network,
    pub pattern: String,
    pub traffic_seed: u64,
    pub pair_seed: Option<u64>,
    pub size_seed: u64,
    pub flow_ids: u32,
    pub sizes: Sizes,
}
pub fn traffic(r: &TrafficRequest) -> Result<Case, String> {
    if r.version != 1
        || !["permutation", "permutation-derangement-v1"].contains(&r.pattern.as_str())
    {
        return Err("invalid regime traffic version/pattern".into());
    }
    let request = Request {
        version: 1,
        allocation: allocation::Request {
            version: 1,
            graph: r.graph.clone(),
            routing_seeds: vec![0],
            traffic_seeds: vec![r.traffic_seed],
            flow_seeds: vec![0],
            flow_counts: vec![r.flow_ids],
            include_construction: false,
        },
        size_seeds: vec![r.size_seed],
        pair_seeds: r.pair_seed.into_iter().collect(),
        edge_local: false,
        routing_variance: false,
    };
    let task = Treatment {
        base: allocation::Treatment {
            routing: Routing::SpfEcmp,
            h: 1,
            routing_seed: 0,
            traffic: r.pattern.clone(),
            traffic_seed: r.traffic_seed,
            flow_seed: 0,
            flow_ids: r.flow_ids,
        },
        sizes: r.sizes,
        size_seed: r.size_seed,
        pair_seed: r.pair_seed,
    };
    case(&request, &task)
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Request {
    pub version: u32,
    pub allocation: allocation::Request,
    pub size_seeds: Vec<u64>,
    /// Optional pair-demand treatments: floor(P/5), at least one, carry 80%.
    /// Empty preserves the original schedule and serialized observations.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub pair_seeds: Vec<u64>,
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub edge_local: bool,
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub routing_variance: bool,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Sizes {
    Equal,
    Elephant80,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Treatment {
    pub base: allocation::Treatment,
    pub sizes: Sizes,
    pub size_seed: u64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub pair_seed: Option<u64>,
}

pub fn schedule(r: &Request) -> Result<Vec<Treatment>, String> {
    if r.version != 1
        || r.size_seeds.is_empty()
        || r.size_seeds.iter().collect::<BTreeSet<_>>().len() != r.size_seeds.len()
        || r.pair_seeds.iter().collect::<BTreeSet<_>>().len() != r.pair_seeds.len()
    {
        return Err("weighted v1 needs nonempty unique size seeds".into());
    }
    let mut result = vec![];
    for base in allocation::schedule(&r.allocation)? {
        if base.traffic == "hub" {
            continue;
        }
        result.push(Treatment {
            base: base.clone(),
            sizes: Sizes::Equal,
            size_seed: r.size_seeds[0],
            pair_seed: None,
        });
        for &size_seed in &r.size_seeds {
            result.push(Treatment {
                base: base.clone(),
                sizes: Sizes::Elephant80,
                size_seed,
                pair_seed: None,
            });
        }
    }
    Ok(result
        .into_iter()
        .flat_map(|t| {
            let mut treatments = vec![t.clone()];
            for &seed in &r.pair_seeds {
                treatments.push(Treatment {
                    pair_seed: Some(seed),
                    ..t.clone()
                });
            }
            treatments
        })
        .collect())
}

pub fn case(r: &Request, t: &Treatment) -> Result<Case, String> {
    let mut c = allocation::case(&r.allocation, &t.base)?;
    let mut pairs: BTreeMap<(u32, u32), Vec<usize>> = BTreeMap::new();
    for (i, f) in c.flows.iter().enumerate() {
        pairs.entry((f.src, f.dst)).or_default().push(i);
    }
    for (&(src, dst), indices) in &pairs {
        let k = indices.len() as u64;
        let elephant = *indices
            .iter()
            .min_by_key(|&&i| {
                (
                    core::mix(
                        t.size_seed
                            ^ core::mix(((src as u64) << 32) | dst as u64)
                            ^ core::mix(c.flows[i].flow_id),
                    ),
                    c.flows[i].flow_id,
                )
            })
            .ok_or("empty pair")?;
        for &i in indices {
            c.flows[i].demand = if t.sizes == Sizes::Elephant80 && k > 1 && i == elephant {
                4 * (k - 1)
            } else {
                1
            };
        }
    }
    if let Some(seed) = t.pair_seed {
        let p = pairs.len();
        if p < 2 {
            return Err("pair skew requires at least two endpoint pairs".into());
        }
        let q = (p / 5).max(1);
        let mut ranked: Vec<_> = pairs.keys().copied().collect();
        ranked.sort_by_key(|&(s, d)| {
            (
                core::mix(seed ^ 0x50414952534b4557 ^ ((s as u64) << 32) ^ d as u64),
                s,
                d,
            )
        });
        let heavy: BTreeSet<_> = ranked.into_iter().take(q).collect();
        for (&pair, indices) in &pairs {
            let factor = if heavy.contains(&pair) {
                4 * (p - q)
            } else {
                q
            };
            let factor = u64::try_from(factor).map_err(|_| "pair factor overflow")?;
            for &i in indices {
                c.flows[i].demand = c.flows[i]
                    .demand
                    .checked_mul(factor)
                    .ok_or("pair demand overflow")?;
            }
        }
    }
    let total: u128 = c.flows.iter().map(|f| f.demand as u128).sum();
    c.demand_scale = graph::Rational::new(c.endpoints.len() as u128, total);
    normalize_case(&mut c)?;
    Ok(c)
}

pub fn pair_demands(c: &Case) -> Vec<(u32, u32, graph::Rational)> {
    let mut pairs: BTreeMap<(u32, u32), u128> = BTreeMap::new();
    for f in &c.flows {
        *pairs.entry((f.src, f.dst)).or_default() += f.demand as u128;
    }
    pairs
        .into_iter()
        .map(|((s, d), v)| {
            (
                s,
                d,
                graph::Rational::new(v * c.demand_scale.numerator, c.demand_scale.denominator),
            )
        })
        .collect()
}

/// Mean inverse-Herfindahl count within endpoint pairs, not physical paths.
pub fn effective_flows(c: &Case) -> f64 {
    let mut pairs: BTreeMap<(u32, u32), (f64, f64)> = BTreeMap::new();
    for f in &c.flows {
        let p = pairs.entry((f.src, f.dst)).or_default();
        p.0 += f.demand as f64;
        p.1 += (f.demand as f64).powi(2);
    }
    pairs
        .values()
        .map(|(sum, squares)| sum * sum / squares)
        .sum::<f64>()
        / pairs.len() as f64
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Expected {
    pub model: String,
    pub total_link_demand: f64,
    pub peak_expected_utilization: f64,
    pub peak_to_mean: f64,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Actual {
    pub peak_utilization: graph::Rational,
    pub offered_demand: graph::Rational,
    pub delivered_demand: graph::Rational,
    pub total_link_demand: f64,
    pub demand_weighted_mean_hops: f64,
    pub mean_sampled_paths: f64,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Observation {
    pub treatment: Treatment,
    pub graph_digest: String,
    pub case_digest: String,
    pub pair_demand_digest: String,
    pub flow_digest: String,
    pub forwarding_digest: Option<String>,
    pub error: Option<core::CalculationError>,
    pub effective_flows_per_pair: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub effective_pairs: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub effective_flows_total: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub edge_local: Option<ensemble::LocalConcentration>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub routing_variance: Option<ensemble::RoutingVariance>,
    pub expected: Option<Expected>,
    pub actual: Option<Actual>,
}

pub fn execute(
    r: &Request,
    mut emit: impl FnMut(Observation) -> Result<(), String>,
) -> Result<(), String> {
    let tasks = schedule(r)?;
    let mut index = 0;
    while index < tasks.len() {
        let first = &tasks[index];
        let initial = case(r, first)?;
        let calc = calculate(&initial, &initial.graph);
        if let Err(e) = &calc {
            if !matches!(e, core::CalculationError::Unsupported { .. }) {
                return Err(format!("unexpected calculation error: {e:?}"));
            }
        }
        let fib_digest = calc
            .as_ref()
            .ok()
            .map(|c| core::digest("experiment-fib-v1", &c.forwarding))
            .transpose()
            .map_err(|e| e.to_string())?;
        let mut ensemble = calc
            .as_ref()
            .ok()
            .map(|c| ensemble::Ensemble::new(&initial, &c.forwarding))
            .transpose()?;
        let mut expected_cache: BTreeMap<String, Expected> = BTreeMap::new();
        let mut local_cache = BTreeMap::new();
        let mut variance_cache = BTreeMap::new();
        let mut paths = BTreeMap::new();
        let end = tasks[index..]
            .iter()
            .position(|t| {
                (t.base.routing.clone(), t.base.h, t.base.routing_seed)
                    != (
                        first.base.routing.clone(),
                        first.base.h,
                        first.base.routing_seed,
                    )
            })
            .map_or(tasks.len(), |n| index + n);
        for task in &tasks[index..end] {
            let c = case(r, task)?;
            let demands = pair_demands(&c);
            let pair_digest = graph::digest(&demands)?;
            let flow_digest = graph::digest(&(&c.flows, c.demand_scale))?;
            if r.routing_variance {
                if let Some(e) = &mut ensemble {
                    if !variance_cache.contains_key(&flow_digest) {
                        variance_cache.insert(flow_digest.clone(), e.routing_variance(&c)?);
                    }
                }
            }
            if r.edge_local {
                if let Some(e) = &mut ensemble {
                    if !local_cache.contains_key(&flow_digest) {
                        local_cache.insert(flow_digest.clone(), e.local_concentration(&c)?);
                    }
                }
            }
            let concentration = if r.pair_seeds.is_empty() {
                None
            } else {
                let total: f64 = c.flows.iter().map(|f| f.demand as f64).sum();
                let square_sum: f64 = c.flows.iter().map(|f| (f.demand as f64).powi(2)).sum();
                let pair_total: f64 = demands.iter().map(|(_, _, v)| v.value()).sum();
                let pair_squares: f64 = demands.iter().map(|(_, _, v)| v.value().powi(2)).sum();
                Some((
                    pair_total * pair_total / pair_squares,
                    total * total / square_sum,
                ))
            };
            if let Some(e) = &mut ensemble {
                if !expected_cache.contains_key(&pair_digest) {
                    let p = e.profile(
                        &demands
                            .iter()
                            .map(|(s, d, v)| ((*s, *d), v.value()))
                            .collect(),
                    )?;
                    expected_cache.insert(
                        pair_digest.clone(),
                        Expected {
                            model: p.model,
                            total_link_demand: p.total_link_demand,
                            peak_expected_utilization: p.peak_expected_utilization,
                            peak_to_mean: p.peak_to_mean,
                        },
                    );
                }
            }
            let actual = if let Ok(calc) = &calc {
                let m = measure_cached(&c, &c.graph, &calc.forwarding, &mut paths)?;
                if m.offered_demand != m.delivered_demand
                    || m.pairs.iter().any(|p| !p.permitted.complete)
                {
                    return Err(format!(
                        "incomplete weighted measurement; case {}",
                        String::from_utf8(graph::json(&c)?).unwrap()
                    ));
                }
                let work: f64 = m.directional_load.iter().map(|l| l.demand.value()).sum();
                Some(Actual {
                    peak_utilization: m.max_utilization,
                    offered_demand: m.offered_demand,
                    delivered_demand: m.delivered_demand,
                    total_link_demand: work,
                    demand_weighted_mean_hops: work / m.offered_demand.value(),
                    mean_sampled_paths: m.pairs.iter().map(|p| p.sampled_paths).sum::<usize>()
                        as f64
                        / m.pairs.len() as f64,
                })
            } else {
                None
            };
            emit(Observation {
                treatment: task.clone(),
                graph_digest: c.graph.digest()?,
                case_digest: graph::digest(&c)?,
                pair_demand_digest: pair_digest.clone(),
                flow_digest: flow_digest.clone(),
                forwarding_digest: fib_digest.clone(),
                error: calc.as_ref().err().cloned(),
                effective_flows_per_pair: effective_flows(&c),
                effective_pairs: concentration.map(|x| x.0),
                effective_flows_total: concentration.map(|x| x.1),
                edge_local: local_cache.get(&flow_digest).cloned(),
                routing_variance: variance_cache.get(&flow_digest).cloned(),
                expected: expected_cache.get(&pair_digest).cloned(),
                actual,
            })?;
        }
        index = end;
    }
    Ok(())
}
