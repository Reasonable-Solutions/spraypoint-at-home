//! Marginal traversal-count moments under independent weighted FIB choices.
use super::*;

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct EdgeMoment {
    pub link: core::Id,
    pub from: core::Id,
    pub to: core::Id,
    pub capacity: u64,
    pub mean: f64,
    pub variance: f64,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct RoutingVariance {
    pub model: String,
    pub peak_link: core::Id,
    pub peak_from: core::Id,
    pub peak_to: core::Id,
    pub peak_expected_utilization: f64,
    pub peak_variance: f64,
    pub peak_cv: f64,
    pub sum_edge_variances: f64,
    /// Sum over nonpeak edges with positive variance of V/(V + gap^2).
    /// A marginal competition score, NOT probability the actual peak moves.
    pub competition_score: f64,
    pub near_peak_90_edges: usize,
    /// max_e(mean_e + sd_e)/max_e(mean_e) - 1; not a confidence bound.
    pub one_sigma_envelope_uplift: f64,
}

impl Ensemble<'_> {
    fn moments(
        &mut self,
        key: State,
        visiting: &mut BTreeSet<State>,
    ) -> Result<BTreeMap<Edge, (f64, f64)>, String> {
        if let Some(m) = self.moments.get(&key) {
            return Ok(m.clone());
        }
        if !visiting.insert(key) {
            return Err("loop in traversal moments".into());
        }
        let (router, context, dst) = key;
        let fib = self.state.routers.get(&router).ok_or("missing router")?;
        let entry = fib.table(context).get(&dst).ok_or("missing destination")?;
        let mut result: BTreeMap<Edge, (f64, f64)> = BTreeMap::new();
        match entry.action {
            core::Action::Deliver { host, .. } if host == dst => {}
            core::Action::Group { id } => {
                let hops = fib.groups.get(&id).ok_or("missing group")?.clone();
                let total = hops
                    .iter()
                    .try_fold(0u64, |a, h| a.checked_add(h.weight as u64))
                    .filter(|t| *t > 0)
                    .ok_or("invalid weight total")?;
                for hop in hops.iter() {
                    let edge = (hop.link, router, hop.neighbor);
                    if !self.capacities.contains_key(&edge) {
                        return Err("invalid moment edge".into());
                    }
                    let probability = hop.weight as f64 / total as f64;
                    let mut tail =
                        self.moments((hop.neighbor, core::Context::Pointing, dst), visiting)?;
                    // For this branch N_e = 1 + tail_e, including repeated edges.
                    let m = tail.entry(edge).or_default();
                    m.1 += 2.0 * m.0 + 1.0;
                    m.0 += 1.0;
                    for (edge, (mean, second)) in tail {
                        let r = result.entry(edge).or_default();
                        r.0 += probability * mean;
                        r.1 += probability * second;
                    }
                }
            }
            _ => return Err("moment path does not deliver".into()),
        }
        visiting.remove(&key);
        self.moments.insert(key, result.clone());
        Ok(result)
    }

    /// Sorted directed edges, including unused directions; utilization moments.
    pub fn edge_moments(&mut self, case: &Case) -> Result<Vec<EdgeMoment>, String> {
        let mut pairs: BTreeMap<(u32, u32), (f64, f64)> = BTreeMap::new();
        for f in &case.flows {
            let d = f.demand as f64 * case.demand_scale.value();
            if !d.is_finite() || d <= 0.0 || f.src == f.dst {
                return Err("variance requires positive finite non-self flows".into());
            }
            let p = pairs.entry((f.src, f.dst)).or_default();
            p.0 += d;
            p.1 += d * d;
        }
        let mut edges: BTreeMap<Edge, (f64, f64)> =
            self.capacities.keys().map(|e| (*e, (0.0, 0.0))).collect();
        for ((src, dst), (demand, squares)) in pairs {
            for (edge, (mean, second)) in
                self.moments((src, core::Context::Spray, dst), &mut BTreeSet::new())?
            {
                let var = second - mean * mean;
                if var < -1e-10 * second.max(1.0) {
                    return Err("negative traversal variance".into());
                }
                // Cancellation noise at deterministic edges must not become
                // unit competition at a tied peak. Relative FP tolerance only.
                let var = if var.abs() <= 64.0 * f64::EPSILON * second.abs() {
                    0.0
                } else {
                    var.max(0.0)
                };
                let capacity = self.capacities[&edge] as f64;
                let e = edges.entry(edge).or_default();
                e.0 += demand * mean / capacity;
                e.1 += squares / capacity.powi(2) * var;
            }
        }
        edges
            .into_iter()
            .map(|((link, from, to), (mean, variance))| {
                if !mean.is_finite() || !variance.is_finite() {
                    return Err("nonfinite edge moments".into());
                }
                Ok(EdgeMoment {
                    link,
                    from,
                    to,
                    capacity: self.capacities[&(link, from, to)],
                    mean,
                    variance,
                })
            })
            .collect()
    }

    pub fn routing_variance(&mut self, case: &Case) -> Result<RoutingVariance, String> {
        let edges: BTreeMap<_, _> = self
            .edge_moments(case)?
            .into_iter()
            .filter(|e| e.mean > 0.0)
            .map(|e| ((e.link, e.from, e.to), (e.mean, e.variance)))
            .collect();
        let mut peak = None;
        for (&edge, &(load, variance)) in &edges {
            if !load.is_finite() || !variance.is_finite() {
                return Err("nonfinite variance profile".into());
            }
            if peak.is_none_or(|(_, (best, _))| load > best) {
                peak = Some((edge, (load, variance)));
            }
        }
        let (peak_edge, (load, variance)) = peak.ok_or("empty variance profile")?;
        if load <= 0.0 {
            return Err("zero variance-profile load".into());
        }
        let mut score = 0.0;
        let mut envelope: f64 = load;
        let mut near = 0;
        let mut sum_variance = 0.0;
        for (edge, (u, v)) in edges {
            if edge != peak_edge && v > 0.0 {
                score += v / (v + (load - u).powi(2));
            }
            envelope = envelope.max(u + v.sqrt());
            near += usize::from(u >= 0.9 * load);
            sum_variance += v;
        }
        let p = RoutingVariance {
            model: "independent-flow-traversal-variance-v1".into(),
            peak_link: peak_edge.0,
            peak_from: peak_edge.1,
            peak_to: peak_edge.2,
            peak_expected_utilization: load,
            peak_variance: variance,
            peak_cv: variance.sqrt() / load,
            sum_edge_variances: sum_variance,
            competition_score: score,
            near_peak_90_edges: near,
            one_sigma_envelope_uplift: envelope / load - 1.0,
        };
        if [
            p.peak_cv,
            p.sum_edge_variances,
            p.competition_score,
            p.one_sigma_envelope_uplift,
        ]
        .iter()
        .any(|x| !x.is_finite())
        {
            return Err("nonfinite variance summary".into());
        }
        Ok(p)
    }
}
