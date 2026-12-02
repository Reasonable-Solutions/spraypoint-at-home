{
  pkgs,
  package,
  vpp,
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
  memorySize ? 2048,
  cores ? 2,
  diskSize ? 4096,
  timeout ? 7200,
  smoke ? false,
  dataplane ? "vpp",
  benchmark ? false,
  topologySource ? "static",
}:
let
  lib = pkgs.lib;
  spec = pkgs.writeText "spraypoint-vpp-spec.json" (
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
  fixture = pkgs.runCommand "spraypoint-vpp-fixture" { } ''
    ${package}/bin/spraypoint-fixture build ${spec} "$out"
  '';
  # Intentional IFD: the Rust generator is the single source of topology truth.
  manifest = builtins.fromJSON (builtins.readFile "${fixture}/manifest.json");
  links = lib.imap0 (ordinal: link: link // { vlan = ordinal + 2; }) manifest.links;
  node =
    router:
    let
      rid = router.router;
      endpoints = lib.concatMap (
        link:
        map (endpoint: endpoint // { inherit (link) vlan; }) (
          builtins.filter (e: e.router == rid) [
            link.a
            link.b
          ]
        )
      ) links;
    in
    { config, ... }: {
      imports = [ module ];
      boot.kernelPackages = pkgs.linuxPackages_latest;
      virtualisation = {
        inherit memorySize cores diskSize;
        vlans = [ ];
        interfaces = builtins.listToAttrs (
          map (
            e:
            lib.nameValuePair e.interface {
              inherit (e) vlan;
              assignIP = false;
            }
          ) endpoints
        );
      };
      boot.kernelModules = [
        "vfio-pci"
        "tun"
        "vhost_net"
      ];
      boot.extraModprobeConfig = "options vfio enable_unsafe_noiommu_mode=1";
      boot.kernelParams = lib.optionals (dataplane == "vpp" || benchmark) [
        "hugepagesz=2M"
        "hugepages=256"
      ];
      boot.kernel.sysctl = {
        "net.ipv4.ip_forward" = if dataplane == "vpp" || benchmark then 0 else 1;
        "net.ipv4.conf.all.rp_filter" = 0;
        "net.ipv4.conf.default.rp_filter" = 0;
      };
      networking.firewall.enable = false;
      # Fabric addressing is static; dhcpcd must not race VFIO ownership changes.
      networking.dhcpcd.denyInterfaces = map (e: e.interface) endpoints;
      environment.systemPackages = [
        package
        vpp
        pkgs.iproute2
        pkgs.python3
        pkgs.pciutils
        pkgs.tcpdump
        pkgs.iperf3
        pkgs.sysstat
      ]
      ++ lib.optionals (topologySource == "holo") [
        pkgs.holo-daemon
        pkgs.nftables
      ];
      environment.etc."spraypoint-fixture".source = fixture;
      environment.etc."spraypoint-vm".source = ./.;
      environment.etc."spraypoint-node.json".text = builtins.toJSON {
        inherit
          rid
          endpoints
          dataplane
          topologySource
          ;
        vpp_prefix = "${vpp}";
      };
      services.spraypoint = {
        inherit package;
        instances."r${toString rid}" = {
          configFile = "/run/spraypoint-config.json";
          autoStart = false;
          networkNamespacePath =
            if topologySource == "holo" && dataplane == "vpp" then "/run/netns/isis" else null;
        };
      };
      systemd.services."spraypoint-r${toString rid}" = lib.mkIf (topologySource == "holo") {
        serviceConfig.InaccessiblePaths = [
          "/etc/spraypoint-fixture"
          (toString fixture)
        ];
      };
      systemd.services.spraypoint-vpp-prepare = {
        before = [ "vpp.service" ];
        serviceConfig.Type = "oneshot";
        serviceConfig.ExecStart = "${pkgs.python3}/bin/python /etc/spraypoint-vm/vpp_guest.py prepare";
        path = [
          pkgs.iproute2
          pkgs.kmod
        ];
      };
      systemd.services.vpp = {
        requires = [ "spraypoint-vpp-prepare.service" ];
        after = [ "spraypoint-vpp-prepare.service" ];
        serviceConfig = {
          ExecStart = "${vpp}/bin/vpp -c /run/vpp/startup.conf";
          LimitMEMLOCK = "infinity";
          LimitCORE = "infinity";
        };
      };
    };
in
assert builtins.elem dataplane [
  "vpp"
  "linux"
];
assert cores >= 2;
assert builtins.elem topologySource [
  "static"
  "holo"
];
assert !(benchmark && topologySource == "holo");
assert builtins.length links <= 254;
assert builtins.length manifest.routers <= 254;
pkgs.testers.runNixOSTest {
  name = "spraypoint-${dataplane}-${toString (builtins.length manifest.routers)}${lib.optionalString smoke "-smoke"}";
  globalTimeout = timeout;
  requiredFeatures.kvm = true;
  qemu.forceAccel = true;
  nodes = builtins.listToAttrs (
    map (r: lib.nameValuePair "r${toString r.router}" (node r)) manifest.routers
  );
  extraPythonPackages = ps: [
    (ps.buildPythonPackage {
      pname = "spraypoint-vm-harness";
      version = "1";
      format = "other";
      src = ./.;
      dontBuild = true;
      installPhase = ''
        mkdir -p "$out/${ps.python.sitePackages}"
        cp *.py "$out/${ps.python.sitePackages}/"
      '';
    })
  ];
  testScript = ''
    ${
      if benchmark then
        ''
          from vpp_perf import run
          run(machines, "${fixture}")
        ''
      else
        ''
          from vpp_fabric import run
          run(machines, "${fixture}", smoke=${
            if smoke then "True" else "False"
          }, dataplane="${dataplane}", topology_source="${topologySource}")
        ''
    }
  '';
}
