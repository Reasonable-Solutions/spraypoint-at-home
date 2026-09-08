//! Routing-independent, deterministic simple-graph experiments.
mod controlled;
mod generate;
pub use controlled::*;
mod graph6;
mod metrics;
mod neighborhood;
pub use generate::*;
pub use graph6::*;
pub use metrics::*;
pub use neighborhood::*;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};

pub type Id = u32;
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Node {
    pub id: Id,
    pub up: bool,
}
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Edge {
    pub id: Id,
    pub a: Id,
    pub b: Id,
    pub capacity: u64,
    pub cost: u64,
    pub up: bool,
}
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Network {
    pub version: u32,
    pub nodes: Vec<Node>,
    pub edges: Vec<Edge>,
}
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Fixture {
    pub generator: String,
    pub generator_version: u32,
    pub seed: u64,
    pub parameters: BTreeMap<String, u64>,
    pub graph: Network,
}
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
#[serde(tag = "kind", content = "id", rename_all = "snake_case")]
pub enum Failure {
    Edge(Id),
    Node(Id),
}
impl Network {
    pub fn from_edges(n: Id, pairs: &[(Id, Id)]) -> Result<Self, String> {
        let mut pairs: Vec<_> = pairs.iter().map(|&(a, b)| (a.min(b), a.max(b))).collect();
        pairs.sort();
        let mut graph = Self {
            version: 1,
            nodes: (0..n).map(|id| Node { id, up: true }).collect(),
            edges: pairs
                .into_iter()
                .enumerate()
                .map(|(i, (a, b))| Edge {
                    id: i as Id,
                    a,
                    b,
                    capacity: 1000,
                    cost: 1,
                    up: true,
                })
                .collect(),
        };
        graph.normalize()?;
        Ok(graph)
    }
    pub fn normalize(&mut self) -> Result<(), String> {
        if self.version != 1 {
            return Err("unsupported graph version".into());
        }
        self.nodes.sort_by_key(|v| v.id);
        self.edges.sort_by_key(|e| e.id);
        let ids: BTreeSet<_> = self.nodes.iter().map(|v| v.id).collect();
        if ids.len() != self.nodes.len() {
            return Err("duplicate node ID".into());
        }
        let mut edges = BTreeSet::new();
        let mut pairs = BTreeSet::new();
        for e in &mut self.edges {
            if e.a > e.b {
                std::mem::swap(&mut e.a, &mut e.b);
            }
            if !edges.insert(e.id)
                || e.a == e.b
                || !ids.contains(&e.a)
                || !ids.contains(&e.b)
                || e.capacity == 0
                || e.cost == 0
                || !pairs.insert((e.a, e.b))
            {
                return Err("invalid edge: duplicate ID, loop, parallel link, unknown endpoint or zero metadata".into());
            }
        }
        Ok(())
    }
    pub fn canonical(&self) -> Result<Vec<u8>, String> {
        let mut graph = self.clone();
        graph.normalize()?;
        json(&graph)
    }
    /// Preserves provisioning, identities, metadata and administrative state.
    /// This is NOT an isomorphism-invariant identifier.
    pub fn digest(&self) -> Result<String, String> {
        Ok(blake3::hash(&self.canonical()?).to_hex().to_string())
    }
    pub fn active(&self) -> Active {
        let ids: Vec<_> = self.nodes.iter().filter(|v| v.up).map(|v| v.id).collect();
        let indices: BTreeMap<_, _> = ids.iter().enumerate().map(|(i, &id)| (id, i)).collect();
        let mut adjacency = vec![vec![]; ids.len()];
        let mut edges = vec![];
        for e in self.edges.iter().filter(|e| e.up) {
            if let (Some(&a), Some(&b)) = (indices.get(&e.a), indices.get(&e.b)) {
                let index = edges.len();
                edges.push((a, b, e.clone()));
                adjacency[a].push((b, index));
                adjacency[b].push((a, index));
            }
        }
        for neighbors in &mut adjacency {
            neighbors.sort();
        }
        Active {
            ids,
            adjacency,
            edges,
        }
    }
    pub fn fail(&self, failures: &[Failure]) -> Result<Self, String> {
        let mut graph = self.clone();
        graph.normalize()?;
        for failure in failures {
            match failure {
                Failure::Edge(id) => {
                    graph
                        .edges
                        .iter_mut()
                        .find(|e| e.id == *id)
                        .ok_or("unknown failed edge")?
                        .up = false
                }
                Failure::Node(id) => {
                    graph
                        .nodes
                        .iter_mut()
                        .find(|v| v.id == *id)
                        .ok_or("unknown failed node")?
                        .up = false
                }
            }
        }
        Ok(graph)
    }
    pub fn singles(&self) -> Vec<Vec<Failure>> {
        self.edges
            .iter()
            .filter(|e| e.up)
            .map(|e| vec![Failure::Edge(e.id)])
            .chain(
                self.nodes
                    .iter()
                    .filter(|v| v.up)
                    .map(|v| vec![Failure::Node(v.id)]),
            )
            .collect()
    }
    /// Same-kind double failures. None means exhaustive; a limit selects by hash.
    pub fn doubles(&self, limit: Option<usize>, seed: u64) -> Vec<Vec<Failure>> {
        let mut out = vec![];
        for items in [
            self.edges
                .iter()
                .filter(|e| e.up)
                .map(|e| Failure::Edge(e.id))
                .collect::<Vec<_>>(),
            self.nodes
                .iter()
                .filter(|v| v.up)
                .map(|v| Failure::Node(v.id))
                .collect(),
        ] {
            let mut pairs = vec![];
            for i in 0..items.len() {
                for j in i + 1..items.len() {
                    pairs.push(vec![items[i].clone(), items[j].clone()]);
                }
            }
            pairs.sort_by_key(|p| (digest(&("failure-double-v1", seed, p)).unwrap(), p.clone()));
            pairs.truncate(limit.unwrap_or(pairs.len()));
            out.extend(pairs);
        }
        out.sort();
        out
    }
}
#[derive(Clone, Debug)]
pub struct Active {
    pub ids: Vec<Id>,
    pub adjacency: Vec<Vec<(usize, usize)>>,
    pub edges: Vec<(usize, usize, Edge)>,
}
impl Active {
    pub fn distances(&self, src: usize) -> Vec<Option<usize>> {
        let mut distances = vec![None; self.ids.len()];
        let mut queue = std::collections::VecDeque::from([src]);
        distances[src] = Some(0);
        while let Some(u) = queue.pop_front() {
            for &(v, _) in &self.adjacency[u] {
                if distances[v].is_none() {
                    distances[v] = Some(distances[u].unwrap() + 1);
                    queue.push_back(v);
                }
            }
        }
        distances
    }
    pub fn connected(&self) -> bool {
        !self.ids.is_empty() && self.distances(0).iter().all(Option::is_some)
    }
}
pub fn json<T: Serialize>(value: &T) -> Result<Vec<u8>, String> {
    let mut bytes = serde_json::to_vec(value).map_err(|e| e.to_string())?;
    bytes.push(b'\n');
    Ok(bytes)
}
pub fn digest<T: Serialize>(value: &T) -> Result<String, String> {
    Ok(blake3::hash(&json(value)?).to_hex().to_string())
}
/// Versioned SplitMix64, explicit state; not uniform graph sampling.
pub fn mix(mut x: u64) -> u64 {
    x = x.wrapping_add(0x9e3779b97f4a7c15);
    x = (x ^ (x >> 30)).wrapping_mul(0xbf58476d1ce4e5b9);
    x = (x ^ (x >> 27)).wrapping_mul(0x94d049bb133111eb);
    x ^ (x >> 31)
}
