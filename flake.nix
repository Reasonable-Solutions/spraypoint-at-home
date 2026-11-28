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
    (flake-utils.lib.eachDefaultSystem (
      system:
      let
        pkgs = nixpkgs.legacyPackages.${system};
        craneLib = crane.mkLib pkgs;
        vpp = import ./nix/vpp.nix { inherit pkgs; };
        src = pkgs.lib.cleanSourceWith {
          src = ./.;
          filter =
            path: type:
            let
              rel = pkgs.lib.removePrefix "${toString ./.}/" path;
              top = builtins.head (pkgs.lib.splitString "/" rel);
              docFixture =
                builtins.elem rel [
                  "docs"
                  "docs/sweeps"
                  "docs/sweeps/small-v1"
                ]
                || pkgs.lib.hasPrefix "docs/sweeps/small-v1/witnesses" rel
                || pkgs.lib.hasPrefix "docs/sweeps/small-v1/obstruction" rel;
            in
            # Path-based factory calls must not ingest local build artifacts or unrelated research archives.
            !(builtins.elem top [
              "target"
              ".git"
              ".jj"
              ".ruff_cache"
              ".agents"
              ".codex"
              "analysis"
              "experiments"
            ])
            && !(pkgs.lib.hasPrefix "result" top)
            && (top != "docs" || docFixture)
            && (
              (craneLib.filterCargoSources path type)
              || builtins.any (suffix: pkgs.lib.hasSuffix suffix path) [
                ".json"
                ".c"
                ".h"
              ]
            );
        };
        common = {
          inherit src;
          strictDeps = true;
        };
        cargoArtifacts = craneLib.buildDepsOnly common;
        withArtifacts = common // {
          inherit cargoArtifacts;
        };
        nativeVpp = pkgs.lib.optionalAttrs pkgs.stdenv.hostPlatform.isLinux {
          SPRAYPOINT_VPP_PREFIX = "${vpp}";
          buildInputs = [ vpp ];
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
          spraypointd = spraypoint-sim;
          default = spraypoint-sim;
        }
        // pkgs.lib.optionalAttrs pkgs.stdenv.hostPlatform.isLinux {
          inherit vpp;
          flowlet-bpf = import ./nix/flowlet/flowlet-bpf.nix { inherit pkgs; };
          flowlet-regular-16 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
          };
          flowlet-regular-16-tcp-sat = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            profile = "tcp-saturation";
          };
          flowlet-regular-16-flowcut = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            profile = "flowcut";
          };
          flowlet-regular-16-ordered-chaos = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            profile = "ordered-chaos";
          };
          flowlet-regular-16-dctcp-mptcp = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            profile = "dctcp-mptcp";
          };
          flowlet-regular-32-scale = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 32;
            degree = 6;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            memorySize = 6144;
            profile = "scale";
          };
          holo-chaos-16 = self.lib.mkSpraypointVmTest {
            inherit system;
            topologySource = "holo";
            topology = "regular";
            routers = 16;
            degree = 6;
            seed = 1;
            chaos = true;
            timeout = 10800;
          };
          vpp-performance = self.lib.mkSpraypointVppVmTest {
            inherit system;
            benchmark = true;
            timeout = 10800;
          };
          spraypointd-vpp = craneLib.buildPackage (
            withArtifacts
            // nativeVpp
            // {
              pname = "spraypointd-vpp";
              cargoExtraArgs = "--workspace --features spraypointd/vpp";
              doCheck = false;
            }
          );
        };
        apps.default = flake-utils.lib.mkApp { drv = spraypoint-sim; };
        formatter = pkgs.nixfmt-tree;
        checks = {
          inherit spraypoint-sim;
          tests = craneLib.cargoNextest (
            withArtifacts // nativeVpp // { cargoExtraArgs = "--all-features"; }
          );
          clippy = craneLib.cargoClippy (
            withArtifacts
            // nativeVpp
            // {
              cargoClippyExtraArgs = "--workspace --all-targets --all-features -- --deny warnings";
            }
          );
          docs = craneLib.cargoDoc (
            withArtifacts
            // nativeVpp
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
            // nativeVpp
            // {
              pname = "spraypoint-benchmarks";
              doInstallCargoArtifacts = false;
              buildPhaseCargoCommand = "cargo bench --workspace --all-features --no-run";
            }
          );
        }
        // pkgs.lib.optionalAttrs pkgs.stdenv.hostPlatform.isLinux {
          flowlet-bpf = self.packages.${system}.flowlet-bpf;
          vm-flowlet-smoke = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "cube";
            routers = 8;
            degree = 3;
            seed = 72555;
            p = 1;
            h = 1;
            levels = 1;
            smoke = true;
          };
          vm-backend-smoke = self.lib.mkSpraypointVmTest {
            inherit system;
            smoke = true;
          };
          vm-cube-8 = self.lib.mkSpraypointVmTest { inherit system; };
          vm-vpp-pair = self.lib.mkSpraypointVppVmTest {
            inherit system;
            topology = "pair";
            routers = 2;
            degree = 1;
            smoke = true;
          };
          vm-vpp-cube-8 = self.lib.mkSpraypointVppVmTest { inherit system; };
          vm-holo-pair = self.lib.mkSpraypointHoloVmTest {
            inherit system;
            topology = "pair";
            routers = 2;
            degree = 1;
            gateOnly = true;
          };
          vm-holo-cube-8 = self.lib.mkSpraypointHoloVmTest { inherit system; };
          vm-holo-vpp-pair = self.lib.mkSpraypointVppVmTest {
            inherit system;
            topologySource = "holo";
            topology = "pair";
            routers = 2;
            degree = 1;
          };
          vm-holo-vpp-cube-8 = self.lib.mkSpraypointVppVmTest {
            inherit system;
            topologySource = "holo";
          };
          vm-holo-backend-equivalence =
            pkgs.runCommand "spraypoint-holo-backend-equivalence"
              {
                nativeBuildInputs = [ pkgs.python3 ];
              }
              ''
                python ${./nix/tests/backend_equivalence.py} \
                  ${self.checks.${system}.vm-holo-cube-8} \
                  ${self.checks.${system}.vm-holo-vpp-cube-8} > "$out"
              '';
          isis-frame-validator = pkgs.runCommandCC "spraypoint-isis-frame-validator" { } ''
            $CC -std=c11 -Wall -Wextra -Werror -I${./nix} ${./nix/tests/isis-validator.c} -o test
            ./test
            touch "$out"
          '';
          vm-python =
            pkgs.runCommand "spraypoint-vm-python"
              {
                nativeBuildInputs = [
                  pkgs.python3
                  pkgs.ruff
                ];
              }
              ''
                ruff check --select E4,E7,E9,F ${./nix/tests}
                ruff format --check ${./nix/tests}
                PYTHONPATH=${./nix/tests} python -m unittest discover -s ${./nix/tests} -p 'test_*.py'
                touch "$out"
              '';
        };
        devShells.default = craneLib.devShell {
          packages = with pkgs; [
            cargo-hakari
            cargo-nextest
            cargo-deny
            cargo-audit
            taplo
            nixfmt
            python3
            ruff
          ];
        };
        devShells.vpp = craneLib.devShell (
          nativeVpp
          // {
            packages = with pkgs; [
              cargo-hakari
              cargo-nextest
              python3
              ruff
            ];
          }
        );
      }
    ))
    // (
      let
        generatorKeys = [
          "topology"
          "routers"
          "degree"
          "seed"
          "p"
          "h"
          "levels"
        ];
        hasScenarioConflict =
          args:
          (args.scenario or null) != null && builtins.any (key: builtins.hasAttr key args) generatorKeys;
      in
      {
        nixosModules.spraypoint = import ./nix/module.nix;
        lib.mkSpraypointHoloVmTest =
          args:
          assert !(hasScenarioConflict args);
          import ./nix/tests/holo.nix (
            {
              pkgs = nixpkgs.legacyPackages.${args.system};
              package = self.packages.${args.system}.spraypointd;
              module = self.nixosModules.spraypoint;
            }
            // builtins.removeAttrs args [ "system" ]
          );
        lib.mkSpraypointVppVmTest =
          args:
          assert !(hasScenarioConflict args);
          import ./nix/tests/vpp-fabric.nix (
            {
              pkgs = nixpkgs.legacyPackages.${args.system};
              package = self.packages.${args.system}.spraypointd-vpp;
              vpp = self.packages.${args.system}.vpp;
              module = self.nixosModules.spraypoint;
            }
            // builtins.removeAttrs args [ "system" ]
          );
        lib.mkSpraypointFlowletVmTest =
          args:
          assert !(hasScenarioConflict args);
          import ./nix/tests/flowlet.nix (
            {
              pkgs = nixpkgs.legacyPackages.${args.system};
              package = self.packages.${args.system}.spraypointd;
              module = self.nixosModules.spraypoint;
              flowletBpf = self.packages.${args.system}.flowlet-bpf;
            }
            // builtins.removeAttrs args [ "system" ]
          );
        lib.mkSpraypointVmTest =
          args:
          assert builtins.elem (args.topologySource or "static") [
            "static"
            "holo"
          ];
          if (args.topologySource or "static") == "holo" then
            self.lib.mkSpraypointHoloVmTest (builtins.removeAttrs args [ "topologySource" ])
          else
            assert !(hasScenarioConflict args);
            import ./nix/tests/fabric.nix (
              {
                pkgs = nixpkgs.legacyPackages.${args.system};
                package = self.packages.${args.system}.spraypointd;
                module = self.nixosModules.spraypoint;
              }
              // builtins.removeAttrs args [
                "system"
                "topologySource"
              ]
            );
      }
    );
}
