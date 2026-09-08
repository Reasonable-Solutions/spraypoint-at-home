# Use the root flake's locked nixpkgs without changing its frozen source files.
{ pkgs }:
pkgs.mkShell {
  packages = with pkgs; [
    cargo
    rustc
    rustfmt
    clinfo
    (python3.withPackages (ps: [ ps.blake3 ]))
  ];
  buildInputs = [ pkgs.ocl-icd ];
  OCL_ICD_VENDORS = "${pkgs.intel-compute-runtime}/etc/OpenCL/vendors";
  LD_LIBRARY_PATH = pkgs.lib.makeLibraryPath [ pkgs.ocl-icd ];
  CARGO_TARGET_DIR = "${toString ../../target}/gpu-probe";
  CARGO_BUILD_JOBS = "2";
}
