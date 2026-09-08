{
  pkgs,
  package,
  module,
  flowletBpf,
  roceBench ? null,
  scenario ? null,
  topology ? "regular",
  routers ? 16,
  degree ? 6,
  seed ? 1,
  p ? 2,
  h ? 2,
  levels ? 1,
  flowsPerPair ? (if routers >= 64 then 2 else 64),
  linkRateMbps ? 100,
  linkDelayMs ? 1,
  queueLimitBytes ? 200000,
  memorySize ? 4096,
  cores ? 4,
  diskSize ? 8192,
  timeout ? 3600,
  smoke ? false,
  profile ? (if smoke then "smoke" else "full"),
  ecn ? false,
  roce ? false,
  ecnCeThresholdUs ? null,
  strategies ? null,
  reps ? null,
  durationMs ? null,
  failureAtMs ? null,
  failureReconverge ? null,
  downLinks ? null,
  tcpCcs ? null,
  customName ? null,
}:
let
  lib = pkgs.lib;
  supplied = if scenario == null then null else builtins.fromJSON (builtins.readFile scenario);
  routerCount =
    if topology == "clos" then
      routers + degree
    else if topology == "fat-tree" then
      (routers * routers * 5) / 4
    else
      routers;
  ids =
    if supplied == null then lib.range 0 (routerCount - 1) else map (r: r.id) supplied.topology.routers;
  spec = pkgs.writeText "spraypoint-flowlet-spec.json" (
    builtins.toJSON {
      source =
        if scenario == null then
          {
            kind = "generated";
            inherit
              topology
              routers
              degree
              seed
              p
              h
              levels
              ;
          }
        else
          {
            kind = "scenario";
            path = toString scenario;
          };
      flows_per_pair = flowsPerPair;
      check_failures = false;
    }
  );
  fixture = pkgs.runCommand "spraypoint-flowlet-fixture-${toString (builtins.length ids)}" { } ''
    ${package}/bin/spraypoint-fixture build ${spec} "$out"
  '';
  config = pkgs.writeText "spraypoint-flowlet-config.json" (
    builtins.toJSON (
      {
        inherit
          linkRateMbps
          linkDelayMs
          queueLimitBytes
          smoke
          profile
          ecn
          roce
          ;
        bpfObject = "${flowletBpf}/flowlet.bpf.o";
      }
      // lib.optionalAttrs (ecnCeThresholdUs != null) { inherit ecnCeThresholdUs; }
      // lib.optionalAttrs (strategies != null) { inherit strategies; }
      // lib.optionalAttrs (reps != null) { inherit reps; }
      // lib.optionalAttrs (durationMs != null) { inherit durationMs; }
      // lib.optionalAttrs (failureAtMs != null) { inherit failureAtMs; }
      // lib.optionalAttrs (failureReconverge != null) { inherit failureReconverge; }
      // lib.optionalAttrs (downLinks != null) { inherit downLinks; }
      // lib.optionalAttrs (tcpCcs != null) { inherit tcpCcs; }
    )
  );
  name =
    if customName != null then
      "spraypoint-flowlet-${customName}"
    else if profile == "smoke" then
      "spraypoint-flowlet-smoke"
    else if profile == "full" then
      "spraypoint-flowlet-${topology}-${toString (builtins.length ids)}"
    else
      "spraypoint-flowlet-${topology}-${toString (builtins.length ids)}-${profile}";
in
pkgs.testers.runNixOSTest {
  inherit name;
  globalTimeout = timeout;
  requiredFeatures.kvm = true;
  qemu.forceAccel = true;
  nodes.machine =
    { ... }:
    {
      imports = [ module ];
      boot.kernelPackages = pkgs.linuxPackages_latest;
      boot.kernelModules = [
        "tcp_bbr"
        "tcp_dctcp"
        "sch_fq"
        "sch_fq_codel"
      ]
      ++ lib.optionals roce [
        "ib_uverbs"
        "rdma_rxe"
      ];
      boot.kernel.sysctl = {
        "fs.inotify.max_user_instances" = 8192;
        "fs.inotify.max_user_watches" = 262144;
        "fs.file-max" = 2097152;
        "kernel.pid_max" = 4194304;
        "kernel.threads-max" = 1048576;
        "net.ipv4.neigh.default.gc_thresh1" = 8192;
        "net.ipv4.neigh.default.gc_thresh2" = 32768;
        "net.ipv4.neigh.default.gc_thresh3" = 65536;
        "net.core.netdev_max_backlog" = 16384;
        "net.core.somaxconn" = 4096;
      };
      virtualisation = {
        inherit memorySize cores diskSize;
      };
      services.spraypoint = {
        inherit package;
        instances = builtins.listToAttrs (
          map (
            id:
            lib.nameValuePair "r${toString id}" {
              configFile = "/etc/spraypoint-r${toString id}.json";
              networkNamespacePath = "/run/netns/r${toString id}";
              autoStart = false;
            }
          ) ids
        );
      };
      environment.systemPackages = [
        package
        pkgs.iproute2
        pkgs.bpftools
        pkgs.ethtool
        pkgs.iperf3
        pkgs.tcpdump
        pkgs.python3
      ]
      ++ lib.optionals roce ([ pkgs.rdma-core ] ++ lib.optional (roceBench != null) roceBench);
      environment.etc."spraypoint-fixture".source = fixture;
      environment.etc."spraypoint-flowlet-config.json".source = config;
      environment.etc."spraypoint-vm".source = ./.;
      environment.etc."libibverbs.d" = lib.mkIf roce {
        source = "${pkgs.rdma-core}/etc/libibverbs.d";
      };
    };
  testScript = ''
    from datetime import timedelta
    start_all()
    machine.wait_for_unit("multi-user.target")
    machine.succeed("mkdir -p /tmp/spraypoint-results")
    try:
        machine.succeed(
            "python /etc/spraypoint-vm/flowlet.py /etc/spraypoint-fixture /etc/spraypoint-flowlet-config.json",
            timeout=timedelta(seconds=${toString (timeout - 60)}),
        )
    finally:
        machine.execute("journalctl --no-pager > /tmp/spraypoint-results/journal.log")
        machine.copy_from_machine("/tmp/spraypoint-results", "results")
  '';
}
