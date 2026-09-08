//! Repeated load realizations of a fixed, existing FIB; no path-set enumeration.
use crate::*;

#[derive(Clone, Copy, Debug, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
#[serde(rename_all = "snake_case")]
pub enum Mode {
    Hash,
    Independent,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Sampling {
    pub mode: Mode,
    /// Zero for Hash; independent sampler master seed otherwise.
    pub master_seed: u64,
    /// Flow-hash seeds or independent replicate indices, respectively.
    pub seeds: Vec<u64>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Request {
    pub version: u32,
    pub case: Case,
    pub sampling: Vec<Sampling>,
    /// Optional installed state replacing the calculated FIB. It must be a pure
    /// reweighting: identical routers, ingress contexts, actions and per-entry
    /// nexthop sets, differing only in group identities and positive weights.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub forwarding: Option<core::ForwardingState>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum Record {
    Header {
        version: u32,
        sampler: String,
        case_digest: String,
        graph_digest: String,
        forwarding_digest: Option<String>,
        /// Calculated FIB digest when `forwarding_digest` is a reweighted override.
        #[serde(default, skip_serializing_if = "Option::is_none")]
        reweighted_from: Option<String>,
        error: Option<core::CalculationError>,
        edges: Vec<ensemble::EdgeMoment>,
        demand_scale: graph::Rational,
        offered_raw: u128,
        flow_count: usize,
    },
    Sample {
        mode: Mode,
        seed: u64,
        loads: Vec<u128>,
        delivered_raw: u128,
        hop_work_raw: u128,
    },
}

/// Frozen BLAKE3 counter sampler v1. Flow demand and schedule iteration order
/// intentionally do not enter the draw. Rejection avoids modulo bias.
pub fn independent_ticket(
    master: u64,
    replicate: u64,
    flow: &Flow,
    router: core::Id,
    context: core::Context,
    total: u64,
) -> u64 {
    assert!(total > 0);
    if total == 1 {
        return 0;
    }
    let threshold = total.wrapping_neg() % total;
    for counter in 0u64.. {
        let mut h = blake3::Hasher::new();
        h.update(b"spraypoint-independent-choice-v1\0");
        for n in [
            master,
            replicate,
            flow.src as u64,
            flow.dst as u64,
            flow.flow_id,
            router as u64,
            context as u64,
            counter,
        ] {
            h.update(&n.to_le_bytes());
        }
        let word = u64::from_le_bytes(h.finalize().as_bytes()[..8].try_into().unwrap());
        if word >= threshold {
            return word % total;
        }
    }
    unreachable!("exhausted rejection counter")
}

/// Per-entry nexthop identities, independent of group numbering and weights.
fn entry_nexthops(
    state: &core::ForwardingState,
) -> Result<BTreeMap<(core::Id, core::Context, core::Id), Choice>, String> {
    let mut entries = BTreeMap::new();
    for (&router, fib) in &state.routers {
        let mut referenced = BTreeSet::new();
        for context in [core::Context::Spray, core::Context::Pointing] {
            for (&destination, entry) in fib.table(context) {
                let choice = match &entry.action {
                    core::Action::Group { id } => {
                        referenced.insert(*id);
                        let hops = fib
                            .groups
                            .get(id)
                            .ok_or_else(|| format!("router {router}: missing group {id}"))?;
                        Choice::Group(
                            hops.iter()
                                .map(|h| (h.neighbor, h.interface, h.link))
                                .collect(),
                        )
                    }
                    other => Choice::Fixed(other.clone()),
                };
                entries.insert((router, context, destination), choice);
            }
        }
        if referenced.len() != fib.groups.len() {
            return Err(format!("router {router}: unreferenced nexthop group"));
        }
    }
    Ok(entries)
}

#[derive(PartialEq, Eq)]
enum Choice {
    Fixed(core::Action),
    Group(BTreeSet<(core::Id, core::Id, core::Id)>),
}

/// Accept an override only as a reweighting of the calculated state.
pub fn check_reweighting(
    calculated: &core::ForwardingState,
    installed: &core::ForwardingState,
) -> Result<(), String> {
    if calculated.routers.keys().ne(installed.routers.keys()) {
        return Err("override router set differs from calculated state".into());
    }
    for (router, fib) in &calculated.routers {
        if fib.ingress != installed.routers[router].ingress {
            return Err(format!("router {router}: override ingress differs"));
        }
    }
    if entry_nexthops(calculated)? != entry_nexthops(installed)? {
        return Err("override changes actions or per-entry nexthop sets".into());
    }
    Ok(())
}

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

/// A batch shares one calculator result, topology, occupancy cache and tracer.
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
    let g = topology.graph();
    let hosts = hosts.into_iter().map(|h| (h.id, h)).collect();
    let mut tracer = forwarding.map(|fib| FlowTracer::new(&g, &hosts, fib));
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
        let Some(tracer) = &mut tracer else {
            continue;
        };
        let indices: BTreeMap<_, _> = edges
            .iter()
            .enumerate()
            .map(|(i, e)| ((e.link, e.from, e.to), i))
            .collect();
        for s in &r.sampling {
            for &seed in &s.seeds {
                let mut loads = vec![0u128; edges.len()];
                let (mut delivered, mut work) = (0u128, 0u128);
                for f in &c.flows {
                    let result = match s.mode {
                        Mode::Hash => tracer.trace(seed, f, true),
                        Mode::Independent => {
                            tracer.trace_with_selector(f, true, |router, context, total| {
                                independent_ticket(s.master_seed, seed, f, router, context, total)
                            })
                        }
                    };
                    if result.outcome != Outcome::Delivered {
                        return Err(format!("realization forwarding error: case {} mode {:?} seed {seed} flow {f:?}: {result:?}",graph::digest(c)?,s.mode));
                    }
                    delivered = delivered
                        .checked_add(f.demand as u128)
                        .ok_or("delivered overflow")?;
                    for hop in result.path {
                        let i = indices
                            .get(&(hop.link, hop.router, hop.next))
                            .ok_or("unknown load edge")?;
                        loads[*i] = loads[*i]
                            .checked_add(f.demand as u128)
                            .ok_or("edge load overflow")?;
                        work = work.checked_add(f.demand as u128).ok_or("work overflow")?;
                    }
                }
                if loads.iter().try_fold(0u128, |a, b| a.checked_add(*b)) != Some(work)
                    || delivered != offered_raw
                {
                    return Err("batch load/delivery conservation failed".into());
                }
                emit(
                    index,
                    Record::Sample {
                        mode: s.mode,
                        seed,
                        loads,
                        delivered_raw: delivered,
                        hop_work_raw: work,
                    },
                )?;
            }
        }
    }
    Ok(())
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BatchRequest {
    pub version: u32,
    pub requests: Vec<Request>,
    #[serde(default)]
    pub compact: bool,
}

/// Compact records preserve exact raw peak/capacity and a digest of the full
/// edge vector. They are an opt-in batch projection, never a scalar API change.
#[derive(Clone, Debug, Serialize)]
#[serde(untagged)]
pub enum Projection {
    Full(Record),
    Compact {
        kind: &'static str,
        mode: Mode,
        seed: u64,
        peak_raw_utilization: graph::Rational,
        loads_digest: String,
        delivered_raw: u128,
        hop_work_raw: u128,
    },
}

#[derive(Clone, Debug, Serialize)]
pub struct BatchObservation {
    pub request: usize,
    pub record: Projection,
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
