use serde::{Deserialize, Serialize};
use spraypoint_core::*;
use std::collections::{BTreeMap, BTreeSet};

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Flow {
    pub src: Id,
    pub dst: Id,
    pub demand: u64,
    pub flow_id: u64,
}
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Scenario {
    pub version: u32,
    pub seed: u64,
    pub topology: Topology,
    pub hosts: Vec<Host>,
    pub flows: Vec<Flow>,
    pub events: Vec<Event>,
    pub strategy: Strategy,
}
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Event {
    pub time: u64,
    pub sequence: u64,
    pub action: EventAction,
}
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(tag = "kind", rename_all = "snake_case", deny_unknown_fields)]
pub enum EventAction {
    LinkState {
        link: Id,
        up: bool,
    },
    RouterState {
        router: Id,
        up: bool,
    },
    InterfaceState {
        interface: Id,
        up: bool,
    },
    /// Supplies a complete control-plane view; does not change physical links.
    TopologyUpdate {
        topology: Topology,
    },
    /// Test-harness shorthand for supplying the current physical view.
    ObserveTopology,
    Reconcile {
        router: Option<Id>,
    },
    TrafficStart {
        flow_ids: Option<Vec<u64>>,
    },
    TrafficStop {
        flow_ids: Option<Vec<u64>>,
    },
}
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct Hop {
    pub router: Id,
    pub context: Context,
    pub link: Id,
    pub next: Id,
}
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum Outcome {
    Delivered,
    PhysicalUnreachable { reason: String },
    Dropped { reason: String },
    Looped { cycle_start: usize },
}
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct FlowResult {
    pub flow_id: u64,
    pub physically_reachable: bool,
    pub path: Vec<Hop>,
    pub hop_count: usize,
    pub latency: u64,
    pub outcome: Outcome,
}
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct LinkLoad {
    pub link: Id,
    pub from: Id,
    pub to: Id,
    pub demand: u64,
    pub capacity: u64,
}
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct Ratio {
    pub numerator: u64,
    pub denominator: u64,
}
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct Diversity {
    pub src: Id,
    pub dst: Id,
    pub sampled_paths: usize,
    pub sampled_first_hops: usize,
    pub exposed_first_hops: usize,
}
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct Metrics {
    pub offered_demand: u64,
    pub delivered_demand: u64,
    pub dropped_demand: u64,
    pub looped_demand: u64,
    pub delivered_hops: Vec<usize>,
    pub max_link_utilization: Ratio,
    pub diversity: Vec<Diversity>,
}
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct Snapshot {
    pub time: u64,
    pub sequence: u64,
    pub forwarding_digest: String,
    pub topology_synchronized: bool,
    pub reconciled: bool,
    pub operations: Vec<ForwardingOperation>,
    pub flow_results: Vec<FlowResult>,
    pub link_utilization: Vec<LinkLoad>,
    pub metrics: Metrics,
}
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct Failure {
    pub time: u64,
    pub sequence: u64,
    pub error: CalculationError,
}
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct SimulationResult {
    pub version: u32,
    pub scenario_digest: String,
    pub final_topology: Topology,
    pub final_known_topology: Topology,
    pub final_forwarding_state: ForwardingState,
    pub final_desired_state: ForwardingState,
    pub flow_results: Vec<FlowResult>,
    pub link_utilization: Vec<LinkLoad>,
    pub failures: Vec<Failure>,
    pub metrics: Metrics,
    pub warnings: Vec<String>,
    pub timeline: Vec<Snapshot>,
}
impl SimulationResult {
    pub fn digest(&self) -> Result<String, String> {
        digest("spraypoint-result-v1", self).map_err(|e| e.to_string())
    }
}
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct FailureArtifact {
    pub scenario: Scenario,
    pub invariant: String,
    pub expected_result_digest: String,
}

