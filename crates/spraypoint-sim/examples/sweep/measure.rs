use serde::Serialize;
use spraypoint_core::*;
use spraypoint_sim::*;
use std::collections::{BTreeMap, BTreeSet};

pub fn flows(hosts: &[Host], pattern: &str, ids: u32, elephant: bool) -> Vec<Flow> {
    let mut flows = traffic_matrix(hosts, ids, 909, pattern).unwrap();
    for group in flows.chunks_mut(ids as usize) {
        for (index, flow) in group.iter_mut().enumerate() {
            flow.demand = if !elephant || ids == 1 {
                4096 / ids as u64
            } else if index == 0 {
                3072
            } else {
                1024 / (ids as u64 - 1) + u64::from(index as u64 <= 1024 % (ids as u64 - 1))
            };
        }
        assert_eq!(group.iter().map(|f| f.demand).sum::<u64>(), 4096);
    }
    flows
}
pub fn quantile(values: &[f64], q: f64) -> f64 {
    if values.is_empty() {
        0.0
    } else {
        values[((values.len() as f64 * q).ceil() as usize).saturating_sub(1)]
    }
}
pub struct Environment<'a> {
    graph: Graph,
    hosts: BTreeMap<Id, Host>,
    distances: BTreeMap<Id, BTreeMap<Id, usize>>,
    topology: &'a Topology,
}
#[derive(Debug, Serialize)]
pub struct Measurement {
    pub offered: u64,
    pub reachable: u64,
    pub delivered: u64,
    pub looped: u64,
    pub max_utilization: f64,
    pub demand_hops: u64,
    pub stretch_p50: f64,
    pub stretch_p95: f64,
    pub stretch_p99: f64,
    pub mean_sampled_paths: f64,
    pub mean_sampled_first_hops: f64,
}
impl<'a> Environment<'a> {
    pub fn new(topology: &'a Topology, hosts: &[Host]) -> Self {
        let graph = topology.graph();
        let distances = hosts
            .iter()
            .map(|h| (h.router, graph.distances([h.router])))
            .collect();
        Self {
            graph,
            hosts: hosts.iter().map(|h| (h.id, h.clone())).collect(),
            distances,
            topology,
        }
    }
    pub fn observe(&self, state: &ForwardingState, seed: u64, flows: &[Flow]) -> Measurement {
        let mut tracer = FlowTracer::new(&self.graph, &self.hosts, state);
        let mut m = Measurement {
            offered: 0,
            reachable: 0,
            delivered: 0,
            looped: 0,
            max_utilization: 0.0,
            demand_hops: 0,
            stretch_p50: 0.0,
            stretch_p95: 0.0,
            stretch_p99: 0.0,
            mean_sampled_paths: 0.0,
            mean_sampled_first_hops: 0.0,
        };
        let mut loads = BTreeMap::<(Id, Id), u64>::new();
        let mut stretches = vec![];
        let mut paths = BTreeMap::<(Id, Id), BTreeSet<Vec<Id>>>::new();
        for flow in flows {
            let src = &self.hosts[&flow.src];
            let dst = &self.hosts[&flow.dst];
            let distance = self.distances[&src.router].get(&dst.router);
            let reachable =
                self.graph.host_up(src) && self.graph.host_up(dst) && distance.is_some();
            let result = tracer.trace(seed, flow, reachable);
            m.offered += flow.demand;
            if reachable {
                m.reachable += flow.demand;
            }
            let path_set = paths.entry((flow.src, flow.dst)).or_default();
            match result.outcome {
                Outcome::Delivered => {
                    assert!(reachable);
                    m.delivered += flow.demand;
                    if *distance.unwrap() > 0 {
                        stretches.push(result.hop_count as f64 / *distance.unwrap() as f64);
                    }
                    path_set.insert(result.path.iter().map(|h| h.link).collect());
                }
                Outcome::Looped { .. } => m.looped += flow.demand,
                _ => {}
            }
            for hop in &result.path {
                *loads.entry((hop.link, hop.router)).or_default() += flow.demand;
                m.demand_hops += flow.demand;
            }
        }
        for l in &self.topology.links {
            for router in [
                self.graph.interfaces[&l.a].router,
                self.graph.interfaces[&l.b].router,
            ] {
                m.max_utilization = m
                    .max_utilization
                    .max(*loads.get(&(l.id, router)).unwrap_or(&0) as f64 / l.capacity as f64);
            }
        }
        stretches.sort_by(f64::total_cmp);
        m.stretch_p50 = quantile(&stretches, 0.5);
        m.stretch_p95 = quantile(&stretches, 0.95);
        m.stretch_p99 = quantile(&stretches, 0.99);
        if !paths.is_empty() {
            m.mean_sampled_paths =
                paths.values().map(|p| p.len()).sum::<usize>() as f64 / paths.len() as f64;
            m.mean_sampled_first_hops = paths
                .values()
                .map(|p| {
                    p.iter()
                        .filter_map(|p| p.first())
                        .collect::<BTreeSet<_>>()
                        .len()
                })
                .sum::<usize>() as f64
                / paths.len() as f64;
        }
        m
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn measurement_matches_simulator_and_demand_is_constant() {
        let mut scenario = cube_scenario(72555, 1);
        for ids in [1, 4, 16, 64] {
            for elephant in [false, true] {
                scenario.flows = flows(&scenario.hosts, "permutation", ids, elephant);
                scenario.events.truncate(2);
                let result = run(&scenario).unwrap();
                let m = Environment::new(&scenario.topology, &scenario.hosts).observe(
                    &result.final_forwarding_state,
                    scenario.seed,
                    &scenario.flows,
                );
                assert_eq!(m.offered, 8 * 4096);
                assert_eq!(m.offered, result.metrics.offered_demand);
                assert_eq!(m.delivered, result.metrics.delivered_demand);
                assert_eq!(
                    m.demand_hops,
                    result
                        .link_utilization
                        .iter()
                        .map(|l| l.demand)
                        .sum::<u64>()
                );
                assert_eq!(
                    m.max_utilization,
                    result.metrics.max_link_utilization.numerator as f64
                        / result.metrics.max_link_utilization.denominator as f64
                );
                assert_eq!(
                    m.mean_sampled_paths,
                    result
                        .metrics
                        .diversity
                        .iter()
                        .map(|d| d.sampled_paths)
                        .sum::<usize>() as f64
                        / result.metrics.diversity.len() as f64
                );
            }
        }
    }
    #[test]
    fn quantiles_use_nearest_rank() {
        assert_eq!(quantile(&[], 0.5), 0.0);
        assert_eq!(quantile(&[1.0, 2.0, 3.0, 4.0], 0.5), 2.0);
        assert_eq!(quantile(&[1.0, 2.0, 3.0, 4.0], 0.95), 4.0);
    }
}
