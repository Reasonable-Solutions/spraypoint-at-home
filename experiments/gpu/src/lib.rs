//! Experimental backend for existing declarative forwarding, not a route calculator.
pub mod flat_batch;
#[cfg(feature = "gpu")]
pub mod opencl;
use serde::Serialize;
use spraypoint_core as core;
use spraypoint_experiments::{
    self as exp,
    realization::{self, Mode, Record, Request},
};
use spraypoint_graph as graph;
use spraypoint_sim::{FlowTracer, Outcome};
use std::collections::BTreeMap;

#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Sample {
    pub mode: Mode,
    pub seed: u64,
    pub loads: Vec<u128>,
    pub delivered_raw: u128,
    pub hop_work_raw: u128,
}
impl Sample {
    pub fn record(&self) -> Record {
        Record::Sample {
            mode: self.mode,
            seed: self.seed,
            loads: self.loads.clone(),
            delivered_raw: self.delivered_raw,
            hop_work_raw: self.hop_work_raw,
        }
    }
}
pub struct Prepared {
    pub request: Request,
    pub reference: Vec<Sample>,
    pub meta: Vec<u64>,
    pub routers: Vec<u64>,
    pub entries: Vec<u64>,
    pub hops: Vec<u64>,
    pub flows: Vec<u64>,
    pub draws: Vec<u64>,
    topology: core::Topology,
    hosts: BTreeMap<core::Id, core::Host>,
    state: core::ForwardingState,
    edge_indices: BTreeMap<(core::Id, core::Id, core::Id), usize>,
}
impl Prepared {
    /// Uses the existing API for validation/normalization and an independent exact oracle.
    /// Explicitly limited to supported, intact realization-v1 requests (including
    /// already-materialized surviving graphs and legitimate weight overrides).
    pub fn new(mut request: Request) -> Result<Self, String> {
        let mut reference = vec![];
        let mut edges = vec![];
        realization::execute(&request, |record| {
            match record {
                Record::Header {
                    error, edges: e, ..
                } => {
                    if let Some(error) = error {
                        return Err(format!("unsupported construction: {error}"));
                    }
                    edges = e;
                }
                Record::Sample {
                    mode,
                    seed,
                    loads,
                    delivered_raw,
                    hop_work_raw,
                } => reference.push(Sample {
                    mode,
                    seed,
                    loads,
                    delivered_raw,
                    hop_work_raw,
                }),
            }
            Ok(())
        })?;
        exp::normalize_case(&mut request.case)?;
        request.sampling.sort_by_key(|s| s.mode);
        for s in &mut request.sampling {
            s.seeds.sort();
        }
        let (topology, hosts) = exp::adapt(&request.case.graph)?;
        let calculated =
            exp::calculate(&request.case, &request.case.graph).map_err(|e| e.to_string())?;
        let state = request.forwarding.clone().unwrap_or(calculated.forwarding);
        let mut prepared = Self::from_validated(request, topology, hosts, state, &edges)?;
        prepared.reference = reference;
        Ok(prepared)
    }