impl Scenario {
    pub fn normalized(&self) -> Result<Self, String> {
        let mut s = self.clone();
        if s.version != 1 {
            return Err("unsupported scenario version".into());
        }
        s.topology.normalize();
        s.hosts.sort_by_key(|h| h.id);
        s.flows.sort_by_key(|f| f.flow_id);
        s.events.sort_by_key(|e| (e.time, e.sequence));
        s.topology.validate(&s.hosts).map_err(|e| e.to_string())?;
        let hosts: BTreeSet<_> = s.hosts.iter().map(|h| h.id).collect();
        let mut flows = BTreeSet::new();
        for f in &s.flows {
            if !hosts.contains(&f.src)
                || !hosts.contains(&f.dst)
                || !flows.insert(f.flow_id)
                || f.demand == 0
            {
                return Err("invalid or duplicate flow".into());
            }
        }
        for pair in s.events.windows(2) {
            if (pair[0].time, pair[0].sequence) == (pair[1].time, pair[1].sequence) {
                return Err("duplicate virtual-time event key".into());
            }
        }
        for e in &mut s.events {
            match &mut e.action {
                EventAction::TopologyUpdate { topology } => {
                    topology.normalize();
                    topology.validate(&s.hosts).map_err(|e| e.to_string())?;
                    // v1 replacements update operational flags only; stable wiring is essential for failure replay.
                    let mut base = s.topology.clone();
                    let mut update = topology.clone();
                    for t in [&mut base, &mut update] {
                        for r in &mut t.routers {
                            r.up = true;
                        }
                        for i in &mut t.interfaces {
                            i.up = true;
                        }
                        for l in &mut t.links {
                            l.up = true;
                        }
                    }
                    if base != update {
                        return Err(
                            "v1 topology updates must preserve declared wiring/capacities/IDs"
                                .into(),
                        );
                    }
                }
                EventAction::TrafficStart {
                    flow_ids: Some(ids),
                }
                | EventAction::TrafficStop {
                    flow_ids: Some(ids),
                } => {
                    ids.sort();
                    if ids.windows(2).any(|p| p[0] == p[1])
                        || ids.iter().any(|id| !flows.contains(id))
                    {
                        return Err("unknown or duplicate event flow ID".into());
                    }
                }
                EventAction::LinkState { link, .. }
                    if !s.topology.links.iter().any(|l| l.id == *link) =>
                {
                    return Err("unknown link".into())
                }
                EventAction::RouterState { router, .. }
                | EventAction::Reconcile {
                    router: Some(router),
                } if !s.topology.routers.iter().any(|r| r.id == *router) => {
                    return Err("unknown router".into())
                }
                EventAction::InterfaceState { interface, .. }
                    if !s.topology.interfaces.iter().any(|i| i.id == *interface) =>
                {
                    return Err("unknown interface".into())
                }
                _ => {}
            }
        }
        if let Strategy::Spraypoint { params } = s.strategy {
            params
                .level_count(s.topology.routers.len())
                .map_err(|e| e.to_string())?;
        }
        Ok(s)
    }
}

/// Reuses prefix indices across flows borrowing the same installed state.
/// Dropping the tracer before mutation prevents stale lookup indices.
pub struct FlowTracer<'a> {
    graph: &'a Graph,
    hosts: &'a BTreeMap<Id, Host>,
    state: &'a ForwardingState,
    prefixes: BTreeMap<(Id, Context), PrefixIndex<'a>>,
}

impl<'a> FlowTracer<'a> {
    pub fn new(
        graph: &'a Graph,
        hosts: &'a BTreeMap<Id, Host>,
        state: &'a ForwardingState,
    ) -> Self {
        Self {
            graph,
            hosts,
            state,
            prefixes: BTreeMap::new(),
        }
    }

    fn lookup(&mut self, router: Id, context: Context, address: u32) -> Option<&'a Entry> {
        let fib = self.state.routers.get(&router)?;
        self.prefixes
            .entry((router, context))
            .or_insert_with(|| PrefixIndex::new(fib.table(context)))
            .lookup(address)
    }

    pub fn trace(&mut self, seed: u64, flow: &Flow, physically_reachable: bool) -> FlowResult {
        trace_flow_using(
            self.graph,
            self.hosts,
            self.state,
            seed,
            flow,
            physically_reachable,
            |router, context, address| self.lookup(router, context, address),
        )
    }
}

/// One-off interpretation; use FlowTracer to amortize prefix indexing across a batch.
/// No routing strategy, waypoint, or shortest-path decisions are made here.
pub fn trace_flow(
    g: &Graph,
    hosts: &BTreeMap<Id, Host>,
    state: &ForwardingState,
    seed: u64,
    flow: &Flow,
    physically_reachable: bool,
) -> FlowResult {
    trace_flow_using(
        g,
        hosts,
        state,
        seed,
        flow,
        physically_reachable,
        |router, context, address| state.routers[&router].lookup(context, address),
    )
}

