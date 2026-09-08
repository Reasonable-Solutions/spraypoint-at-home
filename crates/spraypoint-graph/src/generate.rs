use crate::*;

/// Deterministic named families. `n` and `degree` meanings are family-specific
/// and recorded verbatim: grid=(rows,columns), clos=(leaves,spines), fat-tree n=k.
pub fn generate(family: &str, n: u32, degree: u32, seed: u64) -> Result<Fixture, String> {
    if n == 0 || n > 10000 {
        return Err("require 1..=10000 nodes/family size".into());
    }
    let mut size = n;
    let mut edges = BTreeSet::new();
    let mut add = |a: Id, b: Id| {
        edges.insert((a.min(b), a.max(b)));
    };
    match family {
        "path" | "two-router" => {
            if family == "two-router" && n != 2 {
                return Err("two-router requires n=2".into());
            }
            for i in 1..n {
                add(i - 1, i);
            }
        }
        "ring" => {
            if n < 3 {
                return Err("ring requires n>=3".into());
            }
            for i in 0..n {
                add(i, (i + 1) % n);
            }
        }
        "complete" => {
            for a in 0..n {
                for b in a + 1..n {
                    add(a, b);
                }
            }
        }
        "star" => {
            for i in 1..n {
                add(0, i);
            }
        }
        "routing-diamond" | "diamond-k4-minus-edge" => {
            if n != 4 {
                return Err("diamond requires n=4".into());
            }
            for (a, b) in [(0, 1), (0, 2), (1, 3), (2, 3)] {
                add(a, b);
            }
            if family == "diamond-k4-minus-edge" {
                add(1, 2);
            }
        }
        "grid" => {
            if degree == 0 {
                return Err("grid requires nonzero columns".into());
            }
            size = n
                .checked_mul(degree)
                .filter(|s| *s <= 10000)
                .ok_or("grid size limit")?;
            for r in 0..n {
                for c in 0..degree {
                    let a = r * degree + c;
                    if c + 1 < degree {
                        add(a, a + 1);
                    }
                    if r + 1 < n {
                        add(a, a + degree);
                    }
                }
            }
        }
        "clos" => {
            if degree == 0 {
                return Err("clos requires nonzero spine count".into());
            }
            size = n
                .checked_add(degree)
                .filter(|s| *s <= 10000)
                .ok_or("clos size limit")?;
            for a in 0..n {
                for b in n..size {
                    add(a, b);
                }
            }
        }
        "fat-tree" => {
            if n < 2 || !n.is_multiple_of(2) {
                return Err("fat-tree requires even k>=2".into());
            }
            size = n
                .checked_mul(n)
                .and_then(|v| v.checked_mul(5))
                .map(|v| v / 4)
                .filter(|s| *s <= 10000)
                .ok_or("fat-tree size limit")?;
            let half = n / 2;
            let core = half * half;
            for pod in 0..n {
                for a in 0..half {
                    for b in 0..half {
                        add(core + pod * n + a, core + pod * n + half + b);
                        add(core + pod * n + half + a, a * half + b);
                    }
                }
            }
        }
        "bottleneck" => {
            if n < 4 {
                return Err("bottleneck requires n>=4".into());
            }
            let mid = n / 2;
            for a in 0..n {
                for b in a + 1..n {
                    if (a < mid) == (b < mid) {
                        add(a, b);
                    }
                }
            }
            add(mid - 1, mid);
        }
        "cube" => {
            if n != 8 {
                return Err("cube requires n=8".into());
            }
            for a in 0..8 {
                for bit in [1, 2, 4] {
                    add(a, a ^ bit);
                }
            }
        }
        "petersen" => {
            if n != 10 {
                return Err("Petersen requires n=10".into());
            }
            for a in 0..5 {
                add(a, (a + 1) % 5);
                add(a, a + 5);
                add(a + 5, (a + 2) % 5 + 5);
            }
        }
        "connected-random" => {
            if degree >= n && n > 1 {
                return Err("random target degree must be below n".into());
            }
            let mut state = seed;
            for a in 1..n {
                state = mix(state);
                add(a, (state % a as u64) as Id);
            }
            let target = ((n as usize * degree as usize) / 2).max(n.saturating_sub(1) as usize);
            let mut candidates = vec![];
            for a in 0..n {
                for b in a + 1..n {
                    candidates.push((mix(seed ^ ((a as u64) << 32) ^ b as u64), a, b));
                }
            }
            candidates.sort();
            for (_, a, b) in candidates {
                if edges.len() >= target {
                    break;
                }
                edges.insert((a, b));
            }
        }
        "bridged-regular" => {
            if !n.is_multiple_of(2) || n < 6 {
                return Err("bridged-regular requires even n>=6".into());
            }
            // Version 1: equal halves at seed and seed+1 (wrapping), joined
            // at local node zero. Half degrees are preserved except at bridge endpoints.
            let half = n / 2;
            let left = regular(half, degree, seed)?;
            let right = regular(half, degree, seed.wrapping_add(1))?;
            let mut pairs: Vec<_> = left.edges.iter().map(|e| (e.a, e.b)).collect();
            pairs.extend(right.edges.iter().map(|e| (e.a + half, e.b + half)));
            pairs.push((0, half));
            return Ok(Fixture {
                generator: family.into(),
                generator_version: 1,
                seed,
                parameters: BTreeMap::from([
                    ("n".into(), n as u64),
                    ("degree".into(), degree as u64),
                ]),
                graph: Network::from_edges(n, &pairs)?,
            });
        }
        "regular" => {
            return Ok(Fixture {
                generator: family.into(),
                generator_version: 1,
                seed,
                parameters: BTreeMap::from([
                    ("n".into(), n as u64),
                    ("degree".into(), degree as u64),
                ]),
                graph: regular(n, degree, seed)?,
            });
        }
        _ => return Err(format!("unknown family {family}")),
    }
    Ok(Fixture {
        generator: family.into(),
        generator_version: 1,
        seed,
        parameters: BTreeMap::from([("n".into(), n as u64), ("degree".into(), degree as u64)]),
        graph: Network::from_edges(size, &edges.into_iter().collect::<Vec<_>>())?,
    })
}

