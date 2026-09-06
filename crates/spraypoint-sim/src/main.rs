use spraypoint_core::{calculate_spraypoint, canonical, Params};
use spraypoint_sim::*;
use std::{collections::BTreeMap, io::Write};

fn emit<T: serde::Serialize>(value: &T, path: Option<&String>) -> Result<(), String> {
    let bytes = canonical(value).map_err(|e| e.to_string())?;
    if let Some(path) = path {
        std::fs::write(path, bytes).map_err(|e| e.to_string())
    } else {
        std::io::stdout()
            .lock()
            .write_all(&bytes)
            .map_err(|e| e.to_string())
    }
}
fn options(args: &[String]) -> Result<BTreeMap<String, String>, String> {
    if !args.len().is_multiple_of(2) {
        return Err("options require --name value pairs".into());
    }
    let mut out = BTreeMap::new();
    for p in args.chunks_exact(2) {
        if !p[0].starts_with("--") || out.insert(p[0].clone(), p[1].clone()).is_some() {
            return Err("invalid or duplicate option".into());
        }
    }
    Ok(out)
}
fn number<T: std::str::FromStr>(
    opts: &BTreeMap<String, String>,
    key: &str,
    default: &str,
) -> Result<T, String> {
    opts.get(key)
        .map(String::as_str)
        .unwrap_or(default)
        .parse()
        .map_err(|_| format!("invalid {key}"))
}
fn execute() -> Result<bool, String> {
    let args: Vec<_> = std::env::args().skip(1).collect();
    let Some(command) = args.first().map(String::as_str) else {
        return Err("usage: spraypoint-sim run|replay|compare FILE [--output FILE] | generate --seed N [--routers N --degree D --flows-per-pair N --p N --h N --levels N --output FILE] | cube [--seed N --flows-per-pair N --output FILE] | find-cube-seed [--limit N]".into());
    };
    if matches!(command, "run" | "replay" | "compare") {
        let path = args.get(1).ok_or("missing scenario path")?;
        let opts = options(&args[2..])?;
        if opts.keys().any(|k| k != "--output") {
            return Err("unknown option".into());
        }
        let bytes = std::fs::read(path).map_err(|e| e.to_string())?;
        let artifact = if command == "replay" {
            serde_json::from_slice::<FailureArtifact>(&bytes).ok()
        } else {
            None
        };
        let s: Scenario = if let Some(a) = &artifact {
            a.scenario.clone()
        } else {
            serde_json::from_slice(&bytes).map_err(|e| e.to_string())?
        };
        if command == "compare" {
            let r = compare(&s)?;
            let success = r.spraypoint.failures.is_empty() && r.spf_ecmp.failures.is_empty();
            emit(&r, opts.get("--output"))?;
            return Ok(success);
        }
        let result = run(&s)?;
        let hash = result.digest()?;
        let success = result.failures.is_empty();
        emit(&result, opts.get("--output"))?;
        eprintln!("result_digest={hash}");
        if let Some(a) = artifact {
            if hash != a.expected_result_digest {
                return Err(format!(
                    "replay mismatch: expected {}, got {hash}",
                    a.expected_result_digest
                ));
            }
            eprintln!("reproduced invariant artifact: {}", a.invariant);
        }
        return Ok(success);
    }
    let opts = options(&args[1..])?;
    if opts.keys().any(|k| {
        ![
            "--seed",
            "--routers",
            "--degree",
            "--flows-per-pair",
            "--p",
            "--h",
            "--levels",
            "--output",
            "--limit",
            "--traffic",
        ]
        .contains(&k.as_str())
    }) {
        return Err("unknown option".into());
    }
    let seed = number(&opts, "--seed", "72555")?;
    let ids = number(&opts, "--flows-per-pair", "16")?;
    let mut s = match command {
        "cube" => {
            if ids == 0 || ids > 1_000_000 / 56 {
                return Err("cube requires 1..=17857 flows per pair".into());
            }
            cube_scenario(seed, ids)
        }
        "generate" => {
            if !opts.contains_key("--seed") {
                return Err("generate requires an explicit --seed".into());
            }
            generated_with_traffic(
                number(&opts, "--routers", "8")?,
                number(&opts, "--degree", "4")?,
                seed,
                ids,
                opts.get("--traffic")
                    .map(String::as_str)
                    .unwrap_or("all-pairs"),
            )?
        }
        "find-cube-seed" => {
            let limit = number(&opts, "--limit", "100000")?;
            for seed in 0..limit {
                let s = cube_scenario(seed, 1);
                let params = Params {
                    p: 1,
                    h: 1,
                    levels: Some(1),
                    design_degree: 3,
                };
                let mut cases = vec![s.topology.clone()];
                for i in 0..s.topology.links.len() {
                    let mut t = s.topology.clone();
                    t.links[i].up = false;
                    cases.push(t);
                }
                for i in 0..8 {
                    let mut t = s.topology.clone();
                    t.routers[i].up = false;
                    cases.push(t);
                }
                if cases
                    .iter()
                    .all(|t| calculate_spraypoint(t, &s.hosts, seed, params).is_ok())
                {
                    emit(&cube_scenario(seed, 16), opts.get("--output"))?;
                    eprintln!("selected_seed={seed}");
                    return Ok(true);
                }
            }
            return Err("no compatible cube seed within bound".into());
        }
        _ => return Err("unknown command".into()),
    };
    if let spraypoint_core::Strategy::Spraypoint { params } = &mut s.strategy {
        params.p = number(&opts, "--p", &params.p.to_string())?;
        params.h = number(&opts, "--h", &params.h.to_string())?;
        if opts.contains_key("--levels") {
            params.levels = Some(number(&opts, "--levels", "1")?);
        }
    }
    emit(&s.normalized()?, opts.get("--output"))?;
    Ok(true)
}
fn main() {
    match execute() {
        Ok(true) => {}
        Ok(false) => std::process::exit(1),
        Err(e) => {
            eprintln!("{e}");
            std::process::exit(2);
        }
    }
}
