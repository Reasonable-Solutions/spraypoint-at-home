use crate::*;
use std::{
    io::{BufRead, BufReader, Write},
    path::Path,
};

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Config {
    pub canonical_labeler: graph::Labeler,
    pub nauty_version: String,
    pub version: u32,
    pub min_n: u32,
    pub max_n: u32,
    pub routing_seeds: Vec<u64>,
    pub traffic_seed: u64,
    pub flow_seed: u64,
    pub graphs_per_stratum: usize,
    pub include_named: bool,
    pub revision: String,
    pub source_digest: String,
}
impl Config {
    pub fn new(max_n: u32, revision: String, source_digest: String) -> Self {
        Self {
            canonical_labeler: graph::Labeler::NautyDense,
            nauty_version: "2.9.3".into(),
            version: 1,
            min_n: 2,
            max_n,
            routing_seeds: vec![0, 1, 42, 72555],
            traffic_seed: 909,
            flow_seed: 271828,
            graphs_per_stratum: 2,
            include_named: true,
            revision,
            source_digest,
        }
    }
}
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct CatalogRow {
    pub id: String,
    pub shape: String,
    pub graph: graph::Network,
    pub origins: Vec<graph::Fixture>,
    pub scores: graph::Scores,
    pub deep: bool,
}
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Plan {
    pub config: Config,
    pub graph_counts: BTreeMap<usize, usize>,
    pub graphs: usize,
    pub deep_graphs: usize,
    pub construction_cases: usize,
    pub measurement_cases: usize,
    pub failure_graphs: usize,
}
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Scheduled {
    pub routing: Routing,
    pub seed: u64,
    pub params: core::Params,
    pub failures: Vec<graph::Failure>,
    pub traffic: Option<String>,
    pub flow_ids: u32,
}
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Observation {
    pub case_id: String,
    pub graph_id: String,
    pub scheduled: Scheduled,
    pub status: String,
    pub error: Option<core::CalculationError>,
    pub forwarding_digest: Option<String>,
    pub achieved_levels: Vec<usize>,
    pub shortened_fanouts: usize,
    pub exhausted_frontiers: usize,
    pub measurement: Option<Measurement>,
    pub restoration_matches: Option<bool>,
}
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct Summary {
    pub graphs: usize,
    pub observations: usize,
    pub statuses: BTreeMap<String, usize>,
    pub measured_cases: usize,
    pub delivered_flows: usize,
    pub physically_unreachable_flows: usize,
    pub restored_cases: usize,
}

