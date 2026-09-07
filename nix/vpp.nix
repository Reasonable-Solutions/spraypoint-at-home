{ pkgs }:
let
  # System DPDK loads all packaged mempool PMDs: 26.03 fills its 16-slot
  # registry before VPP can register "vpp" and "vpp-no-cache". This constant
  # changes a shared struct, so rebuild both DPDK and VPP with the same header.
  dpdk = pkgs.dpdk.overrideAttrs (old: {
    postPatch = (old.postPatch or "") + ''
      substituteInPlace lib/mempool/rte_mempool.h \
        --replace-fail '#define RTE_MEMPOOL_MAX_OPS_IDX 16' '#define RTE_MEMPOOL_MAX_OPS_IDX 32'
    '';
  });
in
# VPP 26.02 relies on a transitive limits.h include in tap.c. The pinned
# toolchain exposes the missing include; keep the correction local and explicit.
(pkgs.vpp.override { inherit dpdk; }).overrideAttrs (old: {
  # Upstream exposes setters only; reconciliation needs live hash read-back.
  patches = (old.patches or [ ]) ++ [ ./vpp-flow-hash.patch ];
  postPatch = (old.postPatch or "") + ''
    mkdir -p plugins/spraypoint_isis
    cp ${./vpp-isis.c} plugins/spraypoint_isis/isis.c
    cp ${./vpp-isis-validate.h} plugins/spraypoint_isis/vpp-isis-validate.h
    cp ${./vpp-isis.CMakeLists.txt} plugins/spraypoint_isis/CMakeLists.txt
    substituteInPlace plugins/tap/tap.c \
      --replace-fail '#include <tap/internal.h>' '#include <tap/internal.h>
    #include <limits.h>'
    substituteInPlace plugins/dpdk/buffer.c \
      --replace-fail '  rte_mempool_register_ops (&ops);' \
      '  if (rte_mempool_register_ops (&ops) < 0)
        return clib_error_return (0, "failed to register DPDK mempool ops %s", ops.name);' \
      --replace-fail '  rte_mempool_set_ops_byname (mp, "vpp", NULL);' \
      '  if (rte_mempool_set_ops_byname (mp, "vpp", NULL) < 0)
        return clib_error_return (0, "failed to select vpp DPDK mempool ops");' \
      --replace-fail '  rte_mempool_set_ops_byname (nmp, "vpp-no-cache", NULL);' \
      '  if (rte_mempool_set_ops_byname (nmp, "vpp-no-cache", NULL) < 0)
        return clib_error_return (0, "failed to select vpp-no-cache DPDK mempool ops");'
  '';
})
