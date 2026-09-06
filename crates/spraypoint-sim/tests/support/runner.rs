use proptest::{
    prelude::*,
    test_runner::{Config, RngSeed, TestError, TestRunner},
};
use spraypoint_core::canonical;
use spraypoint_sim::*;
use std::{fmt::Debug, path::Path};

pub fn seeds() -> Vec<u64> {
    let mut seeds = vec![0, 1, 42, 72555];
    if let Ok(value) = std::env::var("SPRAYPOINT_PROPTEST_SEED") {
        let seed = value
            .parse()
            .expect("SPRAYPOINT_PROPTEST_SEED must be a u64");
        if !seeds.contains(&seed) {
            seeds.push(seed);
        }
    }
    seeds
}

pub fn config(seed: u64, default_cases: u32) -> Config {
    let cases = std::env::var("SPRAYPOINT_PROPTEST_CASES")
        .map(|value| {
            let cases: u32 = value
                .parse()
                .expect("SPRAYPOINT_PROPTEST_CASES must be a positive u32");
            assert!(cases > 0);
            cases
        })
        .unwrap_or(default_cases);
    Config {
        cases,
        rng_seed: RngSeed::Fixed(seed),
        failure_persistence: None,
        max_shrink_iters: 4096,
        max_shrink_time: 0,
        ..Config::default()
    }
}

#[derive(Debug)]
pub struct Failure {
    pub scenario: Option<Scenario>,
    pub reason: String,
}

// Use the same scenario constructor for execution and the final shrunk input.
// In particular, never reconstruct an SPF failure as a SprayPoint scenario.
pub fn run_generated<I: Debug>(
    config: Config,
    inputs: &impl proptest::strategy::Strategy<Value = I>,
    make: impl Fn(&I) -> Scenario,
    check: impl Fn(&Scenario) -> Result<(), TestCaseError>,
) -> Result<(), Box<Failure>> {
    TestRunner::new(config)
        .run(inputs, |input| check(&make(&input)))
        .map_err(|error| {
            Box::new(match error {
                TestError::Fail(reason, input) => Failure {
                    scenario: Some(make(&input)),
                    reason: reason.to_string(),
                },
                TestError::Abort(reason) => Failure {
                    scenario: None,
                    reason: reason.to_string(),
                },
            })
        })
}

pub fn replay_bytes(scenario: &Scenario, invariant: &str) -> Result<Vec<u8>, String> {
    match run(scenario).and_then(|result| result.digest()) {
        Ok(expected_result_digest) => canonical(&FailureArtifact {
            scenario: scenario.clone(),
            invariant: invariant.into(),
            expected_result_digest,
        })
        .map_err(|e| e.to_string()),
        // A simulation error must not make the failure reporter panic and lose
        // the original reproducer. The CLI also accepts plain scenarios.
        Err(_) => canonical(scenario).map_err(|e| e.to_string()),
    }
}

pub fn save(failure: &Failure, directory: &Path) -> Result<(), String> {
    let Some(scenario) = &failure.scenario else {
        return Ok(());
    };
    let bytes = replay_bytes(scenario, &failure.reason)?;
    let id =
        spraypoint_core::digest("spraypoint-scenario-v1", scenario).map_err(|e| e.to_string())?;
    // Print first: read-only sandboxes or I/O errors must not hide the artifact.
    eprintln!(
        "property failure: {}\nreplay JSON:\n{}",
        failure.reason,
        String::from_utf8_lossy(&bytes)
    );
    std::fs::create_dir_all(directory).map_err(|e| e.to_string())?;
    let path = directory.join(format!("{id}.json"));
    std::fs::write(&path, bytes).map_err(|e| e.to_string())?;
    eprintln!("replay artifact: {}", path.display());
    Ok(())
}

pub fn finish(result: Result<(), Box<Failure>>) {
    if let Err(failure) = result {
        let directory =
            Path::new(env!("CARGO_MANIFEST_DIR")).join("../../target/spraypoint-failures");
        if let Err(error) = save(&failure, &directory) {
            eprintln!("could not persist replay artifact: {error}");
        }
        panic!("{}", failure.reason);
    }
}
