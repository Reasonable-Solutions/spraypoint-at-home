{
  pkgs,
  package,
  module,
  scenario ? null,
  topology ? "cube",
  routers ? 8,
  degree ? 3,
  seed ? 72555,
  p ? 1,
  h ? 1,
  levels ? 1,
  flowsPerPair ? 256,
  memorySize ? 4096,
  cores ? 4,
  diskSize ? 8192,
  timeout ? 3600,
  smoke ? false,
}:
let
  lib = pkgs.lib;
  supplied = if scenario == null then null else builtins.fromJSON (builtins.readFile scenario);
  ids =
    if supplied == null then lib.range 0 (routers - 1) else map (r: r.id) supplied.topology.routers;
  spec = pkgs.writeText "spraypoint-vm-spec.json" (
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
    }
  );
  fixture = pkgs.runCommand "spraypoint-fixture-${toString (builtins.length ids)}" { } ''
    ${package}/bin/spraypoint-fixture build ${spec} "$out"
  '';
  name =
    if smoke then "spraypoint-backend-smoke" else "spraypoint-fabric-${toString (builtins.length ids)}";
in
pkgs.testers.runNixOSTest {
  inherit name;
  globalTimeout = timeout;
  requiredFeatures.kvm = true;
  qemu.forceAccel = true;
  nodes.machine = { ... }: {
    imports = [ module ];
    boot.kernelPackages = pkgs.linuxPackages_latest;
    virtualisation = { inherit memorySize cores diskSize; };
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
      pkgs.tcpdump
      pkgs.python3
    ];
    environment.etc."spraypoint-fixture".source = fixture;
    environment.etc."spraypoint-vm".source = ./.;
  };
  testScript = ''
    from datetime import timedelta
    start_all()
    machine.wait_for_unit("multi-user.target")
    machine.succeed("mkdir -p /tmp/spraypoint-results")
    try:
        machine.succeed("python /etc/spraypoint-vm/fabric.py /etc/spraypoint-fixture ${lib.optionalString smoke "--smoke"}", timeout=timedelta(seconds=${toString (timeout - 60)}))
    finally:
        machine.execute("journalctl --no-pager > /tmp/spraypoint-results/journal.log")
        machine.copy_from_machine("/tmp/spraypoint-results", "results")
  '';
}