fn trace_flow_using<'a>(
    g: &Graph,
    hosts: &BTreeMap<Id, Host>,
    state: &'a ForwardingState,
    seed: u64,
    flow: &Flow,
    physically_reachable: bool,
    mut lookup: impl FnMut(Id, Context, u32) -> Option<&'a Entry>,
) -> FlowResult {
    let src = &hosts[&flow.src];
    let dst = &hosts[&flow.dst];
    let mut path = vec![];
    let mut visited = BTreeMap::new();
    let mut latency = 0u64;
    let mut router = src.router;
    let mut ingress = src.interface;
    let fail = |reason: &str| {
        if physically_reachable {
            Outcome::Dropped {
                reason: reason.into(),
            }
        } else {
            Outcome::PhysicalUnreachable {
                reason: reason.into(),
            }
        }
    };
    let outcome = loop {
        if !g.host_up(src) {
            break fail("source_down");
        }
        let Some(fib) = state.routers.get(&router) else {
            break fail("missing_router_fib");
        };
        let Some(&context) = fib.ingress.get(&ingress) else {
            break fail("missing_ingress_context");
        };
        if let Some(start) = visited.insert((router, context), path.len()) {
            break Outcome::Looped { cycle_start: start };
        }
        let Some(entry) = lookup(router, context, dst.address) else {
            break fail("no_route");
        };
        match entry.action {
            Action::Unreachable => break fail("unreachable_route"),
            Action::Deliver { host, interface } => {
                if !g.host_up(dst) {
                    break fail("destination_attachment_down");
                }
                if host == dst.id && router == dst.router && interface == dst.interface {
                    break Outcome::Delivered;
                } else {
                    break fail("wrong_delivery");
                }
            }
            Action::Group { id } => {
                let Some(hops) = fib.groups.get(&id) else {
                    break fail("missing_group");
                };
                let total = hops
                    .iter()
                    .try_fold(0u64, |acc, h| acc.checked_add(h.weight as u64));
                let Some(total) = total.filter(|t| *t > 0) else {
                    break fail("invalid_group_weights");
                };
                let mut pick = hash(
                    seed,
                    &[
                        0x464c4f57,
                        flow.src as u64,
                        flow.dst as u64,
                        flow.flow_id,
                        router as u64,
                        context as u64,
                    ],
                ) % total;
                let Some(hop) = hops.iter().find(|h| {
                    if pick < h.weight as u64 {
                        true
                    } else {
                        pick -= h.weight as u64;
                        false
                    }
                }) else {
                    break fail("invalid_group");
                };
                // Do not skip failed nexthops or choose an alternative behind the calculator's back.
                if !g.adj.get(&router).is_some_and(|hs| {
                    hs.iter().any(|h| {
                        h.link == hop.link
                            && h.interface == hop.interface
                            && h.neighbor == hop.neighbor
                    })
                }) {
                    break fail("failed_or_invalid_nexthop");
                }
                let link = &g.links[&hop.link];
                let Some(next_latency) = latency.checked_add(link.latency) else {
                    break fail("latency_overflow");
                };
                latency = next_latency;
                ingress = if link.a == hop.interface {
                    link.b
                } else {
                    link.a
                };
                path.push(Hop {
                    router,
                    context,
                    link: hop.link,
                    next: hop.neighbor,
                });
                router = hop.neighbor;
            }
        }
    };
    FlowResult {
        flow_id: flow.flow_id,
        physically_reachable,
        hop_count: path.len(),
        path,
        latency,
        outcome,
    }
}

