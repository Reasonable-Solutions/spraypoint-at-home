{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.services.spraypoint;
in
{
  options.services.spraypoint = {
    package = lib.mkOption { type = lib.types.package; };
    instances = lib.mkOption {
      default = { };
      type = lib.types.attrsOf (
        lib.types.submodule {
          options = {
            configFile = lib.mkOption { type = lib.types.str; };
            networkNamespacePath = lib.mkOption {
              type = lib.types.nullOr lib.types.str;
              default = null;
            };
            autoStart = lib.mkOption {
              type = lib.types.bool;
              default = true;
            };
          };
        }
      );
    };
  };
  config.systemd.services = lib.mapAttrs' (
    name: instance:
    lib.nameValuePair "spraypoint-${name}" {
      description = "SprayPoint router ${name}";
      wantedBy = lib.optional instance.autoStart "multi-user.target";
      after = [ "network-online.target" ];
      wants = [ "network-online.target" ];
      serviceConfig = {
        ExecStart = "${cfg.package}/bin/spraypointd --config ${lib.escapeShellArg instance.configFile}";
        RuntimeDirectory = "spraypoint-${name}";
        StateDirectory = "spraypoint-${name}";
        UMask = "0077";
        CapabilityBoundingSet = [ "CAP_NET_ADMIN" ];
        RestrictAddressFamilies = [
          "AF_NETLINK"
          "AF_UNIX"
          "AF_INET"
          "AF_INET6"
        ];
        NoNewPrivileges = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
      }
      // lib.optionalAttrs (instance.networkNamespacePath != null) {
        NetworkNamespacePath = instance.networkNamespacePath;
      };
    }
  ) cfg.instances;
}
