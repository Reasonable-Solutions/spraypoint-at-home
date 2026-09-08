//! Versioned nonuniform, degree-preserving structural interventions.
use crate::*;

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct ControlledFixture {
    pub family: String,
    pub generator_version: u32,
    pub seed: u64,
    pub n: Id,
    pub degree: Id,
    pub proposals: usize,
    pub accepted: usize,
    pub graph: Result<Network, String>,
}

fn edge(a: Id, b: Id) -> (Id, Id) {
    (a.min(b), a.max(b))
}
fn draw(state: &mut u64, count: usize) -> usize {
    *state = mix(*state);
    (*state % count as u64) as usize
}
fn replace(n: Id, edges: &mut BTreeSet<(Id, Id)>, old: [(Id, Id); 2], new: [(Id, Id); 2]) -> bool {
    if old[0] == old[1]
        || new[0] == new[1]
        || new.iter().any(|&(a, b)| a == b || edges.contains(&(a, b)))
    {
        return false;
    }
    for e in old {
        edges.remove(&e);
    }
    for e in new {
        edges.insert(e);
    }
    let connected = Network::from_edges(n, &edges.iter().copied().collect::<Vec<_>>())
        .expect("simple edge replacement")
        .active()
        .connected();
    if !connected {
        for e in new {
            edges.remove(&e);
        }
        for e in old {
            edges.insert(e);
        }
    }
    connected
}

/// Short and long are prefixes of one proposal stream. Modular treatments
/// share the same two halves and monotonically add two crossing edges per swap.
/// Invalid modular cells remain explicit rather than changing size or degree.
pub fn controlled_graphs(n: Id, degree: Id, seed: u64) -> Result<Vec<ControlledFixture>, String> {
    if !(4..=256).contains(&n) || degree < 2 || degree >= n || !(n * degree).is_multiple_of(2) {
        return Err("controlled v1 requires 4<=n<=256, 2<=d<n and even n*d".into());
    }
    let make = |family: &str, proposals, accepted, graph| ControlledFixture {
        family: family.into(),
        generator_version: 1,
        seed,
        n,
        degree,
        proposals,
        accepted,
        graph,
    };
    let mut edges = BTreeSet::new();
    for a in 0..n {
        for k in 1..=degree / 2 {
            edges.insert(edge(a, (a + k) % n));
        }
        if degree % 2 == 1 {
            edges.insert(edge(a, (a + n / 2) % n));
        }
    }
    let m = edges.len();
    let mut state = mix(seed ^ 0x5357495443485631);
    let mut accepted = 0;
    let mut result = vec![];
    for proposal in 1..=8 * m {
        let list: Vec<_> = edges.iter().copied().collect();
        let a = list[draw(&mut state, m)];
        let b = list[draw(&mut state, m)];
        let (c, d) = if draw(&mut state, 2) == 0 {
            b
        } else {
            (b.1, b.0)
        };
        accepted += usize::from(replace(n, &mut edges, [a, b], [edge(a.0, c), edge(a.1, d)]));
        if proposal == m / 4 || proposal == 8 * m {
            result.push(make(
                if proposal == m / 4 {
                    "short-switch"
                } else {
                    "long-switch"
                },
                proposal,
                accepted,
                Network::from_edges(n, &edges.iter().copied().collect::<Vec<_>>()),
            ));
        }
    }
    let modular = || -> Result<Vec<ControlledFixture>, String> {
        if !n.is_multiple_of(2) || degree >= n / 2 || !((n / 2) * degree).is_multiple_of(2) {
            return Err("infeasible equal regular halves".into());
        }
        let half = n / 2;
        let left = regular(half, degree, mix(seed ^ 0x4c454654))?;
        let right = regular(half, degree, mix(seed ^ 0x5249474854))?;
        let mut edges: BTreeSet<_> = left
            .edges
            .iter()
            .map(|e| edge(e.a, e.b))
            .chain(right.edges.iter().map(|e| edge(e.a + half, e.b + half)))
            .collect();
        let target = 2.max(2 * (n * degree).div_ceil(32)) as usize;
        let mut state = mix(seed ^ 0x4d4f44554c415231);
        let (mut crossing, mut result) = (0, vec![]);
        for proposal in 1..=1000 * m {
            let l: Vec<_> = edges.iter().copied().filter(|e| e.1 < half).collect();
            let r: Vec<_> = edges.iter().copied().filter(|e| e.0 >= half).collect();
            if l.is_empty() || r.is_empty() {
                break;
            }
            let a = l[draw(&mut state, l.len())];
            let b = r[draw(&mut state, r.len())];
            let (c, d) = if draw(&mut state, 2) == 0 {
                b
            } else {
                (b.1, b.0)
            };
            if !replace(n, &mut edges, [a, b], [edge(a.0, c), edge(a.1, d)]) {
                continue;
            }
            crossing += 2;
            for (family, count) in [("weakly-modular", 2), ("moderately-modular", target)] {
                if crossing == count {
                    result.push(make(
                        family,
                        proposal,
                        crossing / 2,
                        Network::from_edges(n, &edges.iter().copied().collect::<Vec<_>>()),
                    ));
                }
            }
            if crossing == target {
                return Ok(result);
            }
        }
        // Preserve a successful weak treatment when the moderate budget exhausts.
        if result.is_empty() {
            return Err("modular v1 proposal budget exhausted".into());
        }
        result.push(make(
            "moderately-modular",
            1000 * m,
            crossing / 2,
            Err("modular v1 proposal budget exhausted".into()),
        ));
        Ok(result)
    };
    match modular() {
        Ok(rows) => result.extend(rows),
        Err(e) => {
            for family in ["weakly-modular", "moderately-modular"] {
                result.push(make(family, 0, 0, Err(e.clone())));
            }
        }
    }
    Ok(result)
}
