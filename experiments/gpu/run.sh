#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
exec nix develop --impure --expr '
  let f = builtins.getFlake (toString ./.);
  in import ./experiments/gpu/shell.nix {
    pkgs = f.inputs.nixpkgs.legacyPackages.x86_64-linux;
  }
' -c "$@"
