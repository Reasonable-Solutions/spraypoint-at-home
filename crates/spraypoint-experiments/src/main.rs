use spraypoint_experiments::{campaign, Case};
use spraypoint_graph as graph;
use std::{io::Write, path::Path};

fn arg<'a>(args: &'a [String], flag: &str) -> Option<&'a str> {
    args.windows(2)
        .find(|p| p[0] == flag)
        .map(|p| p[1].as_str())
}
fn number(args: &[String], flag: &str, default: u64) -> Result<u64, String> {
    arg(args, flag)
        .map(|v| v.parse().map_err(|_| format!("invalid {flag}")))
        .unwrap_or(Ok(default))
}
fn output<T: serde::Serialize>(value: &T) -> Result<(), String> {
    std::io::stdout()
        .lock()
        .write_all(&graph::json(value)?)
        .map_err(|e| e.to_string())
}
fn source_identity() -> Result<(String, String), String> {
    let output = std::process::Command::new("jj")
        .args([
            "log",
            "--no-graph",
            "-r",
            "@",
            "-T",
            "change_id ++ \" \" ++ commit_id",
        ])
        .output()
        .map_err(|e| e.to_string())?;
    if !output.status.success() {
        return Err("run campaign planning in the JJ repository".into());
    }
    let mut files = vec![];
    fn walk(path: &Path, files: &mut Vec<std::path::PathBuf>) -> Result<(), String> {
        for entry in std::fs::read_dir(path).map_err(|e| e.to_string())? {
            let entry = entry.map_err(|e| e.to_string())?;
            let p = entry.path();
            if entry.file_type().map_err(|e| e.to_string())?.is_dir() {
                walk(&p, files)?;
            } else {
                files.push(p);
            }
        }
        Ok(())
    }
    walk(Path::new("crates"), &mut files)?;
    files.extend(
        ["Cargo.toml", "Cargo.lock", "flake.nix", "flake.lock"].map(std::path::PathBuf::from),
    );
    files.sort();
    let mut contents = vec![];
    for path in files {
        contents.push((
            path.to_string_lossy().into_owned(),
            std::fs::read(path).map_err(|e| e.to_string())?,
        ));
    }
    Ok((
        String::from_utf8(output.stdout).map_err(|e| e.to_string())?,
        graph::digest(&contents)?,
    ))
}
fn main_result() -> Result<(), String> {
    let args: Vec<_> = std::env::args().skip(1).collect();
    let command = args.first().map(String::as_str).unwrap_or("help");
    match command {
        "regime-traffic" => {
            let request = serde_json::from_slice(&std::fs::read(args.get(1).ok_or("regime-traffic INPUT.json")?).map_err(|e|e.to_string())?).map_err(|e|e.to_string())?;
            output(&spraypoint_experiments::weighted::traffic(&request)?)
        }
        "construction-summary" => {
            let case = serde_json::from_slice(&std::fs::read(args.get(1).ok_or("construction-summary CASE.json")?).map_err(|e|e.to_string())?).map_err(|e|e.to_string())?;
            output(&spraypoint_experiments::construction::summarize(&case)?)
        }
        "realization-batch" => {
            let request = serde_json::from_slice(&std::fs::read(args.get(1).ok_or("realization-batch INPUT.json")?).map_err(|e|e.to_string())?).map_err(|e|e.to_string())?;
            spraypoint_experiments::realization::execute_batch(&request, |row|output(&row))
        }
        "controlled-graphs" => output(&graph::controlled_graphs(
            u32::try_from(number(&args, "--n", 8)?).map_err(|_| "n overflow")?,
            u32::try_from(number(&args, "--degree", 3)?).map_err(|_| "degree overflow")?,
            number(&args, "--seed", 1)?,
        )?),
        "canonical-shapes" => {
            let graphs: Vec<graph::Network> = serde_json::from_slice(&std::fs::read(args.get(1).ok_or("canonical-shapes INPUT.json")?).map_err(|e|e.to_string())?).map_err(|e|e.to_string())?;
            output(&graph::canonical_shapes(&graphs)?)
        }
        "realization" => {
            let request = serde_json::from_slice(&std::fs::read(args.get(1).ok_or("realization REQUEST.json")?).map_err(|e|e.to_string())?).map_err(|e|e.to_string())?;
            spraypoint_experiments::realization::execute(&request, |row| output(&row))
        }
        "weighted-allocation" | "weighted-case" => {
            let request = serde_json::from_slice(&std::fs::read(args.get(1).ok_or("weighted-allocation REQUEST / weighted-case REQUEST INDEX")?).map_err(|e| e.to_string())?).map_err(|e| e.to_string())?;
            if command == "weighted-case" {
                let index: usize = args.get(2).ok_or("missing index")?.parse().map_err(|_| "invalid index")?;
                let tasks = spraypoint_experiments::weighted::schedule(&request)?;
                output(&spraypoint_experiments::weighted::case(&request, tasks.get(index).ok_or("unknown index")?)?)
            } else {
                spraypoint_experiments::weighted::execute(&request, |row| output(&row))
            }
        }
        "edge-ensemble" => {
            let request = serde_json::from_slice(&std::fs::read(args.get(1).ok_or("edge-ensemble REQUEST.json")?).map_err(|e|e.to_string())?).map_err(|e|e.to_string())?;
            spraypoint_experiments::ensemble::execute(&request, |row| output(&row))
        }
        "allocation-replicate" | "allocation-case" => {
            let request: spraypoint_experiments::allocation::Request = serde_json::from_slice(
                &std::fs::read(args.get(1).ok_or("allocation-replicate REQUEST.json / allocation-case REQUEST.json INDEX")?).map_err(|e| e.to_string())?
            ).map_err(|e| e.to_string())?;
            if command == "allocation-case" {
                let index: usize = args.get(2).ok_or("missing observation index")?.parse().map_err(|_| "invalid observation index")?;
                let tasks = spraypoint_experiments::allocation::schedule(&request)?;
                output(&spraypoint_experiments::allocation::case(&request, tasks.get(index).ok_or("unknown observation index")?)?)
            } else {
                spraypoint_experiments::allocation::execute(&request, |row| output(&row))
            }
        }
        "canonicalize" => {
            let text = std::fs::read_to_string(
                args.get(1)
                    .ok_or("canonicalize FILE [--engine dense|sparse|traces] [--sparse6]")?,
            )
            .map_err(|e| e.to_string())?;
            let graphs: Vec<_> = text
                .lines()
                .filter(|l| !l.is_empty() && *l != ">>graph6<<" && *l != ">>sparse6<<")
                .map(graph::from_compact)
                .collect::<Result<_, _>>()?;
            let engine = match arg(&args, "--engine").unwrap_or("dense") {
                "dense" => graph::Labeler::NautyDense,
                "sparse" => graph::Labeler::NautySparse,
                "traces" => graph::Labeler::Traces,
                _ => return Err("unknown labeler".into()),
            };
            for shape in graph::canonical_shapes_with(&graphs, engine)? {
                if args.iter().any(|s| s == "--sparse6") {
                    println!("{}", graph::to_sparse6(&graph::from_graph6(&shape)?)?);
                } else {
                    println!("{shape}");
                }
            }
            Ok(())
        }
        "generate" => {
            if let Some(n) = arg(&args, "--census") {
                let n = n.parse().map_err(|_| "invalid census n")?;
                let graphs = graph::census(
                    n,
                    arg(&args, "--min-degree")
                        .map(str::parse)
                        .transpose()
                        .map_err(|_| "invalid min degree")?,
                    arg(&args, "--max-degree")
                        .map(str::parse)
                        .transpose()
                        .map_err(|_| "invalid max degree")?,
                    None,
                )?;
                for g in graphs {
                    if args.iter().any(|s| s == "--sparse6") {
                        println!("{}", graph::to_sparse6(&g)?);
                    } else {
                        println!("{}", graph::to_graph6(&g)?);
                    }
                }
                Ok(())
            } else {
                let fixture = graph::generate(
                    arg(&args, "--family").unwrap_or("cube"),
                    number(&args, "--n", 8)?
                        .try_into()
                        .map_err(|_| "n too large")?,
                    number(&args, "--degree", 3)?
                        .try_into()
                        .map_err(|_| "degree too large")?,
                    number(&args, "--seed", 0)?,
                )?;
                if args.iter().any(|s| s == "--graph6") {
                    println!("{}", graph::to_graph6(&fixture.graph)?);
                    Ok(())
                } else if args.iter().any(|s| s == "--sparse6") {
                    println!("{}", graph::to_sparse6(&fixture.graph)?);
                    Ok(())
                } else {
                    output(&fixture)
                }
            }
        }
        "score" => {
            let path = args
                .get(1)
                .ok_or("score FILE (graph JSON, fixture JSON, graph6 or sparse6 stream)")?;
            let text = std::fs::read_to_string(path).map_err(|e| e.to_string())?;
            let budget = graph::Budget {
                subsets_max_n: number(&args, "--subset-max-n", 20)? as usize,
                witnesses: args.iter().any(|s| s == "--witnesses"),
                ..Default::default()
            };
            if text.trim().starts_with('{') {
                let graph = serde_json::from_str::<graph::Network>(&text)
                    .or_else(|_| serde_json::from_str::<graph::Fixture>(&text).map(|f| f.graph))
                    .map_err(|e| e.to_string())?;
                let scores = graph::score(&graph, &budget)?;
                if args.iter().any(|a| a == "--with-id") {
                    output(&serde_json::json!({"graph_digest": graph.digest()?, "scores": scores}))
                } else {
                    output(&scores)
                }
            } else {
                for line in text
                    .lines()
                    .filter(|l| !l.is_empty() && *l != ">>graph6<<" && *l != ">>sparse6<<")
                {
                    let graph = graph::from_compact(line)?;
                    output(&(graph::to_graph6(&graph)?, graph::score(&graph, &budget)?))?;
                }
                Ok(())
            }
        }
        "plan" => {
            let directory = Path::new(args.get(1).ok_or("plan DIRECTORY [--max-n 8]")?);
            if directory.join("config.json").exists() {
                return Err(
                    "plan directory already initialized; use run --campaign to resume".into(),
                );
            }
            let (revision, source_digest) = source_identity()?;
            let mut config = campaign::Config::new(
                number(&args, "--max-n", 8)?
                    .try_into()
                    .map_err(|_| "max n too large")?,
                revision,
                source_digest,
            );
            config.min_n = number(&args, "--min-n", 2)?
                .try_into()
                .map_err(|_| "min n too large")?;
            config.graphs_per_stratum = number(&args, "--panel-per-stratum", 2)? as usize;
            config.include_named = !args.iter().any(|s| s == "--no-named");
            output(&campaign::prepare(directory, &config)?)
        }
        "run" | "replay" => {
            if let Some(directory) = arg(&args, "--campaign") {
                let (_, source) = source_identity()?;
                let config: campaign::Config = serde_json::from_slice(
                    &std::fs::read(Path::new(directory).join("config.json"))
                        .map_err(|e| e.to_string())?,
                )
                .map_err(|e| e.to_string())?;
                if source != config.source_digest {
                    return Err(
                        "source changed since planning; use a new campaign directory".into(),
                    );
                }
                output(&campaign::execute(
                    Path::new(directory),
                    arg(&args, "--limit-graphs")
                        .map(str::parse)
                        .transpose()
                        .map_err(|_| "invalid graph limit")?,
                )?)
            } else {
                let path = args
                    .get(1)
                    .ok_or("run/replay CASE.json or run --campaign DIRECTORY")?;
                let case: Case =
                    serde_json::from_slice(&std::fs::read(path).map_err(|e| e.to_string())?)
                        .map_err(|e| e.to_string())?;
                output(&spraypoint_experiments::run(&case)?)
            }
        }
        "coverage-refine" => {
            use std::io::BufRead;
            let path = args.get(1).ok_or("coverage-refine AUDIT.jsonl")?;
            let file = std::fs::File::open(path).map_err(|e| e.to_string())?;
            for line in std::io::BufReader::new(file).lines() {
                let audit: spraypoint_experiments::obstruction::GraphAudit = serde_json::from_str(&line.map_err(|e| e.to_string())?).map_err(|e| e.to_string())?;
                output(&spraypoint_experiments::obstruction::refine_saved(&audit)?)?;
            }
            Ok(())
        }
        "obstruction-audit" => {
            let directory = Path::new(args.get(1).ok_or("obstruction-audit CAMPAIGN_DIRECTORY")?);
            let config: campaign::Config = serde_json::from_slice(
                &std::fs::read(directory.join("config.json")).map_err(|e| e.to_string())?,
            ).map_err(|e| e.to_string())?;
            let rows: Vec<campaign::CatalogRow> = campaign::read_rows(&directory.join("catalog.jsonl"))?;
            for row in &rows {
                output(&spraypoint_experiments::obstruction::audit(row, &config)?)?;
            }
            Ok(())
        }
        "trace" => {
            let path = args.get(1).ok_or("trace CASE.json [--seed N]")?;
            let mut case: Case = serde_json::from_slice(
                &std::fs::read(path).map_err(|e| e.to_string())?,
            ).map_err(|e| e.to_string())?;
            case.routing_seed = number(&args, "--seed", case.routing_seed)?;
            output(&spraypoint_experiments::trace(&case)?)
        }
        "export-case" => {
            let directory = Path::new(
                args.get(1)
                    .ok_or("export-case DIRECTORY GRAPH_ID TASK_INDEX")?,
            );
            let id = args.get(2).ok_or("missing graph ID")?;
            let index: usize = args
                .get(3)
                .ok_or("missing task index")?
                .parse()
                .map_err(|_| "invalid task index")?;
            let config = serde_json::from_slice(
                &std::fs::read(directory.join("config.json")).map_err(|e| e.to_string())?,
            )
            .map_err(|e| e.to_string())?;
            let rows: Vec<campaign::CatalogRow> =
                campaign::read_rows(&directory.join("catalog.jsonl"))?;
            let row = rows
                .iter()
                .find(|r| r.id == *id)
                .ok_or("unknown graph ID")?;
            let tasks = campaign::schedule(row, &config);
            output(&campaign::case(
                row,
                &config,
                tasks.get(index).ok_or("unknown task index")?,
            )?)
        }
        _ => Err(
            "commands: generate, score, plan, run, replay, trace, obstruction-audit, coverage-refine, export-case, allocation-replicate, allocation-case; see docs/small-networks.md"
                .into(),
        ),
    }
}
fn main() {
    if let Err(error) = main_result() {
        eprintln!("{error}");
        std::process::exit(1);
    }
}