fn add(a: &mut u64, b: u64) -> Result<(), String> {
    *a = a.checked_add(b).ok_or("demand accounting overflow")?;
    Ok(())
}
type Observation = (Vec<FlowResult>, Vec<LinkLoad>, Metrics);
fn observe(
    physical: &Topology,
    hosts: &[Host],
    flows: &[Flow],
    active: &BTreeSet<u64>,
    state: &ForwardingState,
    seed: u64,
) -> Result<Observation, String> {
    let g = physical.graph();
    let host_map: BTreeMap<_, _> = hosts.iter().map(|h| (h.id, h.clone())).collect();
    let mut tracer = FlowTracer::new(&g, &host_map, state);
    let mut components = BTreeMap::new();
    for &u in g.adj.keys() {
        if !components.contains_key(&u) {
            for v in g.distances([u]).keys() {
                components.insert(*v, u);
            }
        }
    }
    let mut loads: BTreeMap<(Id, Id, Id), LinkLoad> = BTreeMap::new();
    for l in &physical.links {
        let a = g.interfaces[&l.a].router;
        let b = g.interfaces[&l.b].router;
        for (from, to) in [(a, b), (b, a)] {
            loads.insert(
                (l.id, from, to),
                LinkLoad {
                    link: l.id,
                    from,
                    to,
                    demand: 0,
                    capacity: l.capacity,
                },
            );
        }
    }
    let mut metrics = Metrics {
        offered_demand: 0,
        delivered_demand: 0,
        dropped_demand: 0,
        looped_demand: 0,
        delivered_hops: vec![],
        max_link_utilization: Ratio {
            numerator: 0,
            denominator: 1,
        },
        diversity: vec![],
    };
    type PathSet = BTreeSet<Vec<(Id, Id, Id)>>;
    let mut diversity: BTreeMap<(Id, Id), PathSet> = BTreeMap::new();
    let mut results = vec![];
    for flow in flows.iter().filter(|f| active.contains(&f.flow_id)) {
        let s = &host_map[&flow.src];
        let d = &host_map[&flow.dst];
        let reachable =
            g.host_up(s) && g.host_up(d) && components.get(&s.router) == components.get(&d.router);
        let result = tracer.trace(seed, flow, reachable);
        add(&mut metrics.offered_demand, flow.demand)?;
        match result.outcome {
            Outcome::Delivered => {
                add(&mut metrics.delivered_demand, flow.demand)?;
                metrics.delivered_hops.push(result.hop_count);
            }
            Outcome::Looped { .. } => add(&mut metrics.looped_demand, flow.demand)?,
            _ => add(&mut metrics.dropped_demand, flow.demand)?,
        }
        for h in &result.path {
            add(
                &mut loads.get_mut(&(h.link, h.router, h.next)).unwrap().demand,
                flow.demand,
            )?;
        }
        let paths = diversity.entry((flow.src, flow.dst)).or_default();
        if result.outcome == Outcome::Delivered {
            paths.insert(
                result
                    .path
                    .iter()
                    .map(|h| (h.link, h.router, h.next))
                    .collect(),
            );
        }
        results.push(result);
    }
    for ((src, dst), paths) in diversity {
        let first: BTreeSet<_> = paths.iter().filter_map(|p| p.first()).collect();
        let h = &host_map[&src];
        let exposed = state
            .routers
            .get(&h.router)
            .zip(tracer.lookup(h.router, Context::Spray, host_map[&dst].address))
            .and_then(|(f, e)| match e.action {
                Action::Group { id } => f.groups.get(&id).map(Vec::len),
                _ => Some(0),
            })
            .unwrap_or(0);
        metrics.diversity.push(Diversity {
            src,
            dst,
            sampled_paths: paths.len(),
            sampled_first_hops: first.len(),
            exposed_first_hops: exposed,
        });
    }
    for l in loads.values() {
        let r = &metrics.max_link_utilization;
        if l.demand as u128 * r.denominator as u128 > r.numerator as u128 * l.capacity as u128 {
            metrics.max_link_utilization = Ratio {
                numerator: l.demand,
                denominator: l.capacity,
            };
        }
    }
    metrics.delivered_hops.sort();
    Ok((results, loads.into_values().collect(), metrics))
}

