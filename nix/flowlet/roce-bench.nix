{ pkgs }:
pkgs.stdenv.mkDerivation {
  pname = "spraypoint-roce-bench";
  version = "0.1.0";
  dontUnpack = true;
  buildInputs = [
    pkgs.rdma-core
    pkgs.jansson
  ];
  buildPhase = ''
    $CC -std=gnu11 -O2 -g \
      -Wall -Wextra -Werror \
      ${./roce_bench.c} \
      -libverbs -ljansson -lpthread \
      -o spraypoint-roce-bench
  '';
  installPhase = ''
    install -Dm755 spraypoint-roce-bench "$out/bin/spraypoint-roce-bench"
  '';
}
