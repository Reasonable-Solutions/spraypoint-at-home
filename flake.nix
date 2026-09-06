{
  description = "Deterministic SprayPoint routing experiments";
  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixpkgs-unstable";
    crane.url = "github:ipetkov/crane";
    flake-utils.url = "github:numtide/flake-utils";
    advisory-db = {
      url = "github:rustsec/advisory-db";
      flake = false;
    };
  };
  outputs =
    {
      self,
      nixpkgs,
      crane,
      flake-utils,
      advisory-db,
      ...
    }:
    flake-utils.lib.eachDefaultSystem (
      system:
      let
        pkgs = nixpkgs.legacyPackages.${system};
        craneLib = crane.mkLib pkgs;
        src = pkgs.lib.cleanSourceWith {
          src = ./.;
          filter = path: type: (craneLib.filterCargoSources path type) || pkgs.lib.hasSuffix ".json" path;
        };
        common = {
          inherit src;
          strictDeps = true;
        };
        cargoArtifacts = craneLib.buildDepsOnly common;
        withArtifacts = common // {
          inherit cargoArtifacts;
        };
        spraypoint-sim = craneLib.buildPackage (
          withArtifacts
          // {
            pname = "spraypoint-sim";
            doCheck = false;
          }
        );
      in
      {
        packages = {
          inherit spraypoint-sim;
          default = spraypoint-sim;
        };
        apps.default = flake-utils.lib.mkApp { drv = spraypoint-sim; };
        formatter = pkgs.nixfmt-tree;
        checks = {
          inherit spraypoint-sim;
          tests = craneLib.cargoNextest (withArtifacts // { cargoExtraArgs = "--all-features"; });
          clippy = craneLib.cargoClippy (
            withArtifacts
            // {
              cargoClippyExtraArgs = "--workspace --all-targets --all-features -- --deny warnings";
            }
          );
          docs = craneLib.cargoDoc (
            withArtifacts
            // {
              env.RUSTDOCFLAGS = "--deny warnings";
            }
          );
          fmt = craneLib.cargoFmt { inherit src; };
          toml-fmt = craneLib.taploFmt {
            src = pkgs.lib.sources.sourceFilesBySuffices src [ ".toml" ];
          };
          audit = craneLib.cargoAudit { inherit src advisory-db; };
          deny = craneLib.cargoDeny { inherit src; };
          hakari = craneLib.mkCargoDerivation (
            common
            // {
              pname = "spraypoint-hakari";
              cargoArtifacts = null;
              doInstallCargoArtifacts = false;
              nativeBuildInputs = [ pkgs.cargo-hakari ];
              buildPhaseCargoCommand = ''
                cargo hakari generate --diff
                cargo hakari manage-deps --dry-run
                cargo hakari verify
              '';
            }
          );
          benchmarks = craneLib.mkCargoDerivation (
            withArtifacts
            // {
              pname = "spraypoint-benchmarks";
              doInstallCargoArtifacts = false;
              buildPhaseCargoCommand = "cargo bench --workspace --all-features --no-run";
            }
          );
        };
        devShells.default = craneLib.devShell {
          packages = with pkgs; [
            cargo-hakari
            cargo-nextest
            cargo-deny
            cargo-audit
            taplo
            nixfmt
          ];
        };
      }
    );
}
