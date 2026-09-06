use crate::*;
use std::collections::BTreeMap;

/// Borrowed longest-prefix index. Rebuild after editing the source table;
/// the borrow prevents mutation while an index is in use.
pub struct PrefixIndex<'a> {
    lengths: Vec<(u8, BTreeMap<u32, &'a Entry>)>,
}

impl<'a> PrefixIndex<'a> {
    pub fn new(table: &'a BTreeMap<Id, Entry>) -> Self {
        let mut lengths: BTreeMap<u8, BTreeMap<u32, &'a Entry>> = BTreeMap::new();
        for entry in table.values() {
            let p = entry.prefix;
            if p.length <= 32 {
                // Match Prefix::contains even for noncanonical installed prefixes.
                // Later host IDs win equal-length ties, like Iterator::max_by_key.
                lengths
                    .entry(p.length)
                    .or_default()
                    .insert(p.network & mask(p.length), entry);
            }
        }
        Self {
            lengths: lengths.into_iter().rev().collect(),
        }
    }

    pub fn lookup(&self, address: u32) -> Option<&'a Entry> {
        self.lengths
            .iter()
            .find_map(|(length, prefixes)| prefixes.get(&(address & mask(*length))).copied())
    }
}

fn mask(length: u8) -> u32 {
    if length == 0 {
        0
    } else {
        u32::MAX << (32 - length)
    }
}

/// Dense scratch space for repeated BFS queries on one immutable graph.
/// Public topology IDs need not be contiguous or small.
pub(crate) struct Bfs {
    ids: Vec<Id>,
    indices: BTreeMap<Id, usize>,
    neighbors: Vec<Vec<usize>>,
    distances: Vec<usize>,
    queue: Vec<usize>,
}

impl Bfs {
    pub(crate) fn new(graph: &Graph) -> Self {
        let ids: Vec<_> = graph.adj.keys().copied().collect();
        let indices: BTreeMap<_, _> = ids.iter().enumerate().map(|(i, &id)| (id, i)).collect();
        let neighbors = graph
            .adj
            .values()
            .map(|hops| hops.iter().map(|hop| indices[&hop.neighbor]).collect())
            .collect();
        Self {
            distances: vec![usize::MAX; ids.len()],
            queue: Vec::with_capacity(ids.len()),
            ids,
            indices,
            neighbors,
        }
    }

    pub(crate) fn distances(
        &mut self,
        starts: impl IntoIterator<Item = Id>,
    ) -> BTreeMap<Id, usize> {
        self.distances.fill(usize::MAX);
        self.queue.clear();
        for start in starts {
            if let Some(&i) = self.indices.get(&start) {
                if self.distances[i] == usize::MAX {
                    self.distances[i] = 0;
                    self.queue.push(i);
                }
            }
        }
        let mut cursor = 0;
        while cursor < self.queue.len() {
            let u = self.queue[cursor];
            cursor += 1;
            let next = self.distances[u] + 1;
            for &v in &self.neighbors[u] {
                if self.distances[v] == usize::MAX {
                    self.distances[v] = next;
                    self.queue.push(v);
                }
            }
        }
        self.ids
            .iter()
            .copied()
            .zip(self.distances.iter().copied())
            .filter(|&(_, d)| d != usize::MAX)
            .collect()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dense_bfs_matches_reference_for_sparse_ids_and_reused_workspace() {
        let ids = [0, 17, 65536, u32::MAX - 1, u32::MAX];
        for edges in 0..64 {
            let mut graph = Graph {
                adj: ids.into_iter().map(|id| (id, vec![])).collect(),
                interfaces: BTreeMap::new(),
                links: BTreeMap::new(),
            };
            let mut bit = 0;
            for a in 0..4 {
                for b in a + 1..4 {
                    if edges & (1 << bit) != 0 {
                        for (u, v) in [(ids[a], ids[b]), (ids[b], ids[a])] {
                            graph.adj.get_mut(&u).unwrap().push(Nexthop {
                                neighbor: v,
                                interface: bit,
                                link: bit,
                                weight: 1,
                            });
                        }
                    }
                    bit += 1;
                }
            }
            let mut bfs = Bfs::new(&graph);
            for starts in [
                vec![],
                vec![999],
                vec![0, 0, 999],
                vec![0, 65536],
                vec![u32::MAX],
            ]
            .into_iter()
            .chain(ids.map(|id| vec![id]))
            {
                assert_eq!(bfs.distances(starts.clone()), graph.distances(starts));
            }
        }
    }
}