pub fn run(scenario: &Scenario) -> Result<SimulationResult, String> {
    let s = scenario.normalized()?;
    let mut physical = s.topology.clone();
    let mut known = physical.clone();
    let mut installed = ForwardingState::default();
    let mut desired = ForwardingState::default();
    let mut active = BTreeSet::new();
    let mut failures = vec![];
    let mut timeline = vec![];
    let mut warnings = BTreeSet::new();
    let mut desired_view = None;
    let mut forwarding_digest: Option<String> = None;
    for e in &s.events {
        let mut operations = vec![];
        match &e.action {
            EventAction::LinkState { link, up } => {
                physical
                    .links
                    .iter_mut()
                    .find(|l| l.id == *link)
                    .unwrap()
                    .up = *up
            }
            EventAction::RouterState { router, up } => {
                physical
                    .routers
                    .iter_mut()
                    .find(|r| r.id == *router)
                    .unwrap()
                    .up = *up;
                if !up && installed.routers.remove(router).is_some() {
                    forwarding_digest = None;
                }
            }
            EventAction::InterfaceState { interface, up } => {
                physical
                    .interfaces
                    .iter_mut()
                    .find(|i| i.id == *interface)
                    .unwrap()
                    .up = *up
            }
            EventAction::TopologyUpdate { topology } => known = topology.clone(),
            EventAction::ObserveTopology => known = physical.clone(),
            EventAction::TrafficStart { flow_ids } => active.extend(
                flow_ids
                    .clone()
                    .unwrap_or_else(|| s.flows.iter().map(|f| f.flow_id).collect()),
            ),
            EventAction::TrafficStop { flow_ids } => {
                if let Some(ids) = flow_ids {
                    for id in ids {
                        active.remove(id);
                    }
                } else {
                    active.clear();
                }
            }
            EventAction::Reconcile { router } => {
                // Hosts, seed and strategy are fixed for this run. Cache only successful
                // calculations of the supplied view; failed attempts still emit failures.
                if desired_view.as_ref() != Some(&known) {
                    match calculate(&known, &s.hosts, s.seed, &s.strategy) {
                        Err(error) => failures.push(Failure {
                            time: e.time,
                            sequence: e.sequence,
                            error,
                        }),
                        Ok(calculation) => {
                            warnings.extend(calculation.warnings);
                            desired = calculation.forwarding;
                            desired_view = Some(known.clone());
                        }
                    }
                }
                if desired_view.as_ref() == Some(&known) {
                    let plan = match router {
                        Some(router) => ReconcilePlan::for_router(&installed, &desired, *router),
                        None => ReconcilePlan::between(&installed, &desired),
                    };
                    if !plan.operations.is_empty() {
                        forwarding_digest = None;
                    }
                    plan.apply(&mut installed)?;
                    operations = plan.operations;
                }
            }
        }
        let (flow_results, link_utilization, metrics) =
            observe(&physical, &s.hosts, &s.flows, &active, &installed, s.seed)?;
        let current_digest = match &forwarding_digest {
            Some(value) => value.clone(),
            None => {
                let value = digest("forwarding-v1", &installed).map_err(|e| e.to_string())?;
                forwarding_digest = Some(value.clone());
                value
            }
        };
        timeline.push(Snapshot {
            time: e.time,
            sequence: e.sequence,
            forwarding_digest: current_digest,
            topology_synchronized: known == physical,
            reconciled: desired_view.as_ref() == Some(&known) && installed == desired,
            operations,
            flow_results,
            link_utilization,
            metrics,
        });
    }
    let (flow_results, link_utilization, metrics) = match timeline.last() {
        Some(last) => (
            last.flow_results.clone(),
            last.link_utilization.clone(),
            last.metrics.clone(),
        ),
        None => observe(&physical, &s.hosts, &s.flows, &active, &installed, s.seed)?,
    };
    Ok(SimulationResult {
        version: 1,
        scenario_digest: digest("spraypoint-scenario-v1", &s).map_err(|e| e.to_string())?,
        final_topology: physical,
        final_known_topology: known,
        final_forwarding_state: installed,
        final_desired_state: desired,
        flow_results,
        link_utilization,
        failures,
        metrics,
        warnings: warnings.into_iter().collect(),
        timeline,
    })
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct Comparison {
    pub spraypoint: SimulationResult,
    pub spf_ecmp: SimulationResult,
}
pub fn compare(scenario: &Scenario) -> Result<Comparison, String> {
    if !matches!(scenario.strategy, Strategy::Spraypoint { .. }) {
        return Err("comparison input must specify SprayPoint parameters".into());
    }
    let spraypoint = run(scenario)?;
    let mut baseline = scenario.clone();
    baseline.strategy = Strategy::SpfEcmp;
    Ok(Comparison {
        spraypoint,
        spf_ecmp: run(&baseline)?,
    })
}
