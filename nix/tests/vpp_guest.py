"""Guest-only provisioning. Never run this against the build host."""

import ipaddress
import json
import subprocess
import sys
from pathlib import Path


def command(*args):
    return subprocess.check_output(list(map(str, args)), text=True).strip()


def write(path, value):
    Path(path).write_text(json.dumps(value, sort_keys=True) + "\n")


def mac_bytes(value):
    return list(bytes.fromhex(value.replace(":", "")))


def mac_text(value):
    return ":".join(f"{v:02x}" for v in value)


def prepare(profile):
    assert Path("/etc/spraypoint-node.json").exists()
    Path("/run/vpp").mkdir(exist_ok=True)
    Path("/run/vpp/no-vat-plugins").mkdir(exist_ok=True)
    devices = []
    inventory = []
    for e in profile["endpoints"]:
        name = e["interface"]
        # Only generated fabric interfaces. Never infer targets from PCI vendor IDs.
        assert name.startswith("i") and name[1:].isdigit()
        netdev = Path("/sys/class/net") / name
        dev = netdev / "device"
        if not dev.exists():
            previous = json.loads(Path("/run/vpp/devices.json").read_text())
            found = next(d for d in previous if d["interface"] == name)
            bdf, mac = found["pci"], found["mac"]
            assert (
                Path(f"/sys/bus/pci/devices/{bdf}/driver").resolve().name == "vfio-pci"
            )
        else:
            mac = (netdev / "address").read_text().strip()
            dev = dev.resolve()
            # A virtio netdev points to the virtio child, not its PCI function.
            while (dev / "subsystem").resolve().name != "pci":
                assert dev != Path("/sys/devices"), "fabric NIC has no PCI ancestor"
                dev = dev.parent
            bdf = dev.name
            assert (dev / "vendor").read_text().strip() == "0x1af4"
            assert dev == Path(f"/sys/bus/pci/devices/{bdf}").resolve()
            (dev / "driver_override").write_text("vfio-pci")
            (dev / "driver" / "unbind").write_text(bdf)
            Path("/sys/bus/pci/drivers_probe").write_text(bdf)
            assert (
                Path(f"/sys/bus/pci/devices/{bdf}/driver").resolve().name == "vfio-pci"
            )
        devices.append(f"dev {bdf} {{ name {name} }}")
        inventory.append({"interface": name, "pci": bdf, "mac": mac})
    write("/run/vpp/devices.json", inventory)
    prefix = profile["vpp_prefix"]
    Path("/run/vpp/startup.conf").write_text(
        "\n".join(
            [
                "unix { nodaemon cli-listen /run/vpp/cli.sock log /run/vpp/vpp.log }",
                "socksvr { socket-name /run/vpp/api.sock }",
                "cpu { main-core 0 corelist-workers 1 }",
                "memory { main-heap-size 128M }",
                "buffers { buffers-per-numa 8192 }",
                "statseg { socket-name /run/vpp/stats.sock size 32M }",
                f"plugins {{ path {prefix}/lib/vpp_plugins vat-path /run/vpp/no-vat-plugins plugin default {{ disable }}",
                "plugin dpdk_plugin.so { enable } plugin tap_plugin.so { enable }",
                "plugin virtio_plugin.so { enable } plugin ping_plugin.so { enable } }",
                "dpdk { uio-driver vfio-pci socket-mem 128 " + " ".join(devices) + " }",
            ]
        )
        + "\n"
    )


def setup(profile):
    rid = profile["rid"]
    manifest = json.loads(Path("/etc/spraypoint-fixture/manifest.json").read_text())
    r = next(r for r in manifest["routers"] if r["router"] == rid)
    ns = r["host_namespace"]
    if not Path(f"/run/netns/{ns}").exists():
        command("ip", "netns", "add", ns)
    command("ip", "-n", ns, "link", "set", "lo", "up")
    mac = [2, 254, (rid >> 16) & 255, (rid >> 8) & 255, rid & 255, 1]
    bindings = {"router": rid, "interfaces": {}}
    if profile["dataplane"] == "vpp":

        def ctl(*args):
            reply = command("vppctl", "-s", "/run/vpp/cli.sock", *args)
            # vppctl can exit zero even when a CLI command failed.
            assert not reply or (args[:2] == ("create", "tap") and reply == "tap0"), (
                f"VPP command {args!r}: {reply}"
            )
            return reply

        ctl(
            "create",
            "tap",
            "id",
            "0",
            "hw-addr",
            mac_text(mac),
            "host-ns",
            ns,
            "host-if-name",
            "eth0",
        )
        ctl("set", "interface", "state", "tap0", "up")
        devices = json.loads(Path("/run/vpp/devices.json").read_text())
        for e in profile["endpoints"]:
            iface = e["interface"]
            ctl("set", "interface", "state", iface, "up")
            old = r["bindings"]["interfaces"][iface[1:]]
            bindings["interfaces"][iface[1:]] = {
                "mac": mac_bytes(
                    next(d["mac"] for d in devices if d["interface"] == iface)
                ),
                "address": int(ipaddress.IPv4Address(e["address"])),
                "prefix_length": 31,
                "gateway": old["gateway"],
            }
        bindings["api_socket"] = "/run/vpp/api.sock"
        bindings["interfaces"][r["host_interface"][1:]] = {
            "mac": mac,
            "address": int(ipaddress.IPv4Address(r["router_address"])),
            "prefix_length": r["prefix_length"],
            "gateway": None,
        }
    else:
        command("sysctl", "-qw", "net.ipv4.ip_forward=1")
        command(
            "ip",
            "link",
            "add",
            r["host_interface"],
            "type",
            "veth",
            "peer",
            "name",
            "sp-host",
        )
        command("ip", "link", "set", "sp-host", "netns", ns)
        command("ip", "-n", ns, "link", "set", "sp-host", "name", "eth0")
        command(
            "ip",
            "address",
            "add",
            f"{r['router_address']}/{r['prefix_length']}",
            "dev",
            r["host_interface"],
        )
        command("ip", "link", "set", r["host_interface"], "up")
        for e in profile["endpoints"]:
            command("ip", "address", "add", f"{e['address']}/31", "dev", e["interface"])
            command("ip", "link", "set", e["interface"], "up")
        command(
            "sysctl",
            "-qw",
            "net.ipv4.fib_multipath_hash_policy=1",
            f"net.ipv4.fib_multipath_hash_seed={rid + 1}",
            "net.ipv4.conf.all.send_redirects=0",
            "net.ipv4.conf.default.send_redirects=0",
        )
        bindings = r["bindings"]
    command(
        "ip",
        "-n",
        ns,
        "address",
        "replace",
        f"{r['host_address']}/{r['prefix_length']}",
        "dev",
        "eth0",
    )
    command("ip", "-n", ns, "link", "set", "eth0", "up")
    command("ip", "-n", ns, "route", "replace", "default", "via", r["router_address"])
    write(
        "/run/spraypoint-config.json",
        {
            "input_file": "/etc/spraypoint-fixture/input.json",
            "bindings": bindings,
            "socket": f"/run/spraypoint-r{rid}/control.sock",
            "state_file": f"/var/lib/spraypoint-r{rid}/input.json",
        },
    )


if __name__ == "__main__":
    profile = json.loads(Path("/etc/spraypoint-node.json").read_text())
    if len(sys.argv) == 3:
        assert sys.argv[2] in ["linux", "vpp"]
        profile["dataplane"] = sys.argv[2]
    {"prepare": prepare, "setup": setup}[sys.argv[1]](profile)
