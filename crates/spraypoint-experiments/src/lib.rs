//! Experiments interpret the existing calculator's declarative state. No
//! independent SprayPoint or shortest-path routing algorithm lives here.
pub mod allocation;
pub mod campaign;
pub mod construction;
pub mod ensemble;
pub mod obstruction;
mod paths;
pub mod realization;
pub mod weighted;
pub use paths::*;
use serde::{Deserialize, Serialize};
use spraypoint_core as core;
use spraypoint_graph as graph;
use spraypoint_sim::{Flow, FlowResult, FlowTracer, Outcome};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum Routing {
    Spraypoint,
    SpfEcmp,
    SpfSingle,
}
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Case {
    pub version: u32,
    pub graph: graph::Network,
    pub routing: Routing,
    pub policy: core::ConstructionPolicy,
    pub params: core::Params,
    pub routing_seed: u64,
    pub flow_seed: u64,
    /// Explicit endpoint subset; an empty subset is valid zero traffic.
    pub endpoints: Vec<core::Id>,
    pub flows: Vec<Flow>,
    pub failures: Vec<graph::Failure>,
    /// Integer demands are multiplied by this common exact normalization.
    pub demand_scale: graph::Rational,
    pub path_budget: usize,
    pub packing_budget: usize,
}
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct PairObservation {
    pub src: core::Id,
    pub dst: core::Id,
    pub shortest_hops: Option<usize>,
    pub permitted: PathMetrics,
    pub sampled_paths: usize,
    pub sampled_first_hops: usize,
}
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Load {
    pub link: core::Id,
    pub from: core::Id,
    pub to: core::Id,
    pub demand: graph::Rational,
    pub capacity: u64,
    pub utilization: graph::Rational,
}
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Measurement {
    pub delivered_flows: usize,
    pub physically_unreachable_flows: usize,
    pub flow_results: Vec<FlowResult>,
    pub pairs: Vec<PairObservation>,
    pub directional_load: Vec<Load>,
    pub offered_demand: graph::Rational,
    pub reachable_demand: graph::Rational,
    pub delivered_demand: graph::Rational,
    pub max_utilization: graph::Rational,
    /// Demand scaling at which the most loaded full-duplex direction saturates;
    /// not a packet/queue/TCP throughput prediction.
    pub capacity_limited_scale: Option<graph::Rational>,
    pub hop_histogram: BTreeMap<usize, usize>,
}
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct ResultRow {
    pub case_digest: String,
    pub graph_digest: String,
    pub failed_graph_digest: String,
    pub calculation: Result<core::Calculation, core::CalculationError>,
    pub measurement: Option<Measurement>,
    pub reconcile_operations: usize,
    pub restoration_matches: Option<bool>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct ConstructionTrace {
    pub case: Case,
    pub case_digest: String,
    pub graph_digest: String,
    pub trace: core::TracedCalculation,
}

/// Trace construction only; no flow measurements or restoration calculation.
pub fn trace(case: &Case) -> Result<ConstructionTrace, String> {
    let mut case = case.clone();
    normalize_case(&mut case)?;
    if case.routing != Routing::Spraypoint {
        return Err("construction tracing requires spraypoint routing".into());
    }
    let network = case.graph.fail(&case.failures)?;
    let (topology, hosts) = adapt(&network)?;
    let hosts: Vec<_> = hosts
        .into_iter()
        .filter(|h| case.endpoints.contains(&h.id))
        .collect();
    let trace = core::calculate_traced(
        &topology,
        &hosts,
        case.routing_seed,
        &core::Strategy::Spraypoint {
            params: case.params,
        },
        case.policy,
    );
    Ok(ConstructionTrace {
        case_digest: graph::digest(&case)?,
        graph_digest: network.digest()?,
        case,
        trace,
    })
}

/// Adapter keeps external node/edge IDs. Interface IDs are deterministic dense
/// slots independent of failures. Costs must be uniform: core routes in hops.
pub fn adapt(network: &graph::Network) -> Result<(core::Topology, Vec<core::Host>), String> {
    let mut network = network.clone();
    network.normalize()?;
    if network.edges.iter().any(|e| {
        network
            .edges
            .first()
            .is_some_and(|first| e.cost != first.cost)
    }) {
        return Err(
            "weighted routing experiments are not supported: edge costs must be uniform".into(),
        );
    }
    let n = network.nodes.len();
    if n > 65536 {
        return Err("host-address adapter supports at most 65536 routers".into());
    }
    let mut topology = core::Topology {
        routers: vec![],
        interfaces: vec![],
        links: vec![],
    };
    let mut hosts = vec![];
    for (index, node) in network.nodes.iter().enumerate() {
        let interface = index as u32;
        topology.routers.push(core::Router {
            id: node.id,
            up: node.up,
        });
        topology.interfaces.push(core::Interface {
            id: interface,
            router: node.id,
            context: core::Context::Spray,
            up: true,
        });
        hosts.push(core::Host {
            id: node.id,
            router: node.id,
            interface,
            prefix: core::Prefix {
                network: 0x0a000000 + index as u32 * 256,
                length: 24,
            },
            address: 0x0a000001 + index as u32 * 256,
        });
    }
    for (index, edge) in network.edges.iter().enumerate() {
        let a = u32::try_from(n + 2 * index).map_err(|_| "interface ID overflow")?;
        let b = a.checked_add(1).ok_or("interface ID overflow")?;
        topology.interfaces.push(core::Interface {
            id: a,
            router: edge.a,
            context: core::Context::Pointing,
            up: true,
        });
        topology.interfaces.push(core::Interface {
            id: b,
            router: edge.b,
            context: core::Context::Pointing,
            up: true,
        });
        topology.links.push(core::Link {
            id: edge.id,
            a,
            b,
            capacity: edge.capacity,
            latency: 1,
            up: edge.up,
        });
    }
    topology.validate(&hosts).map_err(|e| format!("{e:?}"))?;
    Ok((topology, hosts))
}
pub fn calculate(
    case: &Case,
    network: &graph::Network,
) -> Result<core::Calculation, core::CalculationError> {
    let (topology, hosts) =
        adapt(network).map_err(|detail| core::CalculationError::Invalid { detail })?;
    let hosts: Vec<_> = hosts
        .into_iter()
        .filter(|h| case.endpoints.contains(&h.id))
        .collect();
    let strategy = match case.routing {
        Routing::Spraypoint => core::Strategy::Spraypoint {
            params: case.params,
        },
        _ => core::Strategy::SpfEcmp,
    };
    let mut calculation =
        core::calculate_with_policy(&topology, &hosts, case.routing_seed, &strategy, case.policy)?;
    if case.routing == Routing::SpfSingle {
        for fib in calculation.forwarding.routers.values_mut() {
            for group in fib.groups.values_mut() {
                if let Some(first) = group.iter().min() {
                    *group = vec![first.clone()].into();
                }
            }
        }
        core::validate_forwarding(&topology, &hosts, &calculation.forwarding)
            .map_err(|detail| core::CalculationError::InvalidForwarding { detail })?;
    }
    Ok(calculation)
}
pub fn normalize_case(case: &mut Case) -> Result<(), String> {
    if case.version != 1 {
        return Err("unsupported experiment case version".into());
    }
    case.graph.normalize()?;
    case.endpoints.sort();
    case.failures.sort();
    case.flows.sort_by_key(|f| f.flow_id);
    if case.endpoints.windows(2).any(|p| p[0] == p[1])
        || case
            .endpoints
            .iter()
            .any(|id| !case.graph.nodes.iter().any(|n| n.id == *id))
    {
        return Err("invalid or duplicate endpoint".into());
    }
    if case.flows.windows(2).any(|p| p[0].flow_id == p[1].flow_id)
        || case
            .flows
            .iter()
            .any(|f| !case.endpoints.contains(&f.src) || !case.endpoints.contains(&f.dst))
    {
        return Err("duplicate flow ID or unknown endpoint".into());
    }
    if case.demand_scale.denominator == 0 || case.path_budget == 0 || case.packing_budget == 0 {
        return Err("zero denominator or budget".into());
    }
    case.demand_scale =
        graph::Rational::new(case.demand_scale.numerator, case.demand_scale.denominator);
    Ok(())
}
pub fn run(case: &Case) -> Result<ResultRow, String> {
    let mut case = case.clone();
    normalize_case(&mut case)?;
    let failed = case.graph.fail(&case.failures)?;
    let calculation = calculate(&case, &failed);
    let mut result = ResultRow {
        case_digest: graph::digest(&case)?,
        graph_digest: case.graph.digest()?,
        failed_graph_digest: failed.digest()?,
        calculation,
        measurement: None,
        reconcile_operations: 0,
        restoration_matches: None,
    };
    if let Err(core::CalculationError::InvalidForwarding { detail }) = &result.calculation {
        return Err(format!(
            "invalid forwarding: {detail}; complete case: {}",
            String::from_utf8(graph::json(&case)?).unwrap()
        ));
    }
    if let Ok(calc) = &result.calculation {
        let original = calculate(&case, &case.graph).ok();
        let mut installed = original
            .as_ref()
            .map(|c| c.forwarding.clone())
            .unwrap_or_default();
        let plan = core::ReconcilePlan::between(&installed, &calc.forwarding);
        result.reconcile_operations = plan.operations.len();
        plan.apply(&mut installed)?;
        if installed != calc.forwarding
            || !core::ReconcilePlan::between(&installed, &calc.forwarding)
                .operations
                .is_empty()
        {
            return Err("reconciliation mismatch or not idempotent".into());
        }
        result.measurement = Some(measure(&case, &failed, &installed)?);
        if let Some(original) = original {
            let restored = calculate(&case, &case.graph)
                .map_err(|e| format!("restoration calculation: {e:?}"))?;
            core::ReconcilePlan::between(&installed, &restored.forwarding).apply(&mut installed)?;
            if installed != original.forwarding {
                return Err("restoration mismatch".into());
            }
            result.restoration_matches = Some(true);
        }
    }
    Ok(result)
}
fn measure(
    case: &Case,
    network: &graph::Network,
    state: &core::ForwardingState,
) -> Result<Measurement, String> {
    measure_cached(case, network, state, &mut BTreeMap::new())
}

// Cache lifetime is one fixed forwarding state and fixed enumeration budgets.
// Only the allocation runner reuses it across traffic/hash seeds.
fn measure_cached(
    case: &Case,
    network: &graph::Network,
    state: &core::ForwardingState,
    permitted_cache: &mut BTreeMap<(u32, u32), PathMetrics>,
) -> Result<Measurement, String> {
    let (topology, hosts) = adapt(network)?;
    let g = topology.graph();
    let hosts: BTreeMap<_, _> = hosts.into_iter().map(|h| (h.id, h)).collect();
    let distances: BTreeMap<_, _> = g.adj.keys().map(|&s| (s, g.distances([s]))).collect();
    let mut tracer = FlowTracer::new(&g, &hosts, state);
    let mut results = vec![];
    let mut load: BTreeMap<(u32, u32, u32), u128> = BTreeMap::new();
    for link in network
        .edges
        .iter()
        .filter(|e| e.up && g.adj.contains_key(&e.a) && g.adj.contains_key(&e.b))
    {
        load.insert((link.id, link.a, link.b), 0);
        load.insert((link.id, link.b, link.a), 0);
    }
    type SampledPaths = BTreeMap<(u32, u32), BTreeSet<Vec<(u32, u32, u32)>>>;
    let mut sample_paths: SampledPaths = BTreeMap::new();
    let mut first: BTreeMap<(u32, u32), BTreeSet<u32>> = BTreeMap::new();
    let (mut offered, mut reachable, mut delivered) = (0u128, 0u128, 0u128);
    let mut hop_histogram = BTreeMap::new();
    for flow in &case.flows {
        offered = offered
            .checked_add(flow.demand as u128)
            .ok_or("demand overflow")?;
        let physical = g.host_up(&hosts[&flow.src])
            && g.host_up(&hosts[&flow.dst])
            && distances
                .get(&flow.src)
                .is_some_and(|d| d.contains_key(&flow.dst));
        if physical {
            reachable += flow.demand as u128;
        }
        let result = tracer.trace(case.flow_seed, flow, physical);
        if physical && result.outcome != Outcome::Delivered {
            return Err(format!(
                "routing failure: {result:?}; complete case: {}",
                String::from_utf8(graph::json(case)?).unwrap()
            ));
        }
        if result.outcome == Outcome::Delivered {
            delivered += flow.demand as u128;
            *hop_histogram.entry(result.hop_count).or_insert(0) += 1;
        }
        for hop in &result.path {
            *load
                .get_mut(&(hop.link, hop.router, hop.next))
                .ok_or("failed or unknown link used")? += flow.demand as u128;
        }
        if physical {
            sample_paths
                .entry((flow.src, flow.dst))
                .or_default()
                .insert(
                    result
                        .path
                        .iter()
                        .map(|h| (h.router, h.link, h.next))
                        .collect(),
                );
            if let Some(hop) = result.path.first() {
                first
                    .entry((flow.src, flow.dst))
                    .or_default()
                    .insert(hop.link);
            }
        }
        results.push(result);
    }
    let scale = |v: u128| -> Result<graph::Rational, String> {
        Ok(graph::Rational::new(
            v.checked_mul(case.demand_scale.numerator)
                .ok_or("scaled demand overflow")?,
            case.demand_scale.denominator,
        ))
    };
    let mut directional_load = vec![];
    let raw_load: u128 = load.values().sum();
    let mut max = graph::Rational::new(0, 1);
    for ((link, from, to), demand) in load {
        let capacity = g.links[&link].capacity;
        let demand = scale(demand)?;
        let utilization = graph::Rational::new(
            demand.numerator,
            demand
                .denominator
                .checked_mul(capacity as u128)
                .ok_or("utilization overflow")?,
        );
        if utilization.compare(&max) == std::cmp::Ordering::Greater {
            max = utilization;
        }
        directional_load.push(Load {
            link,
            from,
            to,
            demand,
            capacity,
            utilization,
        });
    }
    let traversals: u128 = results
        .iter()
        .zip(&case.flows)
        .map(|(r, f)| r.path.len() as u128 * f.demand as u128)
        .sum();
    if raw_load != traversals {
        return Err("load accounting mismatch".into());
    }
    let mut pairs = vec![];
    let requested: BTreeSet<_> = case.flows.iter().map(|f| (f.src, f.dst)).collect();
    for (src, dst) in requested {
        let shortest = distances.get(&src).and_then(|d| d.get(&dst)).copied();
        let permitted = if let Some(cached) = permitted_cache.get(&(src, dst)) {
            cached.clone()
        } else if let Some(distance) = shortest {
            allowed_paths(
                state,
                src,
                dst,
                distance,
                case.path_budget,
                case.packing_budget,
            )?
        } else {
            PathMetrics::unreachable()
        };
        permitted_cache.insert((src, dst), permitted.clone());
        pairs.push(PairObservation {
            src,
            dst,
            shortest_hops: shortest,
            permitted,
            sampled_paths: sample_paths.get(&(src, dst)).map_or(0, BTreeSet::len),
            sampled_first_hops: first.get(&(src, dst)).map_or(0, BTreeSet::len),
        });
    }
    Ok(Measurement {
        delivered_flows: results
            .iter()
            .filter(|r| r.outcome == Outcome::Delivered)
            .count(),
        physically_unreachable_flows: results
            .iter()
            .filter(|r| matches!(r.outcome, Outcome::PhysicalUnreachable { .. }))
            .count(),
        flow_results: results,
        pairs,
        directional_load,
        offered_demand: scale(offered)?,
        reachable_demand: scale(reachable)?,
        delivered_demand: scale(delivered)?,
        max_utilization: max,
        capacity_limited_scale: if max.numerator == 0 {
            None
        } else {
            Some(graph::Rational::new(max.denominator, max.numerator))
        },
        hop_histogram,
    })
}
