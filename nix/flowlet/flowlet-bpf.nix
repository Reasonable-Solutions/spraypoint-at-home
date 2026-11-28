{ pkgs }:
pkgs.runCommand "spraypoint-flowlet-bpf"
  {
    nativeBuildInputs = [
      pkgs.llvmPackages.clang-unwrapped
      pkgs.llvmPackages.llvm
    ];
  }
  ''
    mkdir -p "$out"
    clang -target bpf -O2 -g \
      -Wall -Wextra -Werror \
      -I${pkgs.linuxHeaders}/include \
      -I${pkgs.libbpf}/include \
      -c ${./flowlet.bpf.c} \
      -o "$out/flowlet.bpf.o"
    llvm-objdump -h "$out/flowlet.bpf.o" > "$out/sections.txt"
  ''