    /// Internal compiler entry: caller has normalized and validated the request/FIB.
    /// Unlike `new`, this does not execute an independent reference realization.
    pub(crate) fn from_validated(
        request: Request,
        topology: core::Topology,
        hosts: Vec<core::Host>,
        state: core::ForwardingState,
        edges: &[exp::ensemble::EdgeMoment],
    ) -> Result<Self, String> {
        let hosts: BTreeMap<_, _> = hosts.into_iter().map(|h| (h.id, h)).collect();
        let routers: Vec<_> = topology.routers.iter().map(|r| r.id as u64).collect();
        let slots: BTreeMap<_, _> = routers
            .iter()
            .enumerate()
            .map(|(i, &r)| (r as u32, i as u64))
            .collect();
        let destinations = &request.case.endpoints;
        let edge_indices: BTreeMap<_, _> = edges
            .iter()
            .enumerate()
            .map(|(i, e)| ((e.link, e.from, e.to), i))
            .collect();
        let physical = topology.graph();
        let mut entries = vec![];
        let mut hops = vec![];
        for destination in destinations {
            let dst = &hosts[destination];
            for &router in &routers {
                let router = router as u32;
                let fib = &state.routers[&router];
                for context in [core::Context::Spray, core::Context::Pointing] {
                    let offset = hops.len() as u64 / 4;
                    let mut count = 0;
                    let mut action = 0;
                    let mut total = 0u64;
                    if let Some(entry) = fib.lookup(context, dst.address) {
                        match entry.action {
                            core::Action::Deliver { host, interface } => {
                                if host == dst.id
                                    && router == dst.router
                                    && interface == dst.interface
                                    && physical.host_up(dst)
                                {
                                    action = 1;
                                }
                            }
                            core::Action::Unreachable => (),
                            core::Action::Group { id } => {
                                action = 2;
                                for h in fib.groups.get(&id).ok_or("missing group")?.iter() {
                                    if !physical.adj.get(&router).is_some_and(|adj| {
                                        adj.iter().any(|e| {
                                            e.link == h.link
                                                && e.interface == h.interface
                                                && e.neighbor == h.neighbor
                                        })
                                    }) {
                                        return Err("failed or invalid nexthop".into());
                                    }
                                    let link = &physical.links[&h.link];
                                    let ingress = if link.a == h.interface {
                                        link.b
                                    } else {
                                        link.a
                                    };
                                    let next_context = *state.routers[&h.neighbor]
                                        .ingress
                                        .get(&ingress)
                                        .ok_or("missing fabric ingress")?;
                                    let edge = *edge_indices
                                        .get(&(h.link, router, h.neighbor))
                                        .ok_or("missing edge index")?;
                                    total = total
                                        .checked_add(h.weight as u64)
                                        .ok_or("weight overflow")?;
                                    hops.extend([
                                        slots[&h.neighbor],
                                        edge as u64,
                                        h.weight as u64,
                                        next_context as u64,
                                    ]);
                                    count += 1;
                                }
                                if total == 0 {
                                    return Err("zero group total".into());
                                }
                            }
                        }
                    }
                    entries.extend([offset, count, action, total]);
                }
            }
        }
        let mut flows = vec![];
        for f in &request.case.flows {
            let src = &hosts[&f.src];
            if !physical.host_up(src) {
                return Err("source attachment down".into());
            }
            let context = *state.routers[&src.router]
                .ingress
                .get(&src.interface)
                .ok_or("missing host ingress")?;
            let dst = destinations
                .binary_search(&f.dst)
                .map_err(|_| "destination not in endpoint set")?;
            flows.extend([
                f.src as u64,
                f.dst as u64,
                f.flow_id,
                f.demand,
                slots[&src.router],
                context as u64,
                dst as u64,
            ]);
        }
        let mut draws = vec![];
        for s in &request.sampling {
            for &seed in &s.seeds {
                draws.extend([s.mode as u64, s.master_seed, seed]);
            }
        }
        let bound = path_bound(&entries, &hops, routers.len())?;
        let meta = vec![
            routers.len() as u64,
            edges.len() as u64,
            request.case.flows.len() as u64,
            bound as u64,
        ];
        Ok(Self {
            request,
            reference: vec![],
            meta,
            routers,
            entries,
            hops,
            flows,
            draws,
            topology,
            hosts,
            state,
            edge_indices,
        })
    }
    pub fn tracer(&self) -> Result<Vec<Sample>, String> {
        let g = self.topology.graph();
        let mut tracer = FlowTracer::new(&g, &self.hosts, &self.state);
        let mut samples = vec![];
        for d in self.draws.chunks_exact(3) {
            let mut sample = self.sample(d);
            for f in &self.request.case.flows {
                let result = if d[0] == 0 {
                    tracer.trace(d[2], f, true)
                } else {
                    tracer.trace_with_selector(f, true, |router, context, total| {
                        realization::independent_ticket(d[1], d[2], f, router, context, total)
                    })
                };
                if result.outcome != Outcome::Delivered {
                    return Err(format!("reference trace: {:?}", result.outcome));
                }
                add(&mut sample.delivered_raw, f.demand)?;
                for h in result.path {
                    add(
                        &mut sample.loads[self.edge_indices[&(h.link, h.router, h.next)]],
                        f.demand,
                    )?;
                    add(&mut sample.hop_work_raw, f.demand)?;
                }
            }
            samples.push(sample);
        }
        Ok(samples)
    }
    fn sample(&self, d: &[u64]) -> Sample {
        Sample {
            mode: if d[0] == 0 {
                Mode::Hash
            } else {
                Mode::Independent
            },
            seed: d[2],
            loads: vec![0; self.meta[1] as usize],
            delivered_raw: 0,
            hop_work_raw: 0,
        }
    }
    pub fn cpu(&self) -> Result<Vec<Sample>, String> {
        let n = self.routers.len();
        let mut samples = vec![];
        for d in self.draws.chunks_exact(3) {
            let mut sample = self.sample(d);
            for (fi, f) in self.flows.chunks_exact(7).enumerate() {
                let (mut router, mut context) = (f[4] as usize, f[5] as usize);
                let mut delivered = false;
                for _ in 0..2 * n {
                    let start = 4 * ((f[6] as usize * n + router) * 2 + context);
                    let e = &self.entries[start..start + 4];
                    if e[2] == 1 {
                        add(&mut sample.delivered_raw, f[3])?;
                        delivered = true;
                        break;
                    }
                    if e[2] != 2 {
                        return Err("flat CPU: unreachable or wrong delivery".into());
                    }
                    let mut pick = if d[0] == 0 {
                        core::hash(
                            d[2],
                            &[
                                0x464c4f57,
                                f[0],
                                f[1],
                                f[2],
                                self.routers[router],
                                context as u64,
                            ],
                        ) % e[3]
                    } else {
                        realization::independent_ticket(
                            d[1],
                            d[2],
                            &self.request.case.flows[fi],
                            self.routers[router] as u32,
                            if context == 0 {
                                core::Context::Spray
                            } else {
                                core::Context::Pointing
                            },
                            e[3],
                        )
                    };
                    let mut selected = false;
                    for h in
                        self.hops[4 * e[0] as usize..4 * (e[0] + e[1]) as usize].chunks_exact(4)
                    {
                        if pick < h[2] {
                            add(&mut sample.loads[h[1] as usize], f[3])?;
                            add(&mut sample.hop_work_raw, f[3])?;
                            router = h[0] as usize;
                            context = h[3] as usize;
                            selected = true;
                            break;
                        }
                        pick -= h[2];
                    }
                    if !selected {
                        return Err("flat CPU: invalid ticket".into());
                    }
                }
                if !delivered {
                    return Err("flat CPU: forwarding loop".into());
                }
            }
            samples.push(sample);
        }
        Ok(samples)
    }
    #[cfg(feature = "gpu")]
    pub fn gpu_sequential(&self, gpu: &opencl::Gpu) -> Result<Vec<Sample>, String> {
        let count = self.draws.len() / 3;
        let stride = 2 * self.meta[1] as usize + 5;
        let words = count.checked_mul(stride).ok_or("sample buffer overflow")?;
        let data = gpu.run(
            "realize",
            &[
                &self.meta,
                &self.routers,
                &self.entries,
                &self.hops,
                &self.flows,
                &self.draws,
            ],
            count,
            words,
        )?;
        let mut samples = vec![];
        for (d, row) in self.draws.chunks_exact(3).zip(data.chunks_exact(stride)) {
            if row[stride - 1] != 0 {
                return Err(format!(
                    "GPU status {}: 1=drop, 2=loop, 3=overflow, 4=invalid selection",
                    row[stride - 1]
                ));
            }
            let wide = |i| row[i] as u128 | ((row[i + 1] as u128) << 64);
            let mut sample = self.sample(d);
            for (i, load) in sample.loads.iter_mut().enumerate() {
                *load = wide(2 * i);
            }
            sample.delivered_raw = wide(stride - 5);
            sample.hop_work_raw = wide(stride - 3);
            let sum = sample
                .loads
                .iter()
                .try_fold(0u128, |a, &b| a.checked_add(b))
                .ok_or("load sum overflow")?;
            let offered: u128 = self
                .request
                .case
                .flows
                .iter()
                .map(|f| f.demand as u128)
                .sum();
            if sum != sample.hop_work_raw || offered != sample.delivered_raw {
                return Err("GPU conservation failure".into());
            }
            samples.push(sample);
        }
        Ok(samples)
    }
    /// Parallel flow traversal plus host reduction. Timing includes all readback
    /// and the CPU reduction; no reduction work is excluded from the GPU result.
    #[cfg(feature = "gpu")]
    pub fn gpu(&self, gpu: &opencl::Gpu) -> Result<Vec<Sample>, String> {
        let flows = self.meta[2] as usize;
        let draws = &self.draws;
        let count = (draws.len() / 3)
            .checked_mul(flows)
            .ok_or("GPU item overflow")?;
        let bound = self.meta[3] as usize;
        let words = count.checked_mul(bound + 2).ok_or("path buffer overflow")?;
        if words > 128 * 1024 * 1024 {
            return Err("prototype path buffer exceeds 1 GiB budget; split the draw batch".into());
        }
        let mut meta = self.meta.clone();
        meta.push(count as u64);
        let data = gpu.run_bounded(
            "trace_flows",
            &[
                &meta,
                &self.routers,
                &self.entries,
                &self.hops,
                &self.flows,
                draws,
            ],
            count,
            words,
            8192,
        )?;
        let mut samples = vec![];
        for (si, draw) in draws.chunks_exact(3).enumerate() {
            let mut sample = self.sample(draw);
            for fi in 0..flows {
                let i = si * flows + fi;
                if data[i] != 0 {
                    return Err(format!(
                        "GPU status {}: 1=drop, 2=loop/path-bound exceeded, 4=invalid selection",
                        data[i]
                    ));
                }
                if data[count + i] > bound as u64 {
                    return Err("GPU returned invalid path length".into());
                }
                add(
                    &mut sample.delivered_raw,
                    self.request.case.flows[fi].demand,
                )?;
            }
            for step in 0..bound {
                for fi in 0..flows {
                    let i = si * flows + fi;
                    if step < data[count + i] as usize {
                        let edge = usize::try_from(data[(step + 2) * count + i])
                            .map_err(|_| "GPU edge overflow")?;
                        let load = sample.loads.get_mut(edge).ok_or("GPU invalid edge slot")?;
                        add(load, self.request.case.flows[fi].demand)?;
                        add(&mut sample.hop_work_raw, self.request.case.flows[fi].demand)?;
                    }
                }
            }
            let sum = sample
                .loads
                .iter()
                .try_fold(0u128, |a, &b| a.checked_add(b))
                .ok_or("GPU load sum overflow")?;
            if sum != sample.hop_work_raw {
                return Err("GPU load conservation failure".into());
            }
            samples.push(sample);
        }
        Ok(samples)
    }
    pub fn verify(&self, samples: &[Sample]) -> Result<(), String> {
        if samples != self.reference {
            return Err("samples differ from existing realization oracle".into());
        }
        // Also compare the actual Record wire format, including full exact load vectors.
        for (a, b) in samples.iter().zip(&self.reference) {
            if graph::json(&a.record())? != graph::json(&b.record())? {
                return Err("sample serialization mismatch".into());
            }
        }
        Ok(())
    }
}
fn add(value: &mut u128, demand: u64) -> Result<(), String> {
    *value = value
        .checked_add(demand as u128)
        .ok_or("u128 demand overflow")?;
    Ok(())
}

