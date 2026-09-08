//! Versioned flat CPU batch adapter. Validation, headers and projection mirror
//! the frozen realization API; routing and ensemble moments use that API's library.
//! Only hop-by-hop realization is replaced. Differential tests guard this boundary.
use spraypoint_core as core;
use spraypoint_experiments::realization::{
    check_reweighting, BatchObservation, BatchRequest, Mode, Projection, Record, Request,
};
use spraypoint_experiments::{adapt, calculate, ensemble, normalize_case, Routing};
use spraypoint_graph as graph;
use std::collections::BTreeSet;

fn normalized(request: &Request) -> Result<Request, String> {
    let mut r = request.clone();
    normalize_case(&mut r.case)?;
    if r.version != 1
        || r.sampling.is_empty()
        || r.case.flows.is_empty()
        || !r.case.failures.is_empty()
        || r.case.graph.nodes.iter().any(|n| !n.up)
        || r.case.graph.edges.iter().any(|e| !e.up)
    {
        return Err("realization v1 requires an intact nonempty case and sampling schedule".into());
    }
    r.sampling.sort_by_key(|s| s.mode);
    let mut modes = BTreeSet::new();
    for s in &mut r.sampling {
        if !modes.insert(s.mode)
            || s.seeds.is_empty()
            || s.seeds.iter().collect::<BTreeSet<_>>().len() != s.seeds.len()
            || (s.mode == Mode::Hash && s.master_seed != 0)
        {
            return Err("invalid realization sampling schedule".into());
        }
        s.seeds.sort();
    }
    Ok(r)
}

/// Same normalized calculation inputs; traffic and measurement budgets do not
/// participate in routing. Overrides must also agree before sharing a tracer.
fn calculation_key(r: &Request) -> Result<Vec<u8>, String> {
    let c = &r.case;
    graph::json(&(
        &c.graph,
        &c.routing,
        c.policy,
        c.params,
        c.routing_seed,
        &c.endpoints,
        &c.failures,
        &r.forwarding,
    ))
}

pub fn execute(
    request: &Request,
    mut emit: impl FnMut(Record) -> Result<(), String>,
) -> Result<(), String> {
    execute_many(std::slice::from_ref(request), |_, row| emit(row))
}

/// A batch shares one calculator result, topology and occupancy cache.
/// Flat tables are compiled per workload; no reference tracer is executed.
/// It accepts arbitrary traffic matrices, but never arbitrary forwarding state.
pub fn execute_many(
    requests: &[Request],
    mut emit: impl FnMut(usize, Record) -> Result<(), String>,
) -> Result<(), String> {
    let requests: Vec<_> = requests.iter().map(normalized).collect::<Result<_, _>>()?;
    let first = requests.first().ok_or("empty realization batch")?;
    let key = calculation_key(first)?;
    for r in &requests {
        if calculation_key(r)? != key {
            return Err("batch calculation inputs differ".into());
        }
    }
    let r = first;
    let c = &first.case;
    let calc = calculate(c, &c.graph);
    let (topology, hosts) = adapt(&c.graph)?;
    let digest = |state: &core::ForwardingState| {
        core::digest("experiment-fib-v1", state).map_err(|e| e.to_string())
    };
    let (forwarding, reweighted_from) = match (&calc, &r.forwarding) {
        (Ok(calc), Some(installed)) => {
            let endpoints: Vec<_> = hosts
                .iter()
                .filter(|h| c.endpoints.contains(&h.id))
                .cloned()
                .collect();
            core::validate_forwarding(&topology, &endpoints, installed)
                .map_err(|e| format!("invalid forwarding override: {e}"))?;
            check_reweighting(&calc.forwarding, installed)?;
            (Some(installed), Some(digest(&calc.forwarding)?))
        }
        (Ok(calc), None) => (Some(&calc.forwarding), None),
        (Err(_), Some(_)) => {
            return Err("forwarding override requires a supported calculation".into())
        }
        (Err(_), None) => (None, None),
    };
    let (forwarding_digest, error) = match (&calc, forwarding) {
        (Ok(_), Some(state)) => (Some(digest(state)?), None),
        (Err(e @ core::CalculationError::Unsupported { .. }), _)
            if c.routing == Routing::Spraypoint =>
        {
            (None, Some(e.clone()))
        }
        (Err(e), _) => {
            return Err(format!(
                "unexpected realization calculation: {e:?}; case {}",
                graph::digest(c)?
            ))
        }
        (Ok(_), None) => unreachable!("supported calculation always has forwarding state"),
    };
    let mut ensemble = forwarding
        .map(|fib| ensemble::Ensemble::new(c, fib))
        .transpose()?;
    for (index, r) in requests.iter().enumerate() {
        let c = &r.case;
        let offered_raw = c
            .flows
            .iter()
            .try_fold(0u128, |s, f| s.checked_add(f.demand as u128))
            .ok_or("demand overflow")?;
        let edges = match &mut ensemble {
            Some(e) => e.edge_moments(c)?,
            None => vec![],
        };
        emit(
            index,
            Record::Header {
                version: 1,
                sampler: "blake3-counter-rejection-v1".into(),
                case_digest: graph::digest(c)?,
                graph_digest: c.graph.digest()?,
                forwarding_digest: forwarding_digest.clone(),
                reweighted_from: reweighted_from.clone(),
                error: error.clone(),
                edges: edges.clone(),
                demand_scale: c.demand_scale,
                offered_raw,
                flow_count: c.flows.len(),
            },
        )?;
        let Some(state) = forwarding else {
            continue;
        };
        let prepared = crate::Prepared::from_validated(
            r.clone(),
            topology.clone(),
            hosts.clone(),
            state.clone(),
            &edges,
        )?;
        for sample in prepared.cpu()? {
            if sample
                .loads
                .iter()
                .try_fold(0u128, |a, b| a.checked_add(*b))
                != Some(sample.hop_work_raw)
                || sample.delivered_raw != offered_raw
            {
                return Err("batch load/delivery conservation failed".into());
            }
            emit(index, sample.record())?;
        }
    }
    Ok(())
}

pub fn execute_batch(
    batch: &BatchRequest,
    mut emit: impl FnMut(BatchObservation) -> Result<(), String>,
) -> Result<(), String> {
    if batch.version != 1 {
        return Err("unsupported realization batch version".into());
    }
    let mut capacities = Vec::new();
    execute_many(&batch.requests, |index, row| {
        let record = match &row {
            Record::Header { edges, .. } => {
                capacities = edges.iter().map(|e| e.capacity).collect();
                Projection::Full(row)
            }
            Record::Sample {
                mode,
                seed,
                loads,
                delivered_raw,
                hop_work_raw,
            } if batch.compact => {
                let peak = loads
                    .iter()
                    .zip(&capacities)
                    .map(|(&n, &d)| graph::Rational::new(n, d as u128))
                    .max_by(|a, b| a.compare(b))
                    .ok_or("empty load vector")?;
                Projection::Compact {
                    kind: "compact_sample",
                    mode: *mode,
                    seed: *seed,
                    peak_raw_utilization: peak,
                    loads_digest: graph::digest(loads)?,
                    delivered_raw: *delivered_raw,
                    hop_work_raw: *hop_work_raw,
                }
            }
            _ => Projection::Full(row),
        };
        emit(BatchObservation {
            request: index,
            record,
        })
    })
}
