//! Destination-local, routing-independent closed-neighborhood deletion profiles.
use crate::*;

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct ResidualComponent {
    pub nodes: Vec<Id>,
    /// Distances in the original active component, not the deleted graph.
    pub distance_histogram: BTreeMap<usize, usize>,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct NeighborhoodProfile {
    pub router: Id,
    pub distance_histogram: BTreeMap<usize, usize>,
    /// For each immediate neighbor: its neighbors outside the closed
    /// neighborhood. Includes empty lists, so leaves remain explicit.
    pub boundary_neighbors: BTreeMap<Id, Vec<Id>>,
    /// Components of `G - N[router]`, restricted to `router`'s physical component.
    pub residual_components: Vec<ResidualComponent>,
}

pub fn neighborhood_profiles(network: &Network) -> Result<Vec<NeighborhoodProfile>, String> {
    let mut network = network.clone();
    network.normalize()?;
    let g = network.active();
    let mut profiles = vec![];
    for t in 0..g.ids.len() {
        let distances = g.distances(t);
        let residual = |v: usize| distances[v].is_some_and(|d| d >= 2);
        let mut distance_histogram = BTreeMap::new();
        for d in distances.iter().flatten() {
            *distance_histogram.entry(*d).or_default() += 1;
        }
        let boundary_neighbors = g.adjacency[t]
            .iter()
            .map(|&(u, _)| {
                (
                    g.ids[u],
                    g.adjacency[u]
                        .iter()
                        .filter(|&&(v, _)| residual(v))
                        .map(|&(v, _)| g.ids[v])
                        .collect(),
                )
            })
            .collect();
        let mut visited = vec![false; g.ids.len()];
        let mut residual_components = vec![];
        for start in 0..g.ids.len() {
            if !residual(start) || visited[start] {
                continue;
            }
            visited[start] = true;
            let mut queue = std::collections::VecDeque::from([start]);
            let mut nodes = vec![];
            let mut histogram = BTreeMap::new();
            while let Some(u) = queue.pop_front() {
                nodes.push(g.ids[u]);
                *histogram.entry(distances[u].unwrap()).or_default() += 1;
                for &(v, _) in &g.adjacency[u] {
                    if residual(v) && !visited[v] {
                        visited[v] = true;
                        queue.push_back(v);
                    }
                }
            }
            nodes.sort();
            residual_components.push(ResidualComponent {
                nodes,
                distance_histogram: histogram,
            });
        }
        profiles.push(NeighborhoodProfile {
            router: g.ids[t],
            distance_histogram,
            boundary_neighbors,
            residual_components,
        });
    }
    Ok(profiles)
}