/// Frozen generator shared with the original simulator: circulant + seeded
/// degree-preserving switches, rejection on disconnection. NOT uniform sampling.
pub fn regular(n: Id, d: Id, seed: u64) -> Result<Network, String> {
    if !(2..=10000).contains(&n) || d < 2 || d >= n || !(n as u64 * d as u64).is_multiple_of(2) {
        return Err("require 2<=routers<=10000, 2<=degree<routers, and even routers*degree".into());
    }
    let edge = |a: Id, b: Id| (a.min(b), a.max(b));
    let mut base = BTreeSet::new();
    for a in 0..n {
        for k in 1..=d / 2 {
            base.insert(edge(a, (a + k) % n));
        }
        if d % 2 == 1 {
            base.insert(edge(a, (a + n / 2) % n));
        }
    }
    for attempt in 0..16 {
        let mut edges: Vec<_> = base.iter().copied().collect();
        let mut set = base.clone();
        let mut rng = [0x47454e, attempt]
            .iter()
            .fold(seed, |x, v| mix(x ^ (v + 1)));
        for _ in 0..edges.len() * 8 {
            rng = mix(rng);
            let i = (rng % edges.len() as u64) as usize;
            rng = mix(rng);
            let j = (rng % edges.len() as u64) as usize;
            if i == j {
                continue;
            }
            let (a, b) = edges[i];
            let (mut c, mut e) = edges[j];
            rng = mix(rng);
            if rng & 1 == 1 {
                std::mem::swap(&mut c, &mut e);
            }
            let x = edge(a, c);
            let y = edge(b, e);
            if a == c || b == e || x == y || set.contains(&x) || set.contains(&y) {
                continue;
            }
            set.remove(&edges[i]);
            set.remove(&edges[j]);
            set.insert(x);
            set.insert(y);
            edges[i] = x;
            edges[j] = y;
        }
        let graph = Network::from_edges(n, &set.into_iter().collect::<Vec<_>>())?;
        if graph.active().connected() {
            return Ok(graph);
        }
    }
    Err("connected regular graph generation exhausted deterministic attempts".into())
}

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct Filter {
    pub n: Option<usize>,
    pub m: Option<usize>,
    pub min_degree: Option<usize>,
    pub max_degree: Option<usize>,
    pub regular: Option<bool>,
    pub connected: Option<bool>,
    pub family: Option<String>,
}
impl Filter {
    pub fn matches(&self, fixture: &Fixture) -> bool {
        let g = fixture.graph.active();
        let degrees: Vec<_> = g.adjacency.iter().map(Vec::len).collect();
        self.n.is_none_or(|v| v == g.ids.len())
            && self.m.is_none_or(|v| v == g.edges.len())
            && self
                .min_degree
                .is_none_or(|v| degrees.iter().all(|d| *d >= v))
            && self
                .max_degree
                .is_none_or(|v| degrees.iter().all(|d| *d <= v))
            && self
                .regular
                .is_none_or(|v| v == degrees.windows(2).all(|d| d[0] == d[1]))
            && self.connected.is_none_or(|v| v == g.connected())
            && self.family.as_ref().is_none_or(|v| *v == fixture.generator)
    }
}
