use spraypoint_core::canonical;
use spraypoint_sim::*;
use std::process::Command;

#[test]
fn separate_process_replays_are_byte_identical() {
    let bin = env!("CARGO_BIN_EXE_spraypoint-sim");
    let dir = std::env::temp_dir().join(format!("spraypoint-cli-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let path = dir.join("scenario.json");
    let s = cube_scenario(72555, 1);
    std::fs::write(&path, canonical(&s).unwrap()).unwrap();
    let reference = Command::new(bin).arg("run").arg(&path).output().unwrap();
    assert!(
        reference.status.success(),
        "{}",
        String::from_utf8_lossy(&reference.stderr)
    );
    for _ in 0..100 {
        let output = Command::new(bin).arg("replay").arg(&path).output().unwrap();
        assert!(output.status.success());
        assert_eq!(output.stdout, reference.stdout);
        assert_eq!(output.stderr, reference.stderr);
    }
    let r = run(&s).unwrap();
    let artifact = FailureArtifact {
        scenario: s,
        invariant: "test artifact".into(),
        expected_result_digest: r.digest().unwrap(),
    };
    let artifact_path = dir.join("failure.json");
    std::fs::write(&artifact_path, canonical(&artifact).unwrap()).unwrap();
    assert!(Command::new(bin)
        .arg("replay")
        .arg(&artifact_path)
        .output()
        .unwrap()
        .status
        .success());
    let mut bad = artifact;
    bad.expected_result_digest = "bad".into();
    std::fs::write(&artifact_path, canonical(&bad).unwrap()).unwrap();
    assert_eq!(
        Command::new(bin)
            .arg("replay")
            .arg(&artifact_path)
            .output()
            .unwrap()
            .status
            .code(),
        Some(2)
    );
    std::fs::remove_file(path).unwrap();
    std::fs::remove_file(artifact_path).unwrap();
    std::fs::remove_dir(dir).unwrap();
}