/// Longest path in the declarative FIB, not a shortest-path/routing decision.
/// A cycle is rejected, so the derived allocation bound cannot truncate a valid path.
fn path_bound(entries: &[u64], hops: &[u64], n: usize) -> Result<usize, String> {
    fn visit(
        i: usize,
        entries: &[u64],
        hops: &[u64],
        n: usize,
        mark: &mut [u8],
        depth: &mut [usize],
    ) -> Result<usize, String> {
        if mark[i] == 2 {
            return Ok(depth[i]);
        }
        if mark[i] == 1 {
            return Err("forwarding cycle in flat compilation".into());
        }
        mark[i] = 1;
        let e = &entries[4 * i..4 * i + 4];
        let mut longest = 0;
        if e[2] == 2 {
            for h in hops[4 * e[0] as usize..4 * (e[0] + e[1]) as usize].chunks_exact(4) {
                let next = (i / (2 * n)) * (2 * n) + 2 * h[0] as usize + h[3] as usize;
                longest = longest.max(1 + visit(next, entries, hops, n, mark, depth)?);
            }
        }
        mark[i] = 2;
        depth[i] = longest;
        Ok(longest)
    }
    let mut mark = vec![0; entries.len() / 4];
    let mut depth = vec![0; mark.len()];
    let mut longest = 0;
    for i in 0..mark.len() {
        longest = longest.max(visit(i, entries, hops, n, &mut mark, &mut depth)?);
    }
    Ok(longest)
}

