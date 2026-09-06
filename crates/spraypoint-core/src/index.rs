use crate::*;
use std::collections::BTreeMap;

// Both borrowed and persistent indices use the same prefix and tie semantics.
struct PrefixTable<T> {
    entries: Vec<(u8, u32, T)>,
    lengths: Vec<(u8, std::ops::Range<usize>)>,
}

impl<T> PrefixTable<T> {
    fn new(entries: impl IntoIterator<Item = (Prefix, T)>) -> Self {
        let mut entries: Vec<_> = entries
            .into_iter()
            .filter(|(prefix, _)| prefix.length <= 32)
            .map(|(prefix, value)| (prefix.length, prefix.network & mask(prefix.length), value))
            .collect();
        // Stable ordering preserves the last route for duplicate normalized prefixes.
        entries.sort_by_key(|&(length, network, _)| (std::cmp::Reverse(length), network));
        entries.dedup_by(|a, b| {
            if (a.0, a.1) == (b.0, b.1) {
                std::mem::swap(&mut a.2, &mut b.2);
                true
            } else {
                false
            }
        });
        let mut lengths = Vec::new();
        let mut start = 0;
        while start < entries.len() {
            let length = entries[start].0;
            let end = start + entries[start..].partition_point(|e| e.0 == length);
            lengths.push((length, start..end));
            start = end;
        }
        Self { entries, lengths }
    }

    fn lookup(&self, address: u32) -> Option<&T> {
        self.lengths.iter().find_map(|(length, range)| {
            let entries = &self.entries[range.clone()];
            entries
                .binary_search_by_key(&(address & mask(*length)), |e| e.1)
                .ok()
                .map(|i| &entries[i].2)
        })
    }
}

/// Borrowed longest-prefix index. Its borrow prevents editing the source table.
pub struct PrefixIndex<'a> {
    table: PrefixTable<&'a Entry>,
}

impl<'a> PrefixIndex<'a> {
    pub fn new(table: &'a BTreeMap<Id, Entry>) -> Self {
        Self {
            table: PrefixTable::new(table.values().map(|entry| (entry.prefix, entry))),
        }
    }

    pub fn lookup(&self, address: u32) -> Option<&'a Entry> {
        self.table.lookup(address).copied()
    }
}

/// Owned prefix-to-route-key index for caches spanning observations.
/// Rebuild whenever entries are added, removed, or their prefixes change.
/// Actions and nexthop groups must still be read from the current installed FIB.
pub struct PrefixRoutes {
    table: PrefixTable<Id>,
}

impl PrefixRoutes {
    pub fn new(table: &BTreeMap<Id, Entry>) -> Self {
        Self {
            table: PrefixTable::new(table.iter().map(|(&id, entry)| (entry.prefix, id))),
        }
    }

    pub fn lookup(&self, address: u32) -> Option<Id> {
        self.table.lookup(address).copied()
    }
}

fn mask(length: u8) -> u32 {
    if length == 0 {
        0
    } else {
        u32::MAX << (32 - length)
    }
}

/// One ID mapping shared by all destination calculations on an immutable graph.
pub(crate) struct DenseGraph<'a> {
    pub ids: Vec<Id>,
    pub indices: BTreeMap<Id, usize>,
    pub neighbors: Vec<Vec<usize>>,
    pub hops: Vec<&'a [Nexthop]>,
    pub components: Vec<usize>,
}

impl<'a> DenseGraph<'a> {
    pub fn new(graph: &'a Graph) -> Self {
        let ids: Vec<_> = graph.adj.keys().copied().collect();
        let indices: BTreeMap<_, _> = ids.iter().enumerate().map(|(i, &id)| (id, i)).collect();
        let neighbors: Vec<Vec<usize>> = graph
            .adj
            .values()
            .map(|hops| hops.iter().map(|hop| indices[&hop.neighbor]).collect())
            .collect();
        let mut components = vec![usize::MAX; ids.len()];
        let mut queue = Vec::with_capacity(ids.len());
        for root in 0..ids.len() {
            if components[root] != usize::MAX {
                continue;
            }
            components[root] = root;
            queue.clear();
            queue.push(root);
            let mut cursor = 0;
            while cursor < queue.len() {
                let u = queue[cursor];
                cursor += 1;
                for &v in &neighbors[u] {
                    if components[v] == usize::MAX {
                        components[v] = root;
                        queue.push(v);
                    }
                }
            }
        }
        Self {
            ids,
            indices,
            neighbors,
            hops: graph.adj.values().map(Vec::as_slice).collect(),
            components,
        }
    }
}

/// Scratch is reused and results stay dense until the portable FIB is assembled.
pub(crate) struct Bfs {
    pub distances: Vec<usize>,
    queue: Vec<usize>,
}

impl Bfs {
    pub fn new(size: usize) -> Self {
        Self {
            distances: vec![usize::MAX; size],
            queue: Vec::with_capacity(size),
        }
    }

    pub fn run(&mut self, graph: &DenseGraph<'_>, starts: impl IntoIterator<Item = usize>) {
        self.distances.fill(usize::MAX);
        self.queue.clear();
        for i in starts {
            if self.distances[i] == usize::MAX {
                self.distances[i] = 0;
                self.queue.push(i);
            }
        }
        let mut cursor = 0;
        while cursor < self.queue.len() {
            let u = self.queue[cursor];
            cursor += 1;
            let next = self.distances[u] + 1;
            for &v in &graph.neighbors[u] {
                if self.distances[v] == usize::MAX {
                    self.distances[v] = next;
                    self.queue.push(v);
                }
            }
        }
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
            let dense = DenseGraph::new(&graph);
            let mut bfs = Bfs::new(ids.len());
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
                bfs.run(
                    &dense,
                    starts
                        .iter()
                        .filter_map(|id| dense.indices.get(id).copied()),
                );
                let distances: BTreeMap<_, _> = dense
                    .ids
                    .iter()
                    .copied()
                    .zip(bfs.distances.iter().copied())
                    .filter(|&(_, d)| d != usize::MAX)
                    .collect();
                assert_eq!(distances, graph.distances(starts));
            }
            for (u, &id) in dense.ids.iter().enumerate() {
                let reachable = graph.distances([id]);
                for (v, &other) in dense.ids.iter().enumerate() {
                    assert_eq!(
                        dense.components[u] == dense.components[v],
                        reachable.contains_key(&other)
                    );
                }
            }
        }
    }
}
