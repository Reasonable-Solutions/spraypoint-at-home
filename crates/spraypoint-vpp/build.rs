use std::{env, path::PathBuf, process::Command};

fn main() {
    println!("cargo:rerun-if-changed=native/vapi.c");
    println!("cargo:rerun-if-changed=native/vapi.h");
    println!("cargo:rerun-if-env-changed=SPRAYPOINT_VPP_PREFIX");
    if env::var_os("CARGO_FEATURE_NATIVE").is_none()
        || env::var("CARGO_CFG_TARGET_OS").as_deref() != Ok("linux")
    {
        return;
    }
    let prefix = PathBuf::from(
        env::var_os("SPRAYPOINT_VPP_PREFIX")
            .expect("native VPP requires the pinned Nix environment (SPRAYPOINT_VPP_PREFIX)"),
    );
    let out = PathBuf::from(env::var_os("OUT_DIR").unwrap());
    let status = Command::new(env::var("CC").unwrap_or_else(|_| "cc".into()))
        .args([
            "-std=gnu11",
            "-O2",
            "-fPIC",
            "-Wall",
            "-Wextra",
            "-Wno-unused-parameter",
            "-c",
            "native/vapi.c",
            "-o",
        ])
        .arg(out.join("vapi.o"))
        .arg("-I")
        .arg(prefix.join("include"))
        .status()
        .expect("C compiler");
    assert!(status.success(), "VAPI shim compilation failed");
    assert!(Command::new(env::var("AR").unwrap_or_else(|_| "ar".into()))
        .arg("crs")
        .arg(out.join("libspraypoint_vapi.a"))
        .arg(out.join("vapi.o"))
        .status()
        .expect("archiver")
        .success());
    println!("cargo:rustc-link-search=native={}", out.display());
    println!(
        "cargo:rustc-link-search=native={}",
        prefix.join("lib").display()
    );
    println!("cargo:rustc-link-lib=static=spraypoint_vapi");
    println!("cargo:rustc-link-lib=vapiclient");
}