/// Frozen deterministic workload generator, independent from the live campaign.
pub fn fixture(
    n: usize,
    degree: usize,
    routing: exp::Routing,
    seed: u64,
    draws: usize,
) -> Result<Request, String> {
    let graph = graph::regular(
        u32::try_from(n).map_err(|_| "n overflow")?,
        u32::try_from(degree).map_err(|_| "degree overflow")?,
        seed,
    )?;
    let a = exp::allocation::Request {
        version: 1,
        graph,
        routing_seeds: vec![seed],
        traffic_seeds: vec![19],
        flow_seeds: vec![23],
        flow_counts: vec![4],
        include_construction: false,
    };
    let t = exp::allocation::schedule(&a)?
        .into_iter()
        .find(|t| t.routing == exp::Routing::SpfEcmp && t.traffic == "permutation")
        .ok_or("fixture schedule")?;
    let mut case = exp::allocation::case(&a, &t)?;
    case.routing = routing;
    case.policy = core::ConstructionPolicy::BoundedSmallV1;
    case.params = core::Params {
        p: 2,
        h: 2,
        levels: Some(1),
        design_degree: degree,
    };
    Ok(Request {
        version: 1,
        case,
        sampling: vec![
            realization::Sampling {
                mode: Mode::Hash,
                master_seed: 0,
                seeds: (0..draws as u64).collect(),
            },
            realization::Sampling {
                mode: Mode::Independent,
                master_seed: 71,
                seeds: (0..draws as u64).collect(),
            },
        ],
        forwarding: None,
    })
}
