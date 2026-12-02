{
  pkgs,
  package,
  module,
  routers ? 8,
  degree ? 3,
  topology ? "cube",
  timeout ? 1800,
  gateOnly ? false,
  chaos ? false,
  seed ? 72555,
  p ? 1,
  h ? 1,
  levels ? 1,
  flowsPerPair ? 256,
  memorySize ? 4096,
  cores ? 4,
  diskSize ? 8192,
  scenario ? null,
}:
let
  ids =
    if scenario == null then
      pkgs.lib.range 0 (routers - 1)
    else
      map (r: r.id) (builtins.fromJSON (builtins.readFile scenario)).topology.routers;
  spec = pkgs.writeText "holo-gate-spec.json" (
    builtins.toJSON {
      source =
        if scenario == null then
          {
            kind = "generated";
            inherit
              routers
              degree
              topology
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
  fixture = pkgs.runCommand "holo-gate-fixture" { } ''
    ${package}/bin/spraypoint-fixture build ${spec} "$out"
  '';
in
pkgs.testers.runNixOSTest {
  name = "spraypoint-holo-${toString routers}";
  globalTimeout = timeout;
  requiredFeatures.kvm = true;
  qemu.forceAccel = true;
  nodes.machine = { ... }: {
    imports = [ module ];
    boot.kernelPackages = pkgs.linuxPackages_latest;
    virtualisation = { inherit memorySize cores diskSize; };
    environment.systemPackages = [
      package
      pkgs.holo-daemon
      pkgs.iproute2
      pkgs.python3
      pkgs.tcpdump
    ];
    environment.etc."spraypoint-fixture".source = fixture;
    environment.etc."spraypoint-vm".source = ./.;
    services.spraypoint = {
      inherit package;
      instances = builtins.listToAttrs (
        map (
          r:
          pkgs.lib.nameValuePair "r${toString r}" {
            configFile = "/etc/spraypoint-r${toString r}.json";
            networkNamespacePath = "/run/netns/r${toString r}";
            autoStart = false;
          }
        ) ids
      );
    };
    systemd.services = builtins.listToAttrs (
      map (
        r:
        pkgs.lib.nameValuePair "spraypoint-r${toString r}" {
          serviceConfig.InaccessiblePaths = [
            "/etc/spraypoint-fixture"
            (toString fixture)
          ];
        }
      ) ids
    );
  };
  testScript = ''
    start_all()
    machine.wait_for_unit("multi-user.target")
    machine.succeed("mkdir -p /tmp/spraypoint-results")
    try:
        machine.succeed("python /etc/spraypoint-vm/holo.py /etc/spraypoint-fixture ${pkgs.lib.optionalString gateOnly "--gate"} ${pkgs.lib.optionalString chaos "--chaos"}", timeout=${toString (timeout - 60)})
    finally:
        machine.execute("journalctl --no-pager > /tmp/spraypoint-results/journal.log")
        machine.execute("cp -r /var/lib/spraypoint-* /tmp/spraypoint-results/ 2>/dev/null || true")
        machine.copy_from_machine("/tmp/spraypoint-results", "results")
  '';
}
