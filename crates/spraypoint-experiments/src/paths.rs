use serde::{Deserialize, Serialize};
use spraypoint_core::*;
use spraypoint_graph::{Rational, Score};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct PathMetrics {
    pub complete: bool,
    pub path_count: usize,
    pub first_hops: usize,
    pub hop_histogram: BTreeMap<usize, usize>,
    pub mean_stretch: Score<Rational>,
    pub max_edge_disjoint: Score<usize>,
    pub disjoint_lower_bound: usize,
    pub mean_edge_jaccard: Score<Rational>,
}
impl PathMetrics {
    pub fn unreachable() -> Self {
        Self {
            complete: true,
            path_count: 0,
            first_hops: 0,
            hop_histogram: BTreeMap::new(),
            mean_stretch: Score::Unavailable("physical unreachability".into()),
            max_edge_disjoint: Score::Exact(0),
            disjoint_lower_bound: 0,
            mean_edge_jaccard: Score::Unavailable("no paths".into()),
        }
    }
}
struct Enumerator<'a> {
    state: &'a ForwardingState,
    dst: Id,
    budget: usize,
    paths: Vec<Vec<Id>>,
    seen: BTreeSet<(Id, Context)>,
    complete: bool,
}
impl Enumerator<'_> {
    fn visit(&mut self, router: Id, context: Context, path: &mut Vec<Id>) -> Result<(), String> {
        if !self.seen.insert((router, context)) {
            return Err("loop in installed allowed paths".into());
        }
        let fib = self
            .state
            .routers
            .get(&router)
            .ok_or("absent router in allowed path")?;
        let entry = fib
            .table(context)
            .get(&self.dst)
            .ok_or("absent destination in allowed path")?;
        match entry.action {
            Action::Deliver { host, .. } => {
                if host != self.dst {
                    return Err("wrong delivery".into());
                }
                if self.paths.len() == self.budget {
                    self.complete = false;
                } else {
                    self.paths.push(path.clone());
                }
            }
            Action::Unreachable => {
                return Err("physically reachable pair has unreachable allowed action".into())
            }
            Action::Group { id } => {
                let group = fib.groups.get(&id).ok_or("absent group")?;
                for hop in group.iter() {
                    if !self.complete {
                        break;
                    }
                    path.push(hop.link);
                    self.visit(hop.neighbor, Context::Pointing, path)?;
                    path.pop();
                }
            }
        }
        self.seen.remove(&(router, context));
        Ok(())
    }
}
fn packing(sets: &[BTreeSet<Id>], budget: usize) -> (usize, bool) {
    let mut stack = vec![(0, BTreeSet::new(), 0)];
    let mut visited = 0;
    let mut best = 0;
    while let Some((index, used, count)) = stack.pop() {
        best = best.max(count);
        if index == sets.len() || count + sets.len() - index <= best {
            continue;
        }
        if visited >= budget {
            return (best, false);
        }
        visited += 1;
        let include = used.is_disjoint(&sets[index]);
        if include {
            let mut next = used.clone();
            next.extend(&sets[index]);
            stack.push((index + 1, used, count));
            stack.push((index + 1, next, count + 1));
        } else {
            stack.push((index + 1, used, count));
        }
    }
    (best, true)
}
pub fn allowed_paths(
    state: &ForwardingState,
    src: Id,
    dst: Id,
    shortest: usize,
    path_budget: usize,
    packing_budget: usize,
) -> Result<PathMetrics, String> {
    let mut walker = Enumerator {
        state,
        dst,
        budget: path_budget,
        paths: vec![],
        seen: BTreeSet::new(),
        complete: true,
    };
    walker.visit(src, Context::Spray, &mut vec![])?;
    let paths = walker.paths;
    let complete = walker.complete;
    let count = paths.len();
    let mut histogram = BTreeMap::new();
    let mut first = BTreeSet::new();
    for path in &paths {
        if path.len() < shortest {
            return Err("stretch below one".into());
        }
        *histogram.entry(path.len()).or_insert(0) += 1;
        if let Some(link) = path.first() {
            first.insert(*link);
        }
    }
    let sets: Vec<BTreeSet<Id>> = paths.iter().map(|p| p.iter().copied().collect()).collect();
    let unique: Vec<_> = sets
        .iter()
        .cloned()
        .collect::<BTreeSet<_>>()
        .into_iter()
        .collect();
    let (lower, packed) = packing(&unique, packing_budget);
    let jaccard = if !complete || count.saturating_mul(count) > packing_budget {
        Score::Unavailable("path or overlap budget exceeded".into())
    } else if count < 2 {
        Score::Unavailable("fewer than two paths".into())
    } else {
        let sum = (|| {
            let mut sum = Rational::new(0, 1);
            for a in 0..count {
                for b in a + 1..count {
                    let union = sets[a].union(&sets[b]).count();
                    if union > 0 {
                        sum = sum.checked_add(Rational::new(
                            sets[a].intersection(&sets[b]).count() as u128,
                            union as u128,
                        ))?;
                    }
                }
            }
            Some(Rational::new(
                sum.numerator,
                sum.denominator
                    .checked_mul((count * (count - 1) / 2) as u128)?,
            ))
        })();
        match sum {
            Some(value) => Score::Exact(value),
            None => Score::Unavailable("exact overlap arithmetic overflow".into()),
        }
    };
    Ok(PathMetrics {
        complete,
        path_count: count,
        first_hops: first.len(),
        hop_histogram: histogram,
        mean_stretch: if !complete || count == 0 || shortest == 0 {
            Score::Unavailable("incomplete paths or zero-hop denominator".into())
        } else {
            Score::Exact(Rational::new(
                paths.iter().map(|p| p.len() as u128).sum(),
                (count * shortest) as u128,
            ))
        },
        max_edge_disjoint: if complete && packed {
            Score::Exact(lower)
        } else {
            Score::Unavailable("path or packing budget exceeded; see lower bound".into())
        },
        disjoint_lower_bound: lower,
        mean_edge_jaccard: jaccard,
    })
}
