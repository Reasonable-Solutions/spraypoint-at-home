//! Ideal independent weighted-choice interpretation of a fixed FIB.
//! This is NOT an exact expectation over the frozen deterministic flow hash.
use crate::*;

mod variance;
pub use variance::EdgeMoment;
pub use variance::RoutingVariance;

type Edge = (core::Id, core::Id, core::Id); // link, from, to
type State = (core::Id, core::Context, core::Id); // router, context, destination
type Occupancy = BTreeMap<Edge, f64>;

pub struct Ensemble<'a> {
    state: &'a core::ForwardingState,
    capacities: BTreeMap<Edge, u64>,
    memo: BTreeMap<State, Occupancy>,
    moments: BTreeMap<State, BTreeMap<Edge, (f64, f64)>>,
    visiting: BTreeSet<State>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Contributor {
    pub src: core::Id,
    pub dst: core::Id,
    pub expected_demand: f64,
    pub share: f64,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct EdgeLoad {
    pub link: core::Id,
    pub from: core::Id,
    pub to: core::Id,
    pub capacity: u64,
    pub expected_demand: f64,
    pub utilization: f64,
    /// Sum over endpoint pairs of squared utilization contributions.
    pub pair_utilization_squares: f64,
    /// Sum over unordered distinct endpoint pairs of u_pair_a * u_pair_b.
    pub cross_pair_products: f64,
    /// Inverse concentration of endpoint-pair contributions on this edge.
    pub effective_pairs: Option<f64>,
    pub top_contributors: Vec<Contributor>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Profile {
    pub model: String,
    pub offered_demand: f64,
    pub total_link_demand: f64,
    pub total_directional_capacity: f64,
    pub capacity_weighted_mean_utilization: f64,
    pub peak_expected_utilization: f64,
    pub peak_to_mean: f64,
    pub capacity_weighted_utilization_variance: f64,
    pub edges: Vec<EdgeLoad>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct LocalConcentration {
    pub model: String,
    /// Deterministic argmax of expected utilization, never measured load.
    pub peak_link: core::Id,
    pub peak_from: core::Id,
    pub peak_to: core::Id,
    pub peak_expected_utilization: f64,
    pub peak_flow_contribution_squares: f64,
    pub peak_effective_flows: f64,
    pub peak_root_hhi: f64,
    /// Square root of HHI's squared-utilization-weighted mean.
    pub load_weighted_root_hhi: f64,
}

impl<'a> Ensemble<'a> {
    /// Concentration of expected per-flow contributions, not allocation variance.
    /// q is expected traversal COUNT; q^2 is not E[count^2].
    pub fn local_concentration(&mut self, case: &Case) -> Result<LocalConcentration, String> {
        let mut pairs: BTreeMap<(u32, u32), (f64, f64)> = BTreeMap::new();
        for f in &case.flows {
            let demand = f.demand as f64 * case.demand_scale.value();
            if !demand.is_finite() || demand <= 0.0 || f.src == f.dst {
                return Err("local concentration requires positive finite non-self flows".into());
            }
            let pair = pairs.entry((f.src, f.dst)).or_default();
            pair.0 += demand;
            pair.1 += demand * demand;
        }
        let mut edges: BTreeMap<Edge, (f64, f64)> = BTreeMap::new();
        for ((src, dst), (sum, squares)) in pairs {
            for (edge, count) in self.occupancy((src, core::Context::Spray, dst))? {
                let capacity = self.capacities[&edge] as f64;
                let e = edges.entry(edge).or_default();
                e.0 += sum * count / capacity;
                e.1 += squares * (count / capacity).powi(2);
            }
        }
        // BTree iteration and strict comparison choose smallest edge tuple on ties.
        let mut peak = None;
        let (mut all_squares, mut all_load_squares) = (0.0, 0.0);
        for (&edge, &(load, squares)) in &edges {
            if !load.is_finite() || !squares.is_finite() {
                return Err("nonfinite local contribution".into());
            }
            if peak.is_none_or(|(_, (best, _))| load > best) {
                peak = Some((edge, (load, squares)));
            }
            all_squares += squares;
            all_load_squares += load * load;
        }
        let ((peak_link, peak_from, peak_to), (load, squares)) =
            peak.ok_or("empty local profile")?;
        if load <= 0.0 || squares <= 0.0 {
            return Err("empty peak contributions".into());
        }
        Ok(LocalConcentration {
            model: "expected-flow-contribution-v1".into(),
            peak_link,
            peak_from,
            peak_to,
            peak_expected_utilization: load,
            peak_flow_contribution_squares: squares,
            peak_effective_flows: load * load / squares,
            peak_root_hhi: squares.sqrt() / load,
            load_weighted_root_hhi: (all_squares / all_load_squares).sqrt(),
        })
    }

    pub fn new(case: &Case, state: &'a core::ForwardingState) -> Result<Self, String> {
        if !case.failures.is_empty()
            || case.graph.nodes.iter().any(|n| !n.up)
            || case.graph.edges.iter().any(|e| !e.up)
        {
            return Err("ensemble v1 requires an intact graph".into());
        }
        let (topology, hosts) = adapt(&case.graph)?;
        let hosts: Vec<_> = hosts
            .into_iter()
            .filter(|h| case.endpoints.contains(&h.id))
            .collect();
        core::validate_forwarding(&topology, &hosts, state)?;
        let mut capacities = BTreeMap::new();
        for e in &case.graph.edges {
            capacities.insert((e.id, e.a, e.b), e.capacity);
            capacities.insert((e.id, e.b, e.a), e.capacity);
        }
        Ok(Self {
            state,
            capacities,
            memo: BTreeMap::new(),
            moments: BTreeMap::new(),
            visiting: BTreeSet::new(),
        })
    }

    fn occupancy(&mut self, key: State) -> Result<Occupancy, String> {
        if let Some(value) = self.memo.get(&key) {
            return Ok(value.clone());
        }
        if !self.visiting.insert(key) {
            return Err("loop in expected forwarding ensemble".into());
        }
        let (router, context, dst) = key;
        let fib = self.state.routers.get(&router).ok_or("missing router")?;
        let entry = fib.table(context).get(&dst).ok_or("missing destination")?;
        let mut result = BTreeMap::new();
        match entry.action {
            core::Action::Deliver { host, .. } if host == dst => {}
            core::Action::Group { id } => {
                let hops = fib.groups.get(&id).ok_or("missing group")?.clone();
                let total = hops
                    .iter()
                    .try_fold(0u64, |sum, h| sum.checked_add(h.weight as u64))
                    .ok_or("weight overflow")?;
                if total == 0 {
                    return Err("zero total weight".into());
                }
                for hop in hops.iter() {
                    let probability = hop.weight as f64 / total as f64;
                    let edge = (hop.link, router, hop.neighbor);
                    if !self.capacities.contains_key(&edge) {
                        return Err("invalid directed edge".into());
                    }
                    *result.entry(edge).or_insert(0.0) += probability;
                    for (edge, count) in
                        self.occupancy((hop.neighbor, core::Context::Pointing, dst))?
                    {
                        *result.entry(edge).or_insert(0.0) += probability * count;
                    }
                }
            }
            _ => return Err("requested ensemble does not deliver to destination".into()),
        }
        self.visiting.remove(&key);
        self.memo.insert(key, result.clone());
        Ok(result)
    }

    /// Pair demands are normalized before this call; flow IDs/hash seeds are
    /// intentionally absent. Memoized expectations count edge traversals, not
    /// merely presence, and respect both forwarding contexts.
    pub fn profile(&mut self, demands: &BTreeMap<(u32, u32), f64>) -> Result<Profile, String> {
        if demands.is_empty() || demands.values().any(|d| !d.is_finite() || *d <= 0.0) {
            return Err("require positive finite pair demands".into());
        }
        let mut contributions: BTreeMap<Edge, Vec<Contributor>> =
            self.capacities.keys().map(|&e| (e, vec![])).collect();
        for (&(src, dst), &demand) in demands {
            if src == dst {
                return Err("ensemble v1 excludes self traffic".into());
            }
            for (edge, count) in self.occupancy((src, core::Context::Spray, dst))? {
                if count > 0.0 {
                    contributions
                        .get_mut(&edge)
                        .ok_or("unknown edge")?
                        .push(Contributor {
                            src,
                            dst,
                            expected_demand: demand * count,
                            share: 0.0,
                        });
                }
            }
        }
        let mut edges = vec![];
        for ((link, from, to), mut pairs) in contributions {
            let capacity = self.capacities[&(link, from, to)];
            let load: f64 = pairs.iter().map(|p| p.expected_demand).sum();
            let squares: f64 = pairs
                .iter()
                .map(|p| (p.expected_demand / capacity as f64).powi(2))
                .sum();
            let utilization = load / capacity as f64;
            for p in &mut pairs {
                p.share = p.expected_demand / load;
            }
            pairs.sort_by(|a, b| {
                b.expected_demand
                    .total_cmp(&a.expected_demand)
                    .then((a.src, a.dst).cmp(&(b.src, b.dst)))
            });
            pairs.truncate(5);
            edges.push(EdgeLoad {
                link,
                from,
                to,
                capacity,
                expected_demand: load,
                utilization,
                pair_utilization_squares: squares,
                cross_pair_products: ((utilization * utilization - squares) / 2.0).max(0.0),
                effective_pairs: if squares > 0.0 {
                    Some(utilization * utilization / squares)
                } else {
                    None
                },
                top_contributors: pairs,
            });
        }
        let total_link_demand: f64 = edges.iter().map(|e| e.expected_demand).sum();
        let total_directional_capacity: f64 = edges.iter().map(|e| e.capacity as f64).sum();
        let mean = total_link_demand / total_directional_capacity;
        let peak = edges.iter().map(|e| e.utilization).fold(0.0, f64::max);
        if !mean.is_finite() || mean <= 0.0 {
            return Err("invalid mean expected load".into());
        }
        let variance = edges
            .iter()
            .map(|e| e.capacity as f64 * (e.utilization - mean).powi(2))
            .sum::<f64>()
            / total_directional_capacity;
        Ok(Profile {
            model: "independent-weighted-nexthop-v1".into(),
            offered_demand: demands.values().sum(),
            total_link_demand,
            total_directional_capacity,
            capacity_weighted_mean_utilization: mean,
            peak_expected_utilization: peak,
            peak_to_mean: peak / mean,
            capacity_weighted_utilization_variance: variance,
            edges,
        })
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Observation {
    pub treatment: allocation::Treatment,
    pub graph_digest: String,
    pub forwarding_digest: Option<String>,
    pub matrix_digest: String,
    pub error: Option<core::CalculationError>,
    pub profile: Option<Profile>,
}

pub fn execute(
    request: &allocation::Request,
    mut emit: impl FnMut(Observation) -> Result<(), String>,
) -> Result<(), String> {
    let tasks = allocation::schedule(request)?;
    // All original flow counts have identical normalized pair demands; one
    // representative hash/count is sufficient for this idealized expectation.
    let mut index = 0;
    while index < tasks.len() {
        let first = &tasks[index];
        let case = allocation::case(request, first)?;
        let calc = calculate(&case, &case.graph);
        if let Err(error) = &calc {
            if !matches!(error, core::CalculationError::Unsupported { .. }) {
                return Err(format!("unexpected calculation error: {error:?}"));
            }
        }
        let digest = calc
            .as_ref()
            .ok()
            .map(|c| core::digest("experiment-fib-v1", &c.forwarding))
            .transpose()
            .map_err(|e| e.to_string())?;
        let mut ensemble = calc
            .as_ref()
            .ok()
            .map(|c| Ensemble::new(&case, &c.forwarding))
            .transpose()?;
        let end = tasks[index..]
            .iter()
            .position(|t| {
                (t.routing.clone(), t.h, t.routing_seed)
                    != (first.routing.clone(), first.h, first.routing_seed)
            })
            .map_or(tasks.len(), |i| index + i);
        for task in &tasks[index..end] {
            if task.flow_ids != request.flow_counts[0] || task.flow_seed != request.flow_seeds[0] {
                continue;
            }
            let case = allocation::case(request, task)?;
            let mut demands = BTreeMap::new();
            for f in &case.flows {
                *demands.entry((f.src, f.dst)).or_insert(0.0) +=
                    f.demand as f64 * case.demand_scale.value();
            }
            emit(Observation {
                treatment: task.clone(),
                graph_digest: case.graph.digest()?,
                forwarding_digest: digest.clone(),
                matrix_digest: graph::digest(&(&case.flows, case.demand_scale))?,
                error: calc.as_ref().err().cloned(),
                profile: ensemble.as_mut().map(|e| e.profile(&demands)).transpose()?,
            })?;
        }
        index = end;
    }
    Ok(())
}