pub fn catalog(config: &Config) -> Result<Vec<CatalogRow>, String> {
    if config.version != 1
        || config.min_n < 2
        || config.max_n > 8
        || config.min_n > config.max_n
        || config.routing_seeds.is_empty()
    {
        return Err("initial census requires 2<=min_n<=max_n<=8 and nonempty seeds".into());
    }
    let mut fixtures = vec![];
    for n in config.min_n..=config.max_n {
        for graph in graph::census(n, None, None, None)? {
            fixtures.push(graph::Fixture {
                generator: "geng-connected".into(),
                generator_version: 1,
                seed: 0,
                parameters: BTreeMap::from([("n".into(), n as u64)]),
                graph,
            });
        }
    }
    if config.include_named {
        for n in config.min_n..=config.max_n {
            for family in [
                "path",
                "ring",
                "complete",
                "bottleneck",
                "regular",
                "connected-random",
            ] {
                if let Ok(fixture) = graph::generate(family, n, 3.min(n - 1), 42) {
                    fixtures.push(fixture);
                }
            }
        }
        for (family, n, d) in [
            ("two-router", 2, 1),
            ("routing-diamond", 4, 2),
            ("diamond-k4-minus-edge", 4, 2),
            ("clos", 4, 2),
            ("cube", 8, 3),
        ] {
            let fixture = graph::generate(family, n, d, 0)?;
            if fixture.graph.nodes.len() >= config.min_n as usize
                && fixture.graph.nodes.len() <= config.max_n as usize
            {
                fixtures.push(fixture);
            }
        }
    }
    let shapes = graph::canonical_shapes_with(
        &fixtures.iter().map(|f| f.graph.clone()).collect::<Vec<_>>(),
        config.canonical_labeler,
    )?;
    let mut merged: BTreeMap<String, Vec<graph::Fixture>> = BTreeMap::new();
    for (shape, fixture) in shapes.into_iter().zip(fixtures) {
        merged.entry(shape).or_default().push(fixture);
    }
    let mut rows = vec![];
    for (shape, origins) in merged {
        let graph = graph::from_graph6(&shape)?;
        let scores = graph::score(&graph, &graph::Budget::default())?;
        let id = graph.digest()?;
        let deep = origins.iter().any(|o| o.generator != "geng-connected");
        rows.push(CatalogRow {
            id,
            shape,
            graph,
            origins,
            scores,
            deep,
        });
    }
    // Sampling is fixed before any routing calculation; no success conditioning.
    rows.sort_by_key(|r| {
        (
            r.scores.n,
            r.scores.m,
            graph::digest(&("panel-v1", &r.shape)).unwrap(),
        )
    });
    let mut strata = BTreeMap::new();
    for row in &mut rows {
        let count = strata.entry((row.scores.n, row.scores.m)).or_insert(0);
        if *count < config.graphs_per_stratum {
            row.deep = true;
        }
        *count += 1;
    }
    let best = rows
        .iter()
        .filter(|r| r.scores.n == 8 && r.scores.degrees == BTreeMap::from([(3, 8)]))
        .max_by(|a, b| {
            let value = |r: &CatalogRow| match r.scores.edge_expansion {
                graph::Score::Exact(v) => v.value(),
                _ => -1.0,
            };
            value(a)
                .total_cmp(&value(b))
                .then_with(|| b.shape.cmp(&a.shape))
        })
        .map(|r| r.id.clone());
    if config.include_named {
        if let Some(best) = best {
            let row = rows.iter_mut().find(|r| r.id == best).unwrap();
            row.deep = true;
            row.origins.push(graph::Fixture {
                generator: "census-max-expansion-cubic-8".into(),
                generator_version: 1,
                seed: 0,
                parameters: BTreeMap::new(),
                graph: row.graph.clone(),
            });
        }
    }
    rows.sort_by(|a, b| a.id.cmp(&b.id));
    Ok(rows)
}
fn values(degree: usize) -> Vec<usize> {
    BTreeSet::from([1, 2.min(degree), degree])
        .into_iter()
        .collect()
}
pub fn schedule(row: &CatalogRow, config: &Config) -> Vec<Scheduled> {
    let n = row.scores.n;
    let d = *row.scores.degrees.keys().max().unwrap_or(&1);
    let mut tasks = vec![];
    let params = |p, h, l| core::Params {
        p,
        h,
        levels: Some(l),
        design_degree: d,
    };
    for &seed in &config.routing_seeds {
        for p in 1..=d {
            for l in 0..n {
                tasks.push(Scheduled {
                    routing: Routing::Spraypoint,
                    seed,
                    params: params(p, 1, l),
                    failures: vec![],
                    traffic: None,
                    flow_ids: 0,
                });
            }
        }
    }
    if !row.deep {
        return tasks;
    }
    let named = row.origins.iter().any(|o| o.generator != "geng-connected");
    let mut failures = row.graph.singles();
    failures.extend(
        row.graph
            .doubles(if named { None } else { Some(8) }, config.traffic_seed),
    );
    let mut configurations = vec![(
        vec![],
        values(d)
            .into_iter()
            .flat_map(|p| {
                values(d).into_iter().flat_map(move |h| {
                    BTreeSet::from([0, 1, 2.min(n - 1)])
                        .into_iter()
                        .map(move |l| params(p, h, l))
                })
            })
            .collect::<Vec<_>>(),
    )];
    configurations.extend(
        failures
            .into_iter()
            .map(|f| (f, vec![params(1, 1, 0), params(1, 1, 1), params(2, 2, 1)])),
    );
    for (failures, parameters) in configurations {
        for &seed in &config.routing_seeds {
            let mut routes: Vec<_> = parameters
                .iter()
                .map(|p| (Routing::Spraypoint, *p))
                .collect();
            routes.extend([
                (Routing::SpfEcmp, params(1, 1, 0)),
                (Routing::SpfSingle, params(1, 1, 0)),
            ]);
            for (routing, params) in routes {
                for traffic in ["all-pairs", "permutation", "hub"] {
                    for flow_ids in [1, 16] {
                        tasks.push(Scheduled {
                            routing: routing.clone(),
                            seed,
                            params,
                            failures: failures.clone(),
                            traffic: Some(traffic.into()),
                            flow_ids,
                        });
                    }
                }
            }
        }
    }
    tasks
}
pub fn plan(rows: &[CatalogRow], config: &Config) -> Plan {
    let mut result = Plan {
        config: config.clone(),
        graph_counts: BTreeMap::new(),
        graphs: rows.len(),
        deep_graphs: rows.iter().filter(|r| r.deep).count(),
        construction_cases: 0,
        measurement_cases: 0,
        failure_graphs: 0,
    };
    for row in rows {
        *result.graph_counts.entry(row.scores.n).or_insert(0) += 1;
        let mut failures = BTreeSet::new();
        for task in schedule(row, config) {
            if task.traffic.is_none() {
                result.construction_cases += 1;
            } else {
                result.measurement_cases += 1;
            }
            if !task.failures.is_empty() {
                failures.insert(task.failures);
            }
        }
        result.failure_graphs += failures.len();
    }
    result
}
pub fn case(row: &CatalogRow, config: &Config, task: &Scheduled) -> Result<Case, String> {
    let (_, hosts) = adapt(&row.graph)?;
    let flows = if let Some(traffic) = &task.traffic {
        spraypoint_sim::traffic_matrix(&hosts, task.flow_ids, config.traffic_seed, traffic)?
    } else {
        vec![]
    };
    let demand = flows.iter().map(|f| f.demand as u128).sum::<u128>();
    Ok(Case {
        version: 1,
        graph: row.graph.clone(),
        routing: task.routing.clone(),
        policy: core::ConstructionPolicy::BoundedSmallV1,
        params: task.params,
        routing_seed: task.seed,
        flow_seed: config.flow_seed,
        endpoints: hosts.iter().map(|h| h.id).collect(),
        flows,
        failures: task.failures.clone(),
        demand_scale: graph::Rational::new(
            if demand == 0 { 0 } else { hosts.len() as u128 },
            demand.max(1),
        ),
        path_budget: 100_000,
        packing_budget: 1_000_000,
    })
}
fn observe(row: &CatalogRow, config: &Config, task: Scheduled) -> Result<Observation, String> {
    let case = case(row, config, &task)?;
    let (calc, mut measurement, restoration) = if task.traffic.is_some() {
        let result = run(&case)?;
        (
            result.calculation,
            result.measurement,
            result.restoration_matches,
        )
    } else {
        (calculate(&case, &case.graph), None, None)
    };
    // Census stores aggregate path/load observations. Full flow paths are
    // reproducible via export-case + replay; don't multiply them across rows.
    if let Some(m) = &mut measurement {
        m.flow_results.clear();
    }
    let status = match &calc {
        Ok(_) => "success",
        Err(core::CalculationError::Invalid { .. }) => "invalid_parameters",
        Err(core::CalculationError::Unsupported { .. }) => "unsupported_construction",
        Err(core::CalculationError::InvalidForwarding { .. }) => {
            return Err(format!(
                "invalid forwarding; complete case: {}",
                String::from_utf8(graph::json(&case)?).unwrap()
            ))
        }
    }
    .into();
    Ok(Observation {
        case_id: graph::digest(&(&row.id, &task, config))?,
        graph_id: row.id.clone(),
        scheduled: task,
        status,
        error: calc.as_ref().err().cloned(),
        forwarding_digest: calc
            .as_ref()
            .ok()
            .map(|c| core::digest("experiment-fib-v1", &c.forwarding).unwrap()),
        achieved_levels: calc
            .as_ref()
            .ok()
            .map(|c| c.levels.iter().map(|l| l.waypoints.len() - 1).collect())
            .unwrap_or_default(),
        shortened_fanouts: calc.as_ref().ok().map_or(0, |c| {
            c.warnings
                .iter()
                .filter(|w| w.contains("achieved_p="))
                .count()
        }),
        exhausted_frontiers: calc.as_ref().ok().map_or(0, |c| {
            c.warnings
                .iter()
                .filter(|w| w.contains("stop=empty_frontier"))
                .count()
        }),
        measurement,
        restoration_matches: restoration,
    })
}
fn write_atomic(path: &Path, bytes: &[u8]) -> Result<(), String> {
    let temp = path.with_extension("partial");
    std::fs::write(&temp, bytes).map_err(|e| e.to_string())?;
    std::fs::rename(&temp, path).map_err(|e| e.to_string())
}
pub fn prepare(directory: &Path, config: &Config) -> Result<Plan, String> {
    std::fs::create_dir_all(directory.join("chunks")).map_err(|e| e.to_string())?;
    let manifest = directory.join("config.json");
    if manifest.exists() {
        let existing: Config =
            serde_json::from_slice(&std::fs::read(&manifest).map_err(|e| e.to_string())?)
                .map_err(|e| e.to_string())?;
        if existing != *config {
            return Err("campaign configuration differs; use a new output directory".into());
        }
    }
    let rows = if directory.join("catalog.jsonl").exists() {
        read_rows(&directory.join("catalog.jsonl"))?
    } else {
        let rows = catalog(config)?;
        let mut bytes = vec![];
        for row in &rows {
            bytes.extend(graph::json(row)?);
        }
        write_atomic(&directory.join("catalog.jsonl"), &bytes)?;
        rows
    };
    let plan = plan(&rows, config);
    write_atomic(&manifest, &graph::json(config)?)?;
    write_atomic(&directory.join("plan.json"), &graph::json(&plan)?)?;
    Ok(plan)
}
pub fn read_rows<T: serde::de::DeserializeOwned>(path: &Path) -> Result<Vec<T>, String> {
    let file = std::fs::File::open(path).map_err(|e| e.to_string())?;
    BufReader::new(file)
        .lines()
        .map(|line| {
            serde_json::from_str(&line.map_err(|e| e.to_string())?).map_err(|e| e.to_string())
        })
        .collect()
}
/// Each completed graph is a checkpoint. Partial files are never treated as
/// complete. Final JSONL follows catalog/schedule order regardless of resume.
pub fn execute(directory: &Path, limit: Option<usize>) -> Result<Summary, String> {
    let config: Config = serde_json::from_slice(
        &std::fs::read(directory.join("config.json")).map_err(|e| e.to_string())?,
    )
    .map_err(|e| e.to_string())?;
    let rows: Vec<CatalogRow> = read_rows(&directory.join("catalog.jsonl"))?;
    let mut newly_done = 0;
    for (index, row) in rows.iter().enumerate() {
        let path = directory.join("chunks").join(format!("{}.jsonl", row.id));
        if path.exists() {
            continue;
        }
        if limit.is_some_and(|l| newly_done >= l) {
            break;
        }
        eprintln!(
            "graph {}/{} n={} m={} deep={}",
            index + 1,
            rows.len(),
            row.scores.n,
            row.scores.m,
            row.deep
        );
        let temporary = path.with_extension("partial");
        let mut file =
            std::io::BufWriter::new(std::fs::File::create(&temporary).map_err(|e| e.to_string())?);
        let tasks = schedule(row, &config);
        let failures: BTreeSet<_> = tasks
            .iter()
            .filter(|s| !s.failures.is_empty())
            .map(|s| s.failures.clone())
            .collect();
        let mut scores = vec![];
        for failure in failures {
            scores.push(graph::score_failure(
                &row.graph,
                &row.scores,
                &failure,
                &graph::Budget::default(),
            )?);
        }
        write_atomic(
            &directory
                .join("chunks")
                .join(format!("{}.failures.json", row.id)),
            &graph::json(&scores)?,
        )?;
        for task in tasks {
            let observation = match observe(row, &config, task.clone()) {
                Ok(observation) => observation,
                Err(error) => {
                    let failed_case = case(row, &config, &task)?;
                    let id = graph::digest(&failed_case)?;
                    write_atomic(
                        &directory.join(format!("failure-{id}.json")),
                        &graph::json(&failed_case)?,
                    )?;
                    return Err(error);
                }
            };
            file.write_all(&graph::json(&observation)?)
                .map_err(|e| e.to_string())?;
        }
        file.flush().map_err(|e| e.to_string())?;
        drop(file);
        std::fs::rename(temporary, path).map_err(|e| e.to_string())?;
        newly_done += 1;
    }
    let mut summary = Summary::default();
    let complete = rows.iter().all(|r| {
        directory
            .join("chunks")
            .join(format!("{}.jsonl", r.id))
            .exists()
    });
    let merged = directory.join("observations.partial");
    let mut out =
        std::io::BufWriter::new(std::fs::File::create(&merged).map_err(|e| e.to_string())?);
    for row in &rows {
        let path = directory.join("chunks").join(format!("{}.jsonl", row.id));
        if !path.exists() {
            continue;
        }
        summary.graphs += 1;
        // Validate checkpoint identity while merging, not only its existence.
        let tasks = schedule(row, &config);
        let mut count = 0;
        for line in BufReader::new(std::fs::File::open(path).map_err(|e| e.to_string())?).lines() {
            let line = line.map_err(|e| e.to_string())?;
            let observation: Observation =
                serde_json::from_str(&line).map_err(|e| e.to_string())?;
            if count >= tasks.len()
                || observation.case_id != graph::digest(&(&row.id, &tasks[count], &config))?
            {
                return Err("checkpoint case mismatch".into());
            }
            count += 1;
            summary.observations += 1;
            *summary.statuses.entry(observation.status).or_insert(0) += 1;
            if let Some(m) = observation.measurement {
                summary.measured_cases += 1;
                summary.delivered_flows += m.delivered_flows;
                summary.physically_unreachable_flows += m.physically_unreachable_flows;
            }
            if observation.restoration_matches == Some(true) {
                summary.restored_cases += 1;
            }
            writeln!(out, "{line}").map_err(|e| e.to_string())?;
        }
        if count != tasks.len() {
            return Err("truncated checkpoint".into());
        }
    }
    out.flush().map_err(|e| e.to_string())?;
    drop(out);
    if complete {
        std::fs::rename(merged, directory.join("observations.jsonl")).map_err(|e| e.to_string())?;
    }
    write_atomic(&directory.join("summary.json"), &graph::json(&summary)?)?;
    Ok(summary)
}
