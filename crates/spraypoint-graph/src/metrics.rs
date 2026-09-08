use crate::*;
use std::collections::VecDeque;

#[derive(Clone, Copy, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct Rational {
    pub numerator: u128,
    pub denominator: u128,
}
impl Rational {
    pub fn new(numerator: u128, denominator: u128) -> Self {
        assert!(denominator > 0);
        let mut a = numerator;
        let mut b = denominator;
        while b != 0 {
            (a, b) = (b, a % b);
        }
        Self {
            numerator: numerator / a,
            denominator: denominator / a,
        }
    }
    pub fn value(self) -> f64 {
        self.numerator as f64 / self.denominator as f64
    }
    fn less(self, other: Self) -> bool {
        self.compare(&other) == std::cmp::Ordering::Less
    }
    pub fn checked_add(self, other: Self) -> Option<Self> {
        Some(Self::new(
            self.numerator
                .checked_mul(other.denominator)?
                .checked_add(other.numerator.checked_mul(self.denominator)?)?,
            self.denominator.checked_mul(other.denominator)?,
        ))
    }
}
impl Rational {
    pub fn compare(&self, other: &Self) -> std::cmp::Ordering {
        // Continued fractions avoid overflowing cross products of u128 values.
        let (mut a, mut b, mut c, mut d) = (
            self.numerator,
            self.denominator,
            other.numerator,
            other.denominator,
        );
        let mut reverse = false;
        loop {
            let ordering = (a / b).cmp(&(c / d));
            if ordering != std::cmp::Ordering::Equal {
                return if reverse {
                    ordering.reverse()
                } else {
                    ordering
                };
            }
            let (x, y) = (a % b, c % d);
            if x == 0 || y == 0 {
                let ordering = x.cmp(&y);
                return if reverse {
                    ordering.reverse()
                } else {
                    ordering
                };
            }
            (a, b, c, d) = (b, x, d, y);
            reverse = !reverse;
        }
    }
}
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
#[serde(tag = "status", content = "value", rename_all = "snake_case")]
pub enum Score<T> {
    Exact(T),
    Unavailable(String),
}
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Budget {
    pub subsets_max_n: usize,
    pub pairwise_max_n: usize,
    pub spectral_max_n: usize,
    pub witnesses: bool,
}
impl Default for Budget {
    fn default() -> Self {
        Self {
            subsets_max_n: 20,
            pairwise_max_n: 64,
            spectral_max_n: 64,
            witnesses: false,
        }
    }
}
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct PairDiversity {
    pub a: Id,
    pub b: Id,
    pub edge_disjoint: usize,
    pub vertex_disjoint: usize,
    pub edge_paths: Vec<Vec<Id>>,
    pub vertex_paths: Vec<Vec<Id>>,
}
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct Spectrum {
    pub normalized_laplacian_lambda2: f64,
    pub tolerance: f64,
    pub max_off_diagonal: f64,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct FailureScores {
    pub failures: Vec<Failure>,
    pub graph_digest: String,
    pub scores: Scores,
    pub diameter_delta: Option<i64>,
    pub edge_connectivity_delta: Option<i64>,
    pub vertex_connectivity_delta: Option<i64>,
    pub expansion_delta: Option<(i128, u128)>,
    /// (a,b,edge diversity delta, internally vertex-disjoint diversity delta).
    /// Only surviving endpoints; removed endpoints aren't zero-path pairs.
    pub surviving_pair_diversity_delta: Vec<(Id, Id, i64, i64)>,
}
pub fn score_failure(
    graph: &Network,
    baseline: &Scores,
    failures: &[Failure],
    budget: &Budget,
) -> Result<FailureScores, String> {
    let failed = graph.fail(failures)?;
    let scores = score(&failed, budget)?;
    let delta = |a: &Score<usize>, b: &Score<usize>| match (a, b) {
        (Score::Exact(a), Score::Exact(b)) => Some(*b as i64 - *a as i64),
        _ => None,
    };
    let expansion_delta = match (&baseline.edge_expansion, &scores.edge_expansion) {
        (Score::Exact(a), Score::Exact(b)) => Some((
            (b.numerator * a.denominator) as i128 - (a.numerator * b.denominator) as i128,
            a.denominator * b.denominator,
        )),
        _ => None,
    };
    let mut surviving_pair_diversity_delta = vec![];
    if let (Score::Exact(before), Score::Exact(after)) =
        (&baseline.pair_diversity, &scores.pair_diversity)
    {
        let before: BTreeMap<_, _> = before.iter().map(|p| ((p.a, p.b), p)).collect();
        for p in after {
            if let Some(previous) = before.get(&(p.a, p.b)) {
                surviving_pair_diversity_delta.push((
                    p.a,
                    p.b,
                    p.edge_disjoint as i64 - previous.edge_disjoint as i64,
                    p.vertex_disjoint as i64 - previous.vertex_disjoint as i64,
                ));
            }
        }
    }
    Ok(FailureScores {
        failures: failures.to_vec(),
        graph_digest: failed.digest()?,
        diameter_delta: delta(&baseline.diameter, &scores.diameter),
        edge_connectivity_delta: delta(&baseline.edge_connectivity, &scores.edge_connectivity),
        vertex_connectivity_delta: delta(
            &baseline.vertex_connectivity,
            &scores.vertex_connectivity,
        ),
        expansion_delta,
        surviving_pair_diversity_delta,
        scores,
    })
}
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct Scores {
    pub n: usize,
    pub m: usize,
    pub degrees: BTreeMap<usize, usize>,
    pub density: Score<Rational>,
    pub components: Vec<Vec<Id>>,
    pub connected: bool,
    pub diameter: Score<usize>,
    pub component_diameters: Vec<usize>,
    pub distance_histogram: BTreeMap<usize, usize>,
    pub reachable_pairs: usize,
    pub unreachable_pairs: usize,
    pub mean_finite_distance: Score<Rational>,
    pub edge_connectivity: Score<usize>,
    pub vertex_connectivity: Score<usize>,
    pub minimum_capacity_cut: Score<u128>,
    pub minimum_edge_cut_witness: Score<Vec<Id>>,
    pub minimum_capacity_cut_witness: Score<Vec<Id>>,
    pub minimum_vertex_cut_witness: Score<Vec<Id>>,
    pub pair_diversity: Score<Vec<PairDiversity>>,
    pub edge_expansion: Score<Rational>,
    pub conductance: Score<Rational>,
    pub node_betweenness: Score<BTreeMap<Id, Rational>>,
    pub edge_betweenness: Score<BTreeMap<Id, Rational>>,
    pub spectrum: Result<Spectrum, String>,
}

fn cut_witness(g: &Active, weighted: bool) -> Vec<Id> {
    let cap = capacities(g, weighted);
    let mut best = None;
    for t in 1..g.ids.len() {
        let (value, net) = max_flow(cap.clone(), 0, t);
        if best
            .as_ref()
            .is_some_and(|(previous, _)| *previous <= value)
        {
            continue;
        }
        let mut reachable = BTreeSet::from([0]);
        let mut queue = VecDeque::from([0]);
        while let Some(u) = queue.pop_front() {
            for v in 0..g.ids.len() {
                if cap[u][v] - net[u][v] + net[v][u] > 0 && reachable.insert(v) {
                    queue.push_back(v);
                }
            }
        }
        let mut edges: Vec<_> = g
            .edges
            .iter()
            .filter(|(a, b, _)| reachable.contains(a) != reachable.contains(b))
            .map(|(_, _, e)| e.id)
            .collect();
        edges.sort();
        best = Some((value, edges));
    }
    best.map_or_else(Vec::new, |(_, edges)| edges)
}
fn vertex_cut_witness(g: &Active, connectivity: &Score<usize>, limit: usize) -> Score<Vec<Id>> {
    let n = g.ids.len();
    let Score::Exact(k) = connectivity else {
        return Score::Unavailable("connectivity unavailable".into());
    };
    if *k == 0 {
        return Score::Exact(vec![]);
    }
    if *k == n - 1 {
        return Score::Exact(g.ids[1..].to_vec());
    }
    if n > limit || n >= usize::BITS as usize {
        return Score::Unavailable("vertex-cut witness subset budget exceeded".into());
    }
    for mask in 1usize..(1usize << n) {
        if mask.count_ones() as usize != *k {
            continue;
        }
        let first = (0..n).find(|u| (mask >> u) & 1 == 0).unwrap();
        let mut seen = BTreeSet::from([first]);
        let mut queue = VecDeque::from([first]);
        while let Some(u) = queue.pop_front() {
            for &(v, _) in &g.adjacency[u] {
                if (mask >> v) & 1 == 0 && seen.insert(v) {
                    queue.push_back(v);
                }
            }
        }
        if seen.len() < n - k {
            return Score::Exact(
                (0..n)
                    .filter(|u| (mask >> u) & 1 != 0)
                    .map(|u| g.ids[u])
                    .collect(),
            );
        }
    }
    Score::Unavailable("no witness found (invariant violation)".into())
}

/// Edmonds-Karp residual network, integer capacities. Returns flow and positive
/// net flow, from which actual path witnesses can be decomposed independently.
fn max_flow(mut residual: Vec<Vec<u128>>, s: usize, t: usize) -> (u128, Vec<Vec<u128>>) {
    let original = residual.clone();
    let n = residual.len();
    let mut value = 0;
    loop {
        let mut parent = vec![usize::MAX; n];
        parent[s] = s;
        let mut q = VecDeque::from([s]);
        while let Some(u) = q.pop_front() {
            for v in 0..n {
                if parent[v] == usize::MAX && residual[u][v] > 0 {
                    parent[v] = u;
                    q.push_back(v);
                }
            }
        }
        if parent[t] == usize::MAX {
            break;
        }
        let mut delta = u128::MAX;
        let mut v = t;
        while v != s {
            let u = parent[v];
            delta = delta.min(residual[u][v]);
            v = u;
        }
        v = t;
        while v != s {
            let u = parent[v];
            residual[u][v] -= delta;
            residual[v][u] += delta;
            v = u;
        }
        value += delta;
    }
    let net = (0..n)
        .map(|u| {
            (0..n)
                .map(|v| original[u][v].saturating_sub(residual[u][v]))
                .collect()
        })
        .collect();
    (value, net)
}
fn paths(mut net: Vec<Vec<u128>>, s: usize, t: usize, split: bool, ids: &[Id]) -> Vec<Vec<Id>> {
    let mut result = vec![];
    loop {
        let mut parent = vec![usize::MAX; net.len()];
        parent[s] = s;
        let mut q = VecDeque::from([s]);
        while let Some(u) = q.pop_front() {
            for v in 0..net.len() {
                if parent[v] == usize::MAX && net[u][v] > 0 {
                    parent[v] = u;
                    q.push_back(v);
                }
            }
        }
        if parent[t] == usize::MAX {
            break;
        }
        let mut route = vec![t];
        let mut v = t;
        while v != s {
            let u = parent[v];
            net[u][v] -= 1;
            route.push(u);
            v = u;
        }
        route.reverse();
        let mut route: Vec<_> = route
            .into_iter()
            .map(|i| ids[if split { i / 2 } else { i }])
            .collect();
        route.dedup();
        result.push(route);
    }
    result
}
fn capacities(g: &Active, weighted: bool) -> Vec<Vec<u128>> {
    let mut c = vec![vec![0; g.ids.len()]; g.ids.len()];
    for (a, b, e) in &g.edges {
        let cap = if weighted { e.capacity as u128 } else { 1 };
        c[*a][*b] = cap;
        c[*b][*a] = cap;
    }
    c
}
fn diversity(g: &Active, a: usize, b: usize, witnesses: bool) -> PairDiversity {
    let n = g.ids.len();
    let (edge, net) = max_flow(capacities(g, false), a, b);
    let edge_paths = if witnesses {
        paths(net, a, b, false, &g.ids)
    } else {
        vec![]
    };
    let mut cap = vec![vec![0; 2 * n]; 2 * n];
    for u in 0..n {
        cap[2 * u][2 * u + 1] = if u == a || u == b { n as u128 } else { 1 };
    }
    for &(u, v, _) in &g.edges {
        cap[2 * u + 1][2 * v] = 1;
        cap[2 * v + 1][2 * u] = 1;
    }
    let (vertex, net) = max_flow(cap, 2 * a + 1, 2 * b);
    PairDiversity {
        a: g.ids[a],
        b: g.ids[b],
        edge_disjoint: edge as usize,
        vertex_disjoint: vertex as usize,
        edge_paths,
        vertex_paths: if witnesses {
            paths(net, 2 * a + 1, 2 * b, true, &g.ids)
        } else {
            vec![]
        },
    }
}
fn subset_scores(g: &Active, budget: usize) -> (Score<Rational>, Score<Rational>) {
    let n = g.ids.len();
    if n < 2 {
        return (
            Score::Unavailable("fewer than two active nodes".into()),
            Score::Unavailable("fewer than two active nodes".into()),
        );
    }
    if !g.connected() {
        return (
            Score::Exact(Rational::new(0, 1)),
            Score::Exact(Rational::new(0, 1)),
        );
    }
    if n > budget || n >= usize::BITS as usize {
        return (
            Score::Unavailable("subset budget exceeded".into()),
            Score::Unavailable("subset budget exceeded".into()),
        );
    }
    let mut expansion = Rational::new(u64::MAX as u128, 1);
    let mut conductance = expansion;
    for mask in 1usize..(1usize << n) - 1 {
        let size = mask.count_ones() as usize;
        if size > n / 2 {
            continue;
        }
        let cut = g
            .edges
            .iter()
            .filter(|(a, b, _)| ((mask >> a) ^ (mask >> b)) & 1 != 0)
            .count();
        let volume: usize = g
            .adjacency
            .iter()
            .enumerate()
            .filter(|(u, _)| (mask >> u) & 1 != 0)
            .map(|(_, adj)| adj.len())
            .sum();
        let e = Rational::new(cut as u128, size as u128);
        if e.less(expansion) {
            expansion = e;
        }
        let c = Rational::new(cut as u128, volume.min(2 * g.edges.len() - volume) as u128);
        if c.less(conductance) {
            conductance = c;
        }
    }
    (Score::Exact(expansion), Score::Exact(conductance))
}
type Betweenness = (BTreeMap<Id, Rational>, BTreeMap<Id, Rational>);
fn betweenness(g: &Active, dist: &[Vec<Option<usize>>]) -> Option<Betweenness> {
    let n = g.ids.len();
    let mut counts = vec![vec![0u128; n]; n];
    for s in 0..n {
        counts[s][s] = 1;
        let mut order: Vec<_> = (0..n).collect();
        order.sort_by_key(|&u| dist[s][u].unwrap_or(usize::MAX));
        for u in order {
            for &(v, _) in &g.adjacency[u] {
                if dist[s][u].and_then(|d| d.checked_add(1)) == dist[s][v] && dist[s][u].is_some() {
                    counts[s][v] = counts[s][v].checked_add(counts[s][u])?;
                }
            }
        }
    }
    let mut nodes: BTreeMap<_, _> = g.ids.iter().map(|&id| (id, Rational::new(0, 1))).collect();
    let mut edges: BTreeMap<_, _> = g
        .edges
        .iter()
        .map(|(_, _, e)| (e.id, Rational::new(0, 1)))
        .collect();
    for s in 0..n {
        for t in s + 1..n {
            if let Some(d) = dist[s][t] {
                for u in 0..n {
                    if u != s
                        && u != t
                        && dist[s][u].zip(dist[u][t]).is_some_and(|(a, b)| a + b == d)
                    {
                        let value =
                            Rational::new(counts[s][u].checked_mul(counts[u][t])?, counts[s][t]);
                        nodes.insert(g.ids[u], nodes[&g.ids[u]].checked_add(value)?);
                    }
                }
                for &(u, v, ref e) in &g.edges {
                    for (a, b) in [(u, v), (v, u)] {
                        if dist[s][a]
                            .zip(dist[b][t])
                            .is_some_and(|(x, y)| x + 1 + y == d)
                        {
                            let value = Rational::new(
                                counts[s][a].checked_mul(counts[b][t])?,
                                counts[s][t],
                            );
                            edges.insert(e.id, edges[&e.id].checked_add(value)?);
                        }
                    }
                }
            }
        }
    }
    Some((nodes, edges))
}
// Jacobi rotations update symmetric matrix cells by their mathematical indices.
#[allow(clippy::needless_range_loop)]
fn spectrum(g: &Active, max_n: usize) -> Result<Spectrum, String> {
    let n = g.ids.len();
    if n < 2 {
        return Err("fewer than two active nodes".into());
    }
    if n > max_n {
        return Err("spectral budget exceeded".into());
    }
    let mut a = vec![vec![0.0; n]; n];
    for u in 0..n {
        if !g.adjacency[u].is_empty() {
            a[u][u] = 1.0;
        }
        for &(v, _) in &g.adjacency[u] {
            a[u][v] = -1.0 / ((g.adjacency[u].len() * g.adjacency[v].len()) as f64).sqrt();
        }
    }
    let tolerance = 1e-12;
    let mut residual = f64::INFINITY;
    for _ in 0..100 * n * n {
        let (mut p, mut q) = (0, 1);
        residual = 0.0;
        for i in 0..n {
            for j in i + 1..n {
                if a[i][j].abs() > residual {
                    residual = a[i][j].abs();
                    p = i;
                    q = j;
                }
            }
        }
        if residual <= tolerance {
            break;
        }
        let theta = 0.5 * (2.0 * a[p][q]).atan2(a[q][q] - a[p][p]);
        let (s, c) = theta.sin_cos();
        let (pp, qq, pq) = (a[p][p], a[q][q], a[p][q]);
        for k in 0..n {
            if k != p && k != q {
                let (kp, kq) = (a[k][p], a[k][q]);
                a[k][p] = c * kp - s * kq;
                a[p][k] = a[k][p];
                a[k][q] = s * kp + c * kq;
                a[q][k] = a[k][q];
            }
        }
        a[p][p] = c * c * pp - 2.0 * s * c * pq + s * s * qq;
        a[q][q] = s * s * pp + 2.0 * s * c * pq + c * c * qq;
        a[p][q] = 0.0;
        a[q][p] = 0.0;
    }
    if residual > tolerance {
        return Err("Jacobi eigensolver did not converge".into());
    }
    let mut values: Vec<_> = (0..n).map(|u| a[u][u]).collect();
    values.sort_by(f64::total_cmp);
    Ok(Spectrum {
        normalized_laplacian_lambda2: values[1].max(0.0),
        tolerance,
        max_off_diagonal: residual,
    })
}
pub fn score(graph: &Network, budget: &Budget) -> Result<Scores, String> {
    let mut graph = graph.clone();
    graph.normalize()?;
    let g = graph.active();
    let n = g.ids.len();
    let m = g.edges.len();
    let dist: Vec<_> = (0..n).map(|s| g.distances(s)).collect();
    let mut components = vec![];
    let mut component_diameters = vec![];
    let mut seen = BTreeSet::new();
    for s in 0..n {
        if seen.contains(&s) {
            continue;
        }
        let component: Vec<_> = (0..n).filter(|&u| dist[s][u].is_some()).collect();
        component_diameters.push(
            component
                .iter()
                .flat_map(|&u| dist[u].iter().flatten())
                .copied()
                .max()
                .unwrap_or(0),
        );
        seen.extend(component.iter().copied());
        components.push(component.iter().map(|&u| g.ids[u]).collect());
    }
    let connected = n > 0 && components.len() == 1;
    let mut histogram = BTreeMap::new();
    for (s, row) in dist.iter().enumerate() {
        for d in row.iter().skip(s + 1).flatten() {
            *histogram.entry(*d).or_insert(0usize) += 1;
        }
    }
    let reachable_pairs = histogram.values().sum();
    let unreachable_pairs = n * n.saturating_sub(1) / 2 - reachable_pairs;
    let mut degrees = BTreeMap::new();
    for adj in &g.adjacency {
        *degrees.entry(adj.len()).or_insert(0) += 1;
    }
    let pair_diversity = if n > budget.pairwise_max_n {
        Score::Unavailable("pairwise max-flow budget exceeded".into())
    } else {
        let mut pairs = vec![];
        for a in 0..n {
            for b in a + 1..n {
                pairs.push(diversity(&g, a, b, budget.witnesses));
            }
        }
        Score::Exact(pairs)
    };
    let (edge_connectivity, vertex_connectivity, minimum_capacity_cut) = if n < 2 {
        (
            Score::Unavailable("fewer than two active nodes".into()),
            Score::Unavailable("fewer than two active nodes".into()),
            Score::Unavailable("fewer than two active nodes".into()),
        )
    } else if !connected {
        (Score::Exact(0), Score::Exact(0), Score::Exact(0))
    } else if let Score::Exact(pairs) = &pair_diversity {
        let cap = capacities(&g, true);
        let minimum = (1..n).map(|t| max_flow(cap.clone(), 0, t).0).min().unwrap();
        (
            Score::Exact(pairs.iter().map(|p| p.edge_disjoint).min().unwrap()),
            Score::Exact(pairs.iter().map(|p| p.vertex_disjoint).min().unwrap()),
            Score::Exact(minimum),
        )
    } else {
        (
            Score::Unavailable("pairwise budget exceeded".into()),
            Score::Unavailable("pairwise budget exceeded".into()),
            Score::Unavailable("max-flow budget exceeded".into()),
        )
    };
    let (edge_expansion, conductance) = subset_scores(&g, budget.subsets_max_n);
    let (node_betweenness, edge_betweenness) = if n > budget.pairwise_max_n {
        (
            Score::Unavailable("betweenness budget exceeded".into()),
            Score::Unavailable("betweenness budget exceeded".into()),
        )
    } else if let Some((nodes, edges)) = betweenness(&g, &dist) {
        (Score::Exact(nodes), Score::Exact(edges))
    } else {
        (
            Score::Unavailable("exact rational arithmetic overflow".into()),
            Score::Unavailable("exact rational arithmetic overflow".into()),
        )
    };
    let minimum_vertex_cut_witness =
        vertex_cut_witness(&g, &vertex_connectivity, budget.subsets_max_n);
    let cut_available = n >= 2 && n <= budget.pairwise_max_n;
    Ok(Scores {
        minimum_edge_cut_witness: if cut_available {
            Score::Exact(cut_witness(&g, false))
        } else {
            Score::Unavailable("max-flow budget or fewer than two nodes".into())
        },
        minimum_capacity_cut_witness: if cut_available {
            Score::Exact(cut_witness(&g, true))
        } else {
            Score::Unavailable("max-flow budget or fewer than two nodes".into())
        },
        minimum_vertex_cut_witness,
        n,
        m,
        degrees,
        density: if n < 2 {
            Score::Unavailable("fewer than two active nodes".into())
        } else {
            Score::Exact(Rational::new((2 * m) as u128, (n * (n - 1)) as u128))
        },
        connected,
        diameter: if connected {
            Score::Exact(component_diameters[0])
        } else {
            Score::Unavailable("disconnected or empty graph".into())
        },
        components,
        component_diameters,
        mean_finite_distance: if reachable_pairs == 0 {
            Score::Unavailable("no reachable distinct pairs".into())
        } else {
            Score::Exact(Rational::new(
                histogram.iter().map(|(d, c)| (d * c) as u128).sum(),
                reachable_pairs as u128,
            ))
        },
        distance_histogram: histogram,
        reachable_pairs,
        unreachable_pairs,
        edge_connectivity,
        vertex_connectivity,
        minimum_capacity_cut,
        pair_diversity,
        edge_expansion,
        conductance,
        node_betweenness,
        edge_betweenness,
        spectrum: spectrum(&g, budget.spectral_max_n),
    })
}
