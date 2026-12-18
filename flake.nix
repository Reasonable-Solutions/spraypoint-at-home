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
              ".github"
              "blog"
              ".ruff_cache"
              ".agents"
              ".codex"
              "analysis"
              "experiments"
              "lean"
              "haskell"
              "paper"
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
        leanSrc = pkgs.lib.cleanSourceWith {
          src = ./lean;
          filter = path: _type: !(pkgs.lib.hasInfix "/.lake" (toString path));
        };
        lean-proofs = pkgs.leanPackages.buildLakePackage {
          pname = "SpraypointProofs";
          version = "0.1.0";
          src = leanSrc;
          leanDeps = [ pkgs.leanPackages.mathlib ];
        };
        haskell-alacarte =
          pkgs.runCommand "spraypoint-haskell-alacarte"
            {
              nativeBuildInputs = [ pkgs.ghc ];
            }
            ''
              ghc -O2 -Wall -Werror -i${./haskell} -outputdir . -o alacarte-test ${./haskell/Main.hs}
              ./alacarte-test | tee "$out"
            '';
        paperTex = pkgs.texliveMedium.withPackages (
          ps: with ps; [
            acmart
            pgfplots
            booktabs
            microtype
            enumitem
            multirow
            latexmk
            libertine
            newtx
            inconsolata
            hyperxmp
            totpages
            environ
            trimspaces
            ncctools
            comment
            ifmtarg
            xstring
            cmap
            mmap
            preprint
            natbib
            upquote
          ]
        );
        mkPaper =
          name: entrypoint:
          pkgs.runCommand "spraypoint-${name}"
            {
              nativeBuildInputs = [
                paperTex
                pkgs.poppler-utils
              ];
            }
            ''
              cp -r ${./paper}/. .
              chmod -R u+w .
              export HOME="$(mktemp -d)"
              export TEXMFVAR="$HOME/.texmf-var"
              export SOURCE_DATE_EPOCH=1700000000
              latexmk -pdf -interaction=nonstopmode -halt-on-error ${entrypoint}.tex
              mkdir -p "$out"
              cp ${entrypoint}.pdf "$out/${name}.pdf"
              pdfinfo "$out/${name}.pdf" > "$out/pdfinfo.txt"
            '';
        paper-hotnets = mkPaper "hotnets-anon" "hotnets";
        paper-preprint = mkPaper "preprint" "preprint";
        paper-b-anon = mkPaper "paper-b-anon" "paper-b-anon";
        paper-b = mkPaper "paper-b" "paper-b";
        paper-chernoff-primer = mkPaper "chernoff-mm-primer" "chernoff-primer";
        paper-routing-primer = mkPaper "routing-primer" "routing-primer";
      in
      {
        packages = {
          blog =
            pkgs.runCommand "spraypoint-blog"
              {
                nativeBuildInputs = [
                  pkgs.mdbook
                  pkgs.mdbook-katex
                ];
              }
              ''
                mdbook build ${./blog} -d "$out"
                rm -f "$out/book.toml"
              '';
          blog-serve = pkgs.writeShellApplication {
            name = "spraypoint-blog-serve";
            runtimeInputs = [
              pkgs.mdbook
              pkgs.mdbook-katex
            ];
            text = ''exec mdbook serve ./blog --open "$@"'';
          };
          inherit
            spraypoint-sim
            lean-proofs
            haskell-alacarte
            paper-hotnets
            paper-preprint
            paper-b-anon
            paper-b
            paper-chernoff-primer
            paper-routing-primer
            ;
          spraypointd = spraypoint-sim;
          spraypoint-experiments = pkgs.writeShellApplication {
            name = "spraypoint-experiments";
            runtimeInputs = [
              pkgs.nauty
              pkgs.jujutsu
            ];
            text = ''exec ${spraypoint-sim}/bin/spraypoint-experiments "$@"'';
          };
          default = spraypoint-sim;
        }
        // pkgs.lib.optionalAttrs pkgs.stdenv.hostPlatform.isLinux {
          inherit vpp;
          flowlet-bpf = import ./nix/flowlet/flowlet-bpf.nix { inherit pkgs; };
          roce-bench = import ./nix/flowlet/roce-bench.nix { inherit pkgs; };
          flowlet-roce-smoke = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 16;
            degree = 6;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_ad"
              "spraypoint_nd4"
              "spraypoint"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 8192;
            profile = "roce-smoke";
            customName = "roce-smoke";
          };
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
          # Overnight sokk-02 campaigns (32-thread Xeon / 256 GB RAM).
          campaign-smoke-clos = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "clos";
            routers = 4;
            degree = 2;
            seed = 1;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            profile = "campaign-smoke-features";
            customName = "smoke-clos";
          };
          campaign-smoke-failure = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "cube";
            routers = 8;
            degree = 3;
            seed = 72555;
            p = 1;
            h = 1;
            levels = 1;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            failureAtMs = 1000;
            failureReconverge = true;
            durationMs = 3000;
            profile = "campaign-smoke-features";
            customName = "smoke-failure";
          };
          campaign-1-seed1 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            seed = 1;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-multiseed";
            customName = "c1-seed1";
          };
          campaign-1-seed3 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            seed = 3;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-multiseed";
            customName = "c1-seed3";
          };
          campaign-1-seed4 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            seed = 4;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-multiseed";
            customName = "c1-seed4";
          };
          campaign-1-seed5 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            seed = 5;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-multiseed";
            customName = "c1-seed5";
          };
          campaign-1-seed6 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            seed = 6;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-multiseed";
            customName = "c1-seed6";
          };
          campaign-2-expander-16 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 16;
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
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-topology";
            customName = "c2-expander-16";
          };
          campaign-2-clos-16-4 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "clos";
            routers = 16;
            degree = 4;
            seed = 1;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-topology";
            customName = "c2-clos-16-4";
          };
          campaign-2-clos-16-6 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "clos";
            routers = 16;
            degree = 6;
            seed = 1;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-topology";
            customName = "c2-clos-16-6";
          };
          campaign-2-fattree-k6 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "fat-tree";
            routers = 6;
            degree = 0;
            seed = 1;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-topology";
            customName = "c2-fattree-k6";
          };
          campaign-2-clos-32-6 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "clos";
            routers = 32;
            degree = 6;
            seed = 1;
            linkRateMbps = 15;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-scale";
            reps = 2;
            customName = "c2-clos-32-6";
          };
          campaign-3-scale-32 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 32;
            degree = 6;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            linkRateMbps = 15;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-scale";
            reps = 2;
            customName = "c3-scale-32";
          };
          campaign-3-scale-64 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 64;
            degree = 6;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            flowsPerPair = 2;
            linkRateMbps = 10;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1500;
            cores = 14;
            memorySize = 32768;
            diskSize = 16384;
            timeout = 14400;
            profile = "campaign-scale";
            customName = "c3-scale-64";
          };
          campaign-3-scale-128 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 128;
            degree = 6;
            seed = 1;
            p = 2;
            h = 2;
            levels = 2;
            flowsPerPair = 2;
            linkRateMbps = 10;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1500;
            cores = 24;
            memorySize = 98304;
            diskSize = 24576;
            timeout = 21600;
            profile = "campaign-scale";
            customName = "c3-scale-128";
          };
          campaign-4-fct-expander = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-fct";
            customName = "c4-fct-expander";
          };
          campaign-4-fct-clos = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "clos";
            routers = 16;
            degree = 4;
            seed = 1;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-fct";
            customName = "c4-fct-clos";
          };
          campaign-5-failure-16 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            failureAtMs = 3000;
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-failure";
            customName = "c5-failure-16";
          };
          campaign-5-failure-32 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 32;
            degree = 6;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            linkRateMbps = 15;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            failureAtMs = 3000;
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-failure";
            customName = "c5-failure-32";
          };
          campaign-6-aqm-ce250 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 250;
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-aqm-sweep";
            customName = "c6-aqm-ce250";
          };
          campaign-6-aqm-ce500 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 500;
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-aqm-sweep";
            customName = "c6-aqm-ce500";
          };
          campaign-6-aqm-ce1000 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-aqm-sweep";
            customName = "c6-aqm-ce1000";
          };
          campaign-6-aqm-ce2000 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 2000;
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-aqm-sweep";
            customName = "c6-aqm-ce2000";
          };
          campaign-6-aqm-codel = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-aqm-sweep";
            customName = "c6-aqm-codel";
          };
          campaign-6-bdp-100m = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            linkRateMbps = 100;
            linkDelayMs = 1;
            queueLimitBytes = 256000;
            ecn = true;
            ecnCeThresholdUs = 250;
            cores = 14;
            memorySize = 32768;
            timeout = 14400;
            profile = "campaign-high-bdp";
            customName = "c6-bdp-100m";
          };
          campaign-6-bdp-250m = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            linkRateMbps = 250;
            linkDelayMs = 1;
            queueLimitBytes = 512000;
            ecn = true;
            ecnCeThresholdUs = 150;
            cores = 14;
            memorySize = 32768;
            timeout = 14400;
            profile = "campaign-high-bdp";
            customName = "c6-bdp-250m";
          };
          campaign-7-deg4 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 32;
            degree = 4;
            seed = 1;
            p = 1;
            h = 2;
            levels = 1;
            linkRateMbps = 15;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-scale";
            reps = 2;
            customName = "c7-deg4";
          };
          campaign-7-deg8 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 32;
            degree = 8;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            linkRateMbps = 15;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-scale";
            reps = 2;
            customName = "c7-deg8";
          };
          campaign-8-wcmp-16 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 16;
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
            strategies = [
              "spraypoint_d4"
              "spraypoint_w8"
              "spraypoint"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-wcmp";
            customName = "c8-wcmp-16";
          };
          campaign-8-wcmp-fct-16 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 16;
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
            strategies = [
              "spraypoint_d4"
              "spraypoint_w8"
              "spraypoint"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-fct";
            reps = 2;
            customName = "c8-wcmp-fct-16";
          };
          campaign-8-wcmp-scale-32 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 32;
            degree = 6;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            linkRateMbps = 15;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_d4"
              "spraypoint_w8"
              "spraypoint"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-scale";
            reps = 2;
            customName = "c8-wcmp-scale-32";
          };
          campaign-9-sweep-16-d6 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 16;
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
            strategies = [
              "spraypoint_nd4"
              "spraypoint_nd2"
              "spraypoint_nd3"
              "spraypoint_nd6"
              "spraypoint_nd8"
              "spraypoint_nd16"
              "spraypoint_u252_d4"
              "spraypoint_d4"
              "spraypoint"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-decay-sweep";
            customName = "c9-sweep-16-d6";
          };
          campaign-9-sweep-32-d4 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 32;
            degree = 4;
            seed = 1;
            p = 1;
            h = 2;
            levels = 1;
            linkRateMbps = 15;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_nd4"
              "spraypoint_nd2"
              "spraypoint_nd3"
              "spraypoint_nd6"
              "spraypoint_nd8"
              "spraypoint_nd16"
              "spraypoint_u252_d4"
              "spraypoint_d4"
              "spraypoint"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-decay-sweep";
            customName = "c9-sweep-32-d4";
          };
          campaign-9-sweep-32-d6 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 32;
            degree = 6;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            linkRateMbps = 15;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_nd4"
              "spraypoint_nd2"
              "spraypoint_nd3"
              "spraypoint_nd6"
              "spraypoint_nd8"
              "spraypoint_nd16"
              "spraypoint_u252_d4"
              "spraypoint_d4"
              "spraypoint"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-decay-sweep";
            customName = "c9-sweep-32-d6";
          };
          campaign-9-sweep-32-d8 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 32;
            degree = 8;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            linkRateMbps = 15;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_nd4"
              "spraypoint_nd2"
              "spraypoint_nd3"
              "spraypoint_nd6"
              "spraypoint_nd8"
              "spraypoint_nd16"
              "spraypoint_u252_d4"
              "spraypoint_d4"
              "spraypoint"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-decay-sweep";
            customName = "c9-sweep-32-d8";
          };
          campaign-9-fct-norm-16 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 16;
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
            strategies = [
              "spraypoint_nd4"
              "spraypoint_nd3"
              "spraypoint_nd6"
              "spraypoint_nd8"
              "spraypoint_d4"
              "spraypoint"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-fct";
            reps = 2;
            customName = "c9-fct-norm-16";
          };
          campaign-9-seed1 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            seed = 1;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_nd4"
              "spraypoint_nd6"
              "spraypoint_d4"
              "spraypoint"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-multiseed";
            customName = "c9-seed1";
          };
          campaign-9-seed3 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            seed = 3;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_nd4"
              "spraypoint_nd6"
              "spraypoint_d4"
              "spraypoint"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-multiseed";
            customName = "c9-seed3";
          };
          campaign-9-seed4 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            seed = 4;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_nd4"
              "spraypoint_nd6"
              "spraypoint_d4"
              "spraypoint"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-multiseed";
            customName = "c9-seed4";
          };
          campaign-9-seed5 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            seed = 5;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_nd4"
              "spraypoint_nd6"
              "spraypoint_d4"
              "spraypoint"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-multiseed";
            customName = "c9-seed5";
          };
          campaign-9-seed6 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            seed = 6;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_nd4"
              "spraypoint_nd6"
              "spraypoint_d4"
              "spraypoint"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-multiseed";
            customName = "c9-seed6";
          };
          campaign-10-adaptive-phaseshift-16 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            seed = 1;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_ad"
              "spraypoint_ad12"
              "spraypoint_nd2"
              "spraypoint_nd4"
              "spraypoint_nd6"
              "spraypoint_nd16"
              "spraypoint"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 10800;
            profile = "campaign-phase-shift";
            customName = "c10-phaseshift-16";
          };
          campaign-10-adaptive-fct-16 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            seed = 1;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_ad"
              "spraypoint_ad12"
              "spraypoint_nd2"
              "spraypoint_nd4"
              "spraypoint_nd8"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-fct";
            customName = "c10-fct-16";
          };
          campaign-10-adaptive-32-d4 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 32;
            degree = 4;
            seed = 1;
            p = 1;
            h = 1;
            levels = 2;
            linkRateMbps = 15;
            linkDelayMs = 1;
            queueLimitBytes = 48000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_ad"
              "spraypoint_ad12"
              "spraypoint_nd2"
              "spraypoint_nd4"
              "spraypoint_nd16"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-decay-sweep";
            customName = "c10-32-d4";
          };
          campaign-10-adaptive-32-d6 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 32;
            degree = 6;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            linkRateMbps = 15;
            linkDelayMs = 1;
            queueLimitBytes = 48000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_ad"
              "spraypoint_ad12"
              "spraypoint_nd2"
              "spraypoint_nd4"
              "spraypoint_nd16"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-decay-sweep";
            customName = "c10-32-d6";
          };
          campaign-10-adaptive-32-d8 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 32;
            degree = 8;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            linkRateMbps = 15;
            linkDelayMs = 1;
            queueLimitBytes = 48000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_ad"
              "spraypoint_ad12"
              "spraypoint_nd2"
              "spraypoint_nd4"
              "spraypoint_nd16"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-decay-sweep";
            customName = "c10-32-d8";
          };
          campaign-10-adaptive-seed1 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            seed = 1;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_ad"
              "spraypoint_ad12"
              "spraypoint_nd2"
              "spraypoint_nd16"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-multiseed";
            customName = "c10-seed1";
          };
          campaign-10-adaptive-seed3 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            seed = 3;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_ad"
              "spraypoint_ad12"
              "spraypoint_nd2"
              "spraypoint_nd16"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-multiseed";
            customName = "c10-seed3";
          };
          campaign-10-adaptive-seed4 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            seed = 4;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_ad"
              "spraypoint_ad12"
              "spraypoint_nd2"
              "spraypoint_nd16"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-multiseed";
            customName = "c10-seed4";
          };
          campaign-11-roce-seed1 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 16;
            degree = 6;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_ad"
              "spraypoint_nd4"
              "spraypoint"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-roce";
            customName = "c11-roce-seed1";
          };
          campaign-11-roce-seed3 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 16;
            degree = 6;
            seed = 3;
            p = 2;
            h = 2;
            levels = 1;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_ad"
              "spraypoint_nd4"
              "spraypoint"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-roce";
            customName = "c11-roce-seed3";
          };
          campaign-11-roce-seed4 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 16;
            degree = 6;
            seed = 4;
            p = 2;
            h = 2;
            levels = 1;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_ad"
              "spraypoint_nd4"
              "spraypoint"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-roce";
            customName = "c11-roce-seed4";
          };
          campaign-11-roce-fct-16 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 16;
            degree = 6;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_ad"
              "spraypoint_nd4"
              "spraypoint"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-roce-fct";
            customName = "c11-roce-fct-16";
          };
          campaign-11-roce-32-d6 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 32;
            degree = 6;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            linkRateMbps = 15;
            linkDelayMs = 1;
            queueLimitBytes = 48000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_ad"
              "spraypoint_nd4"
              "spraypoint"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-roce";
            reps = 2;
            customName = "c11-roce-32-d6";
          };
          # Campaign 12 local KVM smoke derivations (4 pillars).
          campaign-12-smoke-radix-moe = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 24;
            degree = 12;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            flowsPerPair = 2;
            linkRateMbps = 20;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_adp"
              "spraypoint_ad"
              "spraypoint_nd16p"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 8192;
            timeout = 3600;
            profile = "roce-c12-smoke";
            customName = "c12-smoke-radix-moe";
          };
          campaign-12-smoke-levels2 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 32;
            degree = 4;
            seed = 1;
            p = 1;
            h = 1;
            levels = 2;
            flowsPerPair = 2;
            linkRateMbps = 15;
            linkDelayMs = 1;
            queueLimitBytes = 48000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_adp"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 8192;
            timeout = 3600;
            profile = "roce-c12-smoke";
            customName = "c12-smoke-levels2";
          };
          campaign-12-smoke-scale-64 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 64;
            degree = 8;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            flowsPerPair = 2;
            linkRateMbps = 15;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_adp"
              "spf_ecmp"
            ];
            cores = 12;
            memorySize = 12288;
            diskSize = 12288;
            timeout = 3600;
            profile = "roce-c12-smoke";
            customName = "c12-smoke-scale-64";
          };
          campaign-12-smoke-clos = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "clos";
            routers = 16;
            degree = 4;
            seed = 1;
            flowsPerPair = 2;
            linkRateMbps = 20;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            cores = 8;
            memorySize = 8192;
            timeout = 3600;
            profile = "roce-c12-smoke";
            customName = "c12-smoke-clos";
          };
          # Campaign 12 mega-scale RoCEv2 suite (Dual 96-core EPYC / 1.5 TiB RAM).
          campaign-12-radix-64-d16 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 64;
            degree = 16;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            flowsPerPair = 2;
            linkRateMbps = 15;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_adp"
              "spraypoint_ad"
              "spraypoint_nd16p"
              "spraypoint_nd16"
              "spf_ecmp"
            ];
            cores = 32;
            memorySize = 49152;
            diskSize = 16384;
            timeout = 21600;
            profile = "campaign-roce-radix";
            customName = "c12-radix-64-d16";
          };
          campaign-12-radix-128-d16 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 128;
            degree = 16;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            flowsPerPair = 2;
            linkRateMbps = 12;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_adp"
              "spraypoint_ad"
              "spraypoint_nd16p"
              "spraypoint_nd16"
              "spf_ecmp"
            ];
            cores = 48;
            memorySize = 98304;
            diskSize = 24576;
            timeout = 28800;
            profile = "campaign-roce-radix";
            customName = "c12-radix-128-d16";
          };
          campaign-12-radix-128-d32 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 128;
            degree = 32;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            flowsPerPair = 2;
            linkRateMbps = 10;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_adp"
              "spraypoint_ad"
              "spraypoint_nd16p"
              "spraypoint_nd16"
              "spf_ecmp"
            ];
            cores = 64;
            memorySize = 131072;
            diskSize = 32768;
            timeout = 28800;
            profile = "campaign-roce-radix";
            customName = "c12-radix-128-d32";
          };
          campaign-12-scale-64-d8 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 64;
            degree = 8;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            flowsPerPair = 2;
            linkRateMbps = 15;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_adp"
              "spraypoint_nd4p"
              "spf_ecmp"
            ];
            cores = 32;
            memorySize = 49152;
            diskSize = 16384;
            timeout = 21600;
            profile = "campaign-roce-scale";
            customName = "c12-scale-64-d8";
          };
          campaign-12-scale-128-d6 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 128;
            degree = 6;
            seed = 1;
            p = 2;
            h = 2;
            levels = 2;
            flowsPerPair = 2;
            linkRateMbps = 12;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_adp"
              "spraypoint_nd4p"
              "spf_ecmp"
            ];
            cores = 48;
            memorySize = 98304;
            diskSize = 24576;
            timeout = 28800;
            profile = "campaign-roce-scale";
            customName = "c12-scale-128-d6";
          };
          campaign-12-scale-128-d8 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 128;
            degree = 8;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            flowsPerPair = 2;
            linkRateMbps = 12;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_adp"
              "spraypoint_nd4p"
              "spf_ecmp"
            ];
            cores = 48;
            memorySize = 98304;
            diskSize = 24576;
            timeout = 28800;
            profile = "campaign-roce-scale";
            customName = "c12-scale-128-d8";
          };
          campaign-12-scale-256-d8 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 256;
            degree = 8;
            seed = 1;
            p = 2;
            h = 2;
            levels = 2;
            flowsPerPair = 2;
            linkRateMbps = 10;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_adp"
              "spraypoint_nd4p"
              "spf_ecmp"
            ];
            cores = 80;
            memorySize = 262144;
            diskSize = 32768;
            timeout = 36000;
            profile = "campaign-roce-scale";
            customName = "c12-scale-256-d8";
          };
          campaign-12-collectives-64 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 64;
            degree = 8;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            flowsPerPair = 2;
            linkRateMbps = 15;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_adp"
              "spraypoint_nd4p"
              "spf_ecmp"
            ];
            cores = 32;
            memorySize = 65536;
            diskSize = 16384;
            timeout = 21600;
            profile = "campaign-roce-collectives";
            customName = "c12-collectives-64";
          };
          campaign-12-collectives-128 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 128;
            degree = 8;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            flowsPerPair = 2;
            linkRateMbps = 12;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_adp"
              "spraypoint_nd4p"
              "spf_ecmp"
            ];
            cores = 64;
            memorySize = 131072;
            diskSize = 24576;
            timeout = 28800;
            profile = "campaign-roce-collectives";
            customName = "c12-collectives-128";
          };
          campaign-12-clos-64-8 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "clos";
            routers = 64;
            degree = 8;
            seed = 1;
            flowsPerPair = 2;
            linkRateMbps = 15;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            cores = 32;
            memorySize = 65536;
            diskSize = 16384;
            timeout = 21600;
            profile = "campaign-roce-scale";
            customName = "c12-clos-64-8";
          };
          campaign-12-clos-128-16 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "clos";
            routers = 128;
            degree = 16;
            seed = 1;
            flowsPerPair = 2;
            linkRateMbps = 12;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            cores = 64;
            memorySize = 131072;
            diskSize = 32768;
            timeout = 28800;
            profile = "campaign-roce-scale";
            customName = "c12-clos-128-16";
          };
          campaign-12-fattree-k8 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "fat-tree";
            routers = 8;
            degree = 0;
            seed = 1;
            flowsPerPair = 2;
            linkRateMbps = 15;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            cores = 32;
            memorySize = 65536;
            diskSize = 16384;
            timeout = 21600;
            profile = "campaign-roce-scale";
            customName = "c12-fattree-k8";
          };
          campaign-12-clos-collectives-64 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "clos";
            routers = 64;
            degree = 8;
            seed = 1;
            flowsPerPair = 2;
            linkRateMbps = 15;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            cores = 32;
            memorySize = 65536;
            diskSize = 16384;
            timeout = 21600;
            profile = "campaign-roce-collectives";
            customName = "c12-clos-collectives-64";
          };
          # Campaign 13 local Iso-Cost RoCEv2 showdown (8 -> 16 nodes, exact cable/port/CapEx tiers).
          campaign-13-isocost-sp-8-d4 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 8;
            degree = 4;
            seed = 1;
            p = 1;
            h = 1;
            levels = 1;
            flowsPerPair = 2;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_adp"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 8192;
            timeout = 7200;
            profile = "campaign-roce-isocost";
            customName = "c13-sp-8-d4";
          };
          campaign-13-isocost-clos-8-2 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "clos";
            routers = 8;
            degree = 2;
            seed = 1;
            flowsPerPair = 2;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            cores = 8;
            memorySize = 8192;
            timeout = 7200;
            profile = "campaign-roce-isocost";
            customName = "c13-clos-8-2";
          };
          campaign-13-isocost-sp-8-d6 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 8;
            degree = 6;
            seed = 1;
            p = 1;
            h = 1;
            levels = 1;
            flowsPerPair = 2;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_adp"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 8192;
            timeout = 7200;
            profile = "campaign-roce-isocost";
            customName = "c13-sp-8-d6";
          };
          campaign-13-isocost-clos-8-3 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "clos";
            routers = 8;
            degree = 3;
            seed = 1;
            flowsPerPair = 2;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            cores = 8;
            memorySize = 8192;
            timeout = 7200;
            profile = "campaign-roce-isocost";
            customName = "c13-clos-8-3";
          };
          campaign-13-isocost-fattree-k4 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "fat-tree";
            routers = 4;
            degree = 0;
            seed = 1;
            flowsPerPair = 2;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            cores = 8;
            memorySize = 8192;
            timeout = 7200;
            profile = "campaign-roce-isocost";
            customName = "c13-fattree-k4";
          };
          campaign-13-isocost-sp-16-d4 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 16;
            degree = 4;
            seed = 1;
            p = 1;
            h = 2;
            levels = 1;
            flowsPerPair = 2;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_adp"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 8192;
            timeout = 7200;
            profile = "campaign-roce-isocost";
            customName = "c13-sp-16-d4";
          };
          campaign-13-isocost-clos-16-2 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "clos";
            routers = 16;
            degree = 2;
            seed = 1;
            flowsPerPair = 2;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            cores = 8;
            memorySize = 8192;
            timeout = 7200;
            profile = "campaign-roce-isocost";
            customName = "c13-clos-16-2";
          };
          campaign-13-isocost-sp-16-d6 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 16;
            degree = 6;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            flowsPerPair = 2;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_adp"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 8192;
            timeout = 7200;
            profile = "campaign-roce-isocost";
            customName = "c13-sp-16-d6";
          };
          campaign-13-isocost-clos-16-3 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "clos";
            routers = 16;
            degree = 3;
            seed = 1;
            flowsPerPair = 2;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            cores = 8;
            memorySize = 8192;
            timeout = 7200;
            profile = "campaign-roce-isocost";
            customName = "c13-clos-16-3";
          };
          campaign-13-isocost-sp-16-d8 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 16;
            degree = 8;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            flowsPerPair = 2;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_adp"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 8192;
            timeout = 7200;
            profile = "campaign-roce-isocost";
            customName = "c13-sp-16-d8";
          };
          campaign-13-isocost-clos-16-4 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "clos";
            routers = 16;
            degree = 4;
            seed = 1;
            flowsPerPair = 2;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            cores = 8;
            memorySize = 8192;
            timeout = 7200;
            profile = "campaign-roce-isocost";
            customName = "c13-clos-16-4";
          };
          # Campaign 13D physical 1-hop Hamiltonian ring vs. wiring-blind ring (8 & 16 hosts).
          campaign-13-physring-sp-8-d4 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 8;
            degree = 4;
            seed = 1;
            p = 1;
            h = 1;
            levels = 1;
            flowsPerPair = 2;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_adp"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 8192;
            timeout = 3600;
            profile = "campaign-roce-physring";
            customName = "c13-pring-8-d4";
          };
          campaign-13-physring-sp-8-d6 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 8;
            degree = 6;
            seed = 1;
            p = 1;
            h = 1;
            levels = 1;
            flowsPerPair = 2;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_adp"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 8192;
            timeout = 3600;
            profile = "campaign-roce-physring";
            customName = "c13-pring-8-d6";
          };
          campaign-13-physring-sp-16-d4 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 16;
            degree = 4;
            seed = 1;
            p = 1;
            h = 2;
            levels = 1;
            flowsPerPair = 2;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_adp"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 8192;
            timeout = 3600;
            profile = "campaign-roce-physring";
            customName = "c13-pring-16-d4";
          };
          campaign-13-physring-sp-16-d6 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 16;
            degree = 6;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            flowsPerPair = 2;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_adp"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 8192;
            timeout = 3600;
            profile = "campaign-roce-physring";
            customName = "c13-pring-16-d6";
          };
          campaign-13-physring-sp-16-d8 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 16;
            degree = 8;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            flowsPerPair = 2;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_adp"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 8192;
            timeout = 3600;
            profile = "campaign-roce-physring";
            customName = "c13-pring-16-d8";
          };
          # Campaign 14 pluggable PointingDAG showdown on sokk-02:
          # WaypointRings (spraypoint_adp) vs. ShortestPathDag (spray_spf_adp) vs.
          # Slack1Dag (spray_slack1_adp) vs. spf_ecmp across TCP/MPTCP and RoCEv2.
          campaign-14-dag-tcp-16-d6 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 16;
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
            strategies = [
              "spraypoint_adp"
              "spray_spf_adp"
              "spray_slack1_adp"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-phase-shift";
            customName = "c14-dag-tcp-16-d6";
          };
          campaign-14-dag-tcp-fct-16 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 16;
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
            strategies = [
              "spraypoint_adp"
              "spray_spf_adp"
              "spray_slack1_adp"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-fct";
            customName = "c14-dag-tcp-fct-16";
          };
          campaign-14-dag-tcp-32-d6 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 32;
            degree = 6;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            linkRateMbps = 15;
            linkDelayMs = 1;
            queueLimitBytes = 48000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_adp"
              "spray_spf_adp"
              "spray_slack1_adp"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-decay-sweep";
            customName = "c14-dag-tcp-32-d6";
          };
          campaign-14-dag-tcp-32-d8 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 32;
            degree = 8;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            linkRateMbps = 15;
            linkDelayMs = 1;
            queueLimitBytes = 48000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_adp"
              "spray_spf_adp"
              "spray_slack1_adp"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-decay-sweep";
            customName = "c14-dag-tcp-32-d8";
          };
          campaign-14-dag-roce-16-d6 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 16;
            degree = 6;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            flowsPerPair = 2;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_adp"
              "spray_spf_adp"
              "spray_slack1_adp"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-roce-isocost";
            customName = "c14-dag-roce-16-d6";
          };
          campaign-14-dag-roce-16-d8 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 16;
            degree = 8;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            flowsPerPair = 2;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_adp"
              "spray_spf_adp"
              "spray_slack1_adp"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-roce-isocost";
            customName = "c14-dag-roce-16-d8";
          };
          campaign-14-dag-roce-32-d6 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 32;
            degree = 6;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            flowsPerPair = 2;
            linkRateMbps = 15;
            linkDelayMs = 1;
            queueLimitBytes = 48000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_adp"
              "spray_spf_adp"
              "spray_slack1_adp"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-roce";
            reps = 2;
            customName = "c14-dag-roce-32-d6";
          };
          campaign-14-dag-clos-16-4 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "clos";
            routers = 16;
            degree = 4;
            seed = 1;
            flowsPerPair = 2;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spray_spf_adp"
              "spray_slack1_adp"
              "spf_ecmp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-roce-isocost";
            customName = "c14-dag-clos-16-4";
          };
          # Campaign 15: Extended PointingDAG Zoo real-kernel showdown
          # (BalancedSpfDag, MARA-MC, HarmonicDag, SrlgDiverseDag vs WaypointRings & Slack1Dag).
          campaign-15-zoo-roce-32-d6 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 32;
            degree = 6;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            flowsPerPair = 2;
            linkRateMbps = 15;
            linkDelayMs = 1;
            queueLimitBytes = 48000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_adp"
              "spray_slack1_adp"
              "spray_bal_adp"
              "spray_mara_adp"
              "spray_harm_adp"
              "spray_srlg_adp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-roce";
            reps = 2;
            customName = "c15-zoo-roce-32-d6";
          };
          campaign-15-zoo-tcp-32-d8 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 32;
            degree = 8;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            linkRateMbps = 15;
            linkDelayMs = 1;
            queueLimitBytes = 48000;
            ecn = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_adp"
              "spray_slack1_adp"
              "spray_bal_adp"
              "spray_mara_adp"
              "spray_harm_adp"
              "spray_srlg_adp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-decay-sweep";
            customName = "c15-zoo-tcp-32-d8";
          };
          campaign-15-zoo-roce-16-d6 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 16;
            degree = 6;
            seed = 1;
            p = 2;
            h = 2;
            levels = 1;
            flowsPerPair = 2;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            strategies = [
              "spraypoint_adp"
              "spray_slack1_adp"
              "spray_bal_adp"
              "spray_mara_adp"
              "spray_harm_adp"
              "spray_srlg_adp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-roce-isocost";
            customName = "c15-zoo-roce-16-d6";
          };
          campaign-15-zoo-fail-16-d6 = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "regular";
            routers = 16;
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
            strategies = [
              "spraypoint_adp"
              "spray_slack1_adp"
              "spray_bal_adp"
              "spray_mara_adp"
              "spray_harm_adp"
              "spray_srlg_adp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-failure";
            customName = "c15-zoo-fail-16-d6";
          };
          # Campaign 16: Damaged Clos & Fat-Tree vs Google WCMP (Zhou et al., EuroSys 2014)
          # Real-kernel RoCEv2 Ring/MoE/elephants comparing SPF-ECMP, tier-based WCMP,
          # hop-only SprayPoint, and tier-free CapacityHopDecay (WCMP + loop-free valleys).
          campaign-16-wcmp-clos-16-4-disjoint = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "clos";
            routers = 16;
            degree = 4;
            seed = 1;
            flowsPerPair = 2;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            downLinks = [
              [
                0
                17
              ]
              [
                1
                16
              ]
              [
                2
                19
              ]
              [
                3
                18
              ]
              [
                4
                17
              ]
              [
                5
                16
              ]
              [
                6
                19
              ]
              [
                7
                18
              ]
            ];
            strategies = [
              "wcmp"
              "spf_ecmp"
              "spray_spf_adp"
              "spray_spf_cap_d2"
              "spray_spf_cap_d4"
              "spray_spf_cap_adp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-roce-isocost";
            customName = "c16-wcmp-clos-16-4";
          };
          campaign-16-wcmp-fattree-k4-dmg = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "fat-tree";
            routers = 4;
            degree = 0;
            seed = 1;
            flowsPerPair = 2;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            downLinks = [
              [
                6
                0
              ]
              [
                11
                2
              ]
              [
                14
                1
              ]
              [
                19
                3
              ]
            ];
            strategies = [
              "wcmp"
              "spf_ecmp"
              "spray_spf_adp"
              "spray_spf_cap_d2"
              "spray_spf_cap_d4"
              "spray_spf_cap_adp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-roce-isocost";
            customName = "c16-wcmp-ft-k4";
          };
          campaign-16-wcmp-fattree-k6-dmg = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "fat-tree";
            routers = 6;
            degree = 0;
            seed = 1;
            flowsPerPair = 2;
            linkRateMbps = 20;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            downLinks = [
              [
                12
                0
              ]
              [
                12
                1
              ]
              [
                19
                3
              ]
              [
                26
                6
              ]
              [
                30
                2
              ]
              [
                37
                4
              ]
            ];
            strategies = [
              "wcmp"
              "spf_ecmp"
              "spray_spf_adp"
              "spray_spf_cap_d2"
              "spray_spf_cap_adp"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-roce-isocost";
            customName = "c16-wcmp-ft-k6";
          };
          # Campaign 17: Chernoff-Sketch WCMP & SprayPoint on Damaged Clos / Fat-Tree (RoCEv2)
          # Real-kernel RoCEv2 Ring/MoE/Skewed-Perm/Mixed-FCT comparing Google WCMP, SPF-ECMP,
          # tier-free CapacityHopDecay, and zero-hyperparameter Chernoff-Sketch (exact + ±25% noisy).
          campaign-17-chernoff-clos-16-4-dmg = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "clos";
            routers = 16;
            degree = 4;
            seed = 1;
            flowsPerPair = 2;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            downLinks = [
              [
                0
                17
              ]
              [
                1
                16
              ]
              [
                2
                19
              ]
              [
                3
                18
              ]
              [
                4
                17
              ]
              [
                5
                16
              ]
              [
                6
                19
              ]
              [
                7
                18
              ]
            ];
            strategies = [
              "wcmp"
              "spf_ecmp"
              "spray_spf_cap_d2"
              "wcmp_chernoff"
              "spray_spf_chernoff"
              "spray_spf_chernoff_noisy"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-roce-isocost";
            customName = "c17-ch-clos-16-4";
          };
          campaign-17-chernoff-fattree-k4-dmg = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "fat-tree";
            routers = 4;
            degree = 0;
            seed = 1;
            flowsPerPair = 2;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            downLinks = [
              [
                6
                0
              ]
              [
                11
                2
              ]
              [
                14
                1
              ]
              [
                19
                3
              ]
            ];
            strategies = [
              "wcmp"
              "spf_ecmp"
              "spray_spf_cap_d2"
              "wcmp_chernoff"
              "spray_spf_chernoff"
              "spray_spf_chernoff_noisy"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-roce-isocost";
            customName = "c17-ch-ft-k4";
          };
          campaign-17-chernoff-fattree-k6-dmg = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "fat-tree";
            routers = 6;
            degree = 0;
            seed = 1;
            flowsPerPair = 2;
            linkRateMbps = 20;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            downLinks = [
              [
                12
                0
              ]
              [
                12
                1
              ]
              [
                19
                3
              ]
              [
                26
                6
              ]
              [
                30
                2
              ]
              [
                37
                4
              ]
            ];
            strategies = [
              "wcmp"
              "spf_ecmp"
              "spray_spf_cap_d2"
              "wcmp_chernoff"
              "spray_spf_chernoff"
              "spray_spf_chernoff_noisy"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 14400;
            profile = "campaign-roce-isocost";
            customName = "c17-ch-ft-k6";
          };
          campaign-17b-elastic-clos-16-4-dmg = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "clos";
            routers = 16;
            degree = 4;
            seed = 1;
            flowsPerPair = 2;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            downLinks = [
              [
                0
                17
              ]
              [
                1
                16
              ]
              [
                2
                19
              ]
              [
                3
                18
              ]
              [
                4
                17
              ]
              [
                5
                16
              ]
              [
                6
                19
              ]
              [
                7
                18
              ]
            ];
            strategies = [
              "wcmp"
              "spray_spf_cap_d2"
              "wcmp_chernoff"
              "spray_spf_chernoff"
            ];
            cores = 8;
            memorySize = 12288;
            timeout = 3600;
            profile = "campaign-roce-c17-elastic";
            customName = "c17b-el-clos-16-4";
          };
          campaign-17b-elastic-fattree-k4-dmg = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "fat-tree";
            routers = 4;
            degree = 0;
            seed = 1;
            flowsPerPair = 2;
            linkRateMbps = 25;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            downLinks = [
              [
                6
                0
              ]
              [
                11
                2
              ]
              [
                14
                1
              ]
              [
                19
                3
              ]
            ];
            strategies = [
              "wcmp"
              "spray_spf_cap_d2"
              "wcmp_chernoff"
              "spray_spf_chernoff"
            ];
            cores = 8;
            memorySize = 12288;
            timeout = 3600;
            profile = "campaign-roce-c17-elastic";
            customName = "c17b-el-ft-k4";
          };
          campaign-17b-elastic-fattree-k6-dmg = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "fat-tree";
            routers = 6;
            degree = 0;
            seed = 1;
            flowsPerPair = 2;
            linkRateMbps = 20;
            linkDelayMs = 1;
            queueLimitBytes = 64000;
            ecn = true;
            roce = true;
            ecnCeThresholdUs = 1000;
            downLinks = [
              [
                12
                0
              ]
              [
                12
                1
              ]
              [
                19
                3
              ]
              [
                26
                6
              ]
              [
                30
                2
              ]
              [
                37
                4
              ]
            ];
            strategies = [
              "wcmp"
              "spray_spf_cap_d2"
              "wcmp_chernoff"
              "spray_spf_chernoff"
            ];
            cores = 8;
            memorySize = 16384;
            timeout = 3600;
            profile = "campaign-roce-c17-elastic";
            customName = "c17b-el-ft-k6";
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
        apps.blog = flake-utils.lib.mkApp { drv = self.packages.${system}.blog-serve; };
        apps.default = flake-utils.lib.mkApp { drv = spraypoint-sim; };
        apps.experiments = flake-utils.lib.mkApp { drv = self.packages.${system}.spraypoint-experiments; };
        formatter = pkgs.nixfmt-tree;
        checks = {
          inherit
            spraypoint-sim
            lean-proofs
            haskell-alacarte
            paper-hotnets
            paper-preprint
            paper-b-anon
            paper-b
            paper-chernoff-primer
            paper-routing-primer
            ;
          regime =
            pkgs.runCommand "spraypoint-regime"
              {
                nativeBuildInputs = [
                  (pkgs.python3.withPackages (ps: [
                    ps.scipy
                    ps.networkx
                    ps.blake3
                    ps.pyarrow
                  ]))
                ];
              }
              ''
                export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
                PYTHONPATH=${./analysis} python -m unittest discover -s ${./analysis} -p test_regime.py
                touch "$out"
              '';
          failure-transfer =
            pkgs.runCommand "spraypoint-failure-transfer"
              {
                nativeBuildInputs = [
                  (pkgs.python3.withPackages (ps: [
                    ps.scipy
                    ps.networkx
                    ps.blake3
                  ]))
                ];
              }
              ''
                PYTHONPATH=${./analysis} python -m unittest discover -s ${./analysis} -p 'test_failure_*.py'
                touch "$out"
              '';
          training-uncertainty =
            pkgs.runCommand "spraypoint-training-uncertainty"
              {
                nativeBuildInputs = [
                  (pkgs.python3.withPackages (ps: [
                    ps.scipy
                    ps.networkx
                  ]))
                ];
              }
              ''
                PYTHONPATH=${./analysis} python -m unittest discover -s ${./analysis} -p test_training_uncertainty.py
                touch "$out"
              '';
          maximum-calibration =
            pkgs.runCommand "spraypoint-maximum-calibration"
              {
                nativeBuildInputs = [
                  (pkgs.python3.withPackages (ps: [
                    ps.scipy
                    ps.networkx
                  ]))
                ];
              }
              ''
                PYTHONPATH=${./analysis} python -m unittest discover -s ${./analysis} -p test_maximum_calibration.py
                touch "$out"
              '';
          joint-maximum =
            pkgs.runCommand "spraypoint-joint-maximum" { nativeBuildInputs = [ pkgs.python3 ]; }
              ''
                PYTHONPATH=${./analysis} python -m unittest discover -s ${./analysis} -p test_joint_maximum.py
                touch "$out"
              '';
          allocation-oracle =
            pkgs.runCommand "spraypoint-allocation-oracle"
              {
                nativeBuildInputs = [
                  (pkgs.python3.withPackages (ps: [
                    ps.networkx
                    ps.scipy
                  ]))
                ];
              }
              ''
                PYTHONPATH=${./analysis} python -m unittest discover -s ${./analysis} -p test_allocation_bound.py
                touch "$out"
              '';
          allocation-weights =
            pkgs.runCommand "spraypoint-allocation-weights"
              {
                nativeBuildInputs = [
                  (pkgs.python3.withPackages (ps: [
                    ps.networkx
                    ps.scipy
                    ps.blake3
                    ps.clarabel
                  ]))
                ];
              }
              ''
                PYTHONPATH=${./analysis} python -m unittest discover -s ${./analysis} -p test_allocation_weights.py
                touch "$out"
              '';
          allocation-variance =
            pkgs.runCommand "spraypoint-allocation-variance"
              {
                nativeBuildInputs = [
                  (pkgs.python3.withPackages (ps: [
                    ps.networkx
                    ps.scipy
                    ps.blake3
                    ps.clarabel
                  ]))
                ];
              }
              ''
                PYTHONPATH=${./analysis} python -m unittest discover -s ${./analysis} -p test_allocation_variance.py
                touch "$out"
              '';
          allocation-selective =
            pkgs.runCommand "spraypoint-allocation-selective"
              {
                nativeBuildInputs = [
                  (pkgs.python3.withPackages (ps: [
                    ps.networkx
                    ps.scipy
                    ps.blake3
                    ps.clarabel
                  ]))
                ];
              }
              ''
                PYTHONPATH=${./analysis} python -m unittest discover -s ${./analysis} -p test_allocation_selective.py
                touch "$out"
              '';
          allocation-iterated =
            pkgs.runCommand "spraypoint-allocation-iterated"
              {
                nativeBuildInputs = [
                  (pkgs.python3.withPackages (ps: [
                    ps.networkx
                    ps.scipy
                    ps.blake3
                    ps.clarabel
                  ]))
                ];
              }
              ''
                PYTHONPATH=${./analysis} python -m unittest discover -s ${./analysis} -p test_allocation_iterated.py
                touch "$out"
              '';
          chernoff-cdn-trace =
            pkgs.runCommand "spraypoint-chernoff-cdn-trace"
              {
                nativeBuildInputs = [
                  (pkgs.python3.withPackages (ps: [
                    ps.numpy
                    ps.scipy
                  ]))
                ];
              }
              ''
                export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
                PYTHONPATH=${./analysis} python -m unittest discover -s ${./analysis} -p test_chernoff_cdn_trace.py
                touch "$out"
              '';
          chernoff-moe-llm-trace =
            pkgs.runCommand "spraypoint-chernoff-moe-llm-trace"
              {
                nativeBuildInputs = [
                  (pkgs.python3.withPackages (ps: [
                    ps.numpy
                    ps.scipy
                  ]))
                ];
              }
              ''
                export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
                PYTHONPATH=${./analysis} python -m unittest discover -s ${./analysis} -p test_chernoff_moe_llm_trace.py
                touch "$out"
              '';
          graph-reference =
            pkgs.runCommand "spraypoint-graph-reference"
              {
                nativeBuildInputs = [
                  pkgs.nauty
                  (pkgs.python3.withPackages (ps: [ ps.networkx ]))
                ];
              }
              ''
                python ${./scripts/check-graph-reference.py} --binary ${spraypoint-sim}/bin/spraypoint-experiments > "$out"
              '';
          tests = craneLib.cargoNextest (
            withArtifacts
            // nativeVpp
            // {
              cargoExtraArgs = "--all-features";
              nativeBuildInputs = [ pkgs.nauty ];
            }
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
          blog = self.packages.${system}.blog;
        }
        // pkgs.lib.optionalAttrs pkgs.stdenv.hostPlatform.isLinux {
          flowlet-bpf = self.packages.${system}.flowlet-bpf;
          roce-bench = self.packages.${system}.roce-bench;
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
          vm-flowlet-wcmp-smoke = self.lib.mkSpraypointFlowletVmTest {
            inherit system;
            topology = "cube";
            routers = 8;
            degree = 3;
            seed = 72555;
            p = 1;
            h = 1;
            levels = 1;
            smoke = true;
            strategies = [
              "spraypoint_ad"
              "spray_spf_ad"
              "spray_slack1_ad"
              "spraypoint_nd4"
              "spraypoint_d4"
              "spraypoint_w8"
              "spraypoint"
              "spf_ecmp"
            ];
            customName = "wcmp-smoke";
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
          inherit lean-proofs haskell-alacarte;
        };
        devShells.default = craneLib.devShell {
          packages = with pkgs; [
            cargo-hakari
            cargo-nextest
            cargo-deny
            cargo-audit
            taplo
            nixfmt
            nauty
            leanPackages.lean4
            (python3.withPackages (ps: [
              ps.networkx
              ps.scipy
              ps.blake3
              ps.clarabel
              ps.pyarrow
            ]))
            ruff
          ];
        };
        devShells.lean = pkgs.mkShell {
          inputsFrom = [ lean-proofs ];
          packages = [ pkgs.leanPackages.lean4 ];
        };
        devShells.vpp = craneLib.devShell (
          nativeVpp
          // {
            packages = with pkgs; [
              cargo-hakari
              cargo-nextest
              nauty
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
              roceBench = self.packages.${args.system}.roce-bench;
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
