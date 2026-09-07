"""NixOS multi-VM proof; routing and expected state come only from Rust."""

import copy
import hashlib
import ipaddress
import json
import re
import shlex
import struct
import tempfile
import time
from datetime import timedelta
from pathlib import Path

from fabric import components, failure_cases, validate_path
from fabric import pcap as linux_pcap
from probe import MAGIC, PAYLOAD


def save(path, value):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(value, sort_keys=True) + "\n")


def qemu_nic(network, mac):
    matches = re.findall(
        r"^\s*([^\s:]+):[^\n]*macaddr=" + re.escape(mac) + r"(?:\s|$)",
        network,
        re.MULTILINE | re.IGNORECASE,
    )
    assert len(matches) == 1, f"cannot identify QEMU NIC {mac}: {network}"
    return matches[0]


def ethernet_pcap(path, router, macs, epoch, found):
    """VPP TX captures contain Ethernet, not Linux SLL2 interface headers."""
    with open(path, "rb") as f:
        header = f.read(24)
        assert len(header) == 24, "truncated VPP capture"
        endian = {b"\xd4\xc3\xb2\xa1": "<", b"\xa1\xb2\xc3\xd4": ">"}[header[:4]]
        assert struct.unpack(endian + "I", header[20:24])[0] == 1
        count = 0
        while h := f.read(16):
            assert len(h) == 16
            size = struct.unpack(endian + "IIII", h)[2]
            packet = f.read(size)
            assert len(packet) == size, (
                f"{path}: record {count}, offset {f.tell()}, wanted {size} bytes, got {len(packet)}"
            )
            count += 1
            if len(packet) < 42 or packet[12:14] != b"\x08\x00":
                continue
            ip = packet[14:]
            ihl = (ip[0] & 15) * 4
            if ip[9] != 17 or len(ip) < ihl + 8 + PAYLOAD.size:
                continue
            # ACKs retain the payload but have a different UDP destination port.
            if struct.unpack("!H", ip[ihl + 2 : ihl + 4])[0] != 45000:
                continue
            magic, event, flow, attempt, _ = PAYLOAD.unpack(
                ip[ihl + 8 : ihl + 8 + PAYLOAD.size]
            )
            if magic != MAGIC or event != epoch:
                continue
            iface = macs[packet[6:12]]
            found.setdefault((flow, attempt), []).append((ip[8], router, iface))
        assert count < 1000000, "VPP capture saturated"


class Fabric:
    def __init__(self, machines, fixture, dataplane, topology_source="static"):
        self.machines = {int(m.name[1:]): m for m in machines}
        self.manifest = json.loads(Path(fixture, "manifest.json").read_text())
        self.initial = json.loads(Path(fixture, "input.json").read_text())
        self.dataplane = dataplane
        self.topology_source = topology_source
        self.root = Path(tempfile.mkdtemp(prefix="spraypoint-vpp-"))
        self.epoch = 0
        self.checkpoints = []

    def ctl(self, rid, command, path=None, check=True):
        args = f"spraypointctl --socket /run/spraypoint-r{rid}/control.sock {command}"
        if path:
            args += " " + shlex.quote(path)
        m = self.machines[rid]
        code, _ = m.execute(args + " > /tmp/spraypoint-reply.json")
        reply = self.read_json(m, "/tmp/spraypoint-reply.json")
        if check:
            assert code == 0, reply
        return reply

    def read_json(self, m, path):
        # Large stdout responses can be corrupted by the VM's serial transport.
        # Use the test driver's shared-filesystem transfer, not shell output.
        destination = f"transport/{m.name}"
        m.copy_from_machine(path, destination)
        downloaded = Path(m.out_dir) / destination / Path(path).name
        result = json.loads(downloaded.read_bytes())
        downloaded.unlink()
        return result

    def upload(self, m, path, value):
        local = self.root / f"upload-{m.name}.json"
        save(local, value)
        m.copy_from_host(str(local), path)

    def start(self, rid):
        m = self.machines[rid]
        m.start()
        m.wait_for_unit("multi-user.target")
        m.succeed("mkdir -p /tmp/spraypoint-results")
        if self.dataplane == "vpp":
            m.succeed("systemctl start vpp")
            m.wait_for_open_unix_socket("/run/vpp/cli.sock")
            m.wait_for_open_unix_socket("/run/vpp/api.sock")
        m.succeed(f"python /etc/spraypoint-vm/vpp_guest.py setup {self.dataplane}")
        if self.topology_source == "holo":
            m.succeed("python /etc/spraypoint-vm/vpp_guest.py holo")
        m.succeed(f"systemctl start spraypoint-r{rid}")
        m.wait_for_unit(f"spraypoint-r{rid}.service", timeout=30)
        if self.topology_source == "static":
            m.wait_until_succeeds(
                f"spraypointctl --socket /run/spraypoint-r{rid}/control.sock status",
                timeout=30,
            )
        r = next(r for r in self.manifest["routers"] if r["router"] == rid)
        m.succeed(
            f"ip netns exec {r['host_namespace']} python /etc/spraypoint-vm/probe.py serve {r['host_address']} >/tmp/probe.log 2>&1 & echo $! >/tmp/probe.pid"
        )
        m.wait_until_succeeds(
            f"ip netns exec {r['host_namespace']} ss -lun | grep -q :45000"
        )
        if self.dataplane == "vpp":
            assert m.succeed("sysctl -n net.ipv4.ip_forward").strip() == "0"
            inventory = json.loads(m.succeed("cat /run/vpp/devices.json"))
            for d in inventory:
                assert (
                    m.succeed(
                        f"basename $(readlink /sys/bus/pci/devices/{d['pci']}/driver)"
                    ).strip()
                    == "vfio-pci"
                )
                m.fail(f"test -e /sys/class/net/{d['interface']}")
            m.succeed(
                "vppctl -s /run/vpp/cli.sock show hardware-interfaces > /tmp/spraypoint-results/dpdk-devices.txt"
            )

    def checkpoint(self, inp, label):
        print(f"checkpoint: {self.dataplane} {label}", flush=True)
        self.epoch += 1
        comp = components(inp)
        active = sorted(comp)
        stage = self.root / label
        stage.mkdir()
        observed = self.converge(inp, stage, active)
        save(stage / "input.json", inp)
        save(stage / "fib.json", observed)
        result = self.probes(inp, label, stage, observed, active, comp)
        if self.topology_source == "holo":
            from holo import record_event

            record_event(self.root, "connectivity_verified", checkpoint=label)
        return result

    def converge(self, inp, stage, active):
        if self.topology_source == "holo":
            return self.holo_converge(inp, stage, active)
        observed = {"routers": {}}
        for rid in active:
            m = self.machines[rid]
            self.upload(m, "/tmp/input.json", inp)
            self.ctl(rid, "apply", "/tmp/input.json")
            reply = self.ctl(rid, "dump")
            assert reply["converged"]
            observed["routers"].update(reply["state"]["routers"])
            assert self.ctl(rid, "reconcile")["writes"] == 0
        m = self.machines[active[0]]
        self.upload(m, "/tmp/observed.json", observed)
        m.succeed("spraypoint-fixture verify /tmp/input.json /tmp/observed.json")
        return observed

    def holo_converge(self, inp, stage, active):
        from holo import graph_diff

        references = {}
        for rid in active:
            m = self.machines[rid]
            cfg = self.read_json(m, "/run/spraypoint-config.json")
            if cfg["holo"]["strategy"] != inp["strategy"]:
                cfg["holo"]["strategy"] = inp["strategy"]
                self.upload(m, "/run/spraypoint-config.json", cfg)
                m.succeed(f"systemctl restart spraypoint-r{rid}")
            # This file belongs to the independent oracle, outside the daemon's
            # private /tmp. Holo processes receive only their local config.
            self.upload(m, "/tmp/input.json", inp)
            m.succeed(
                "spraypoint-fixture learned-reference /tmp/input.json /run/spraypoint-config.json > /tmp/reference.json"
            )
            references[rid] = self.read_json(m, "/tmp/reference.json")
            save(stage / f"reference-r{rid}.json", references[rid])
        timeline = []
        observed = {"routers": {}}
        deadline = time.monotonic() + 60
        stable = 0
        while time.monotonic() < deadline:
            ready = True
            for rid in active:
                reply = self.ctl(rid, "dump", check=False)
                save(stage / f"status-r{rid}.json", reply)
                learning = reply.get("learning") or {}
                ref = references[rid]
                save(
                    stage / f"diff-r{rid}.json",
                    graph_diff(ref["graph"], learning.get("graph")),
                )
                matched = (
                    reply["ok"]
                    and learning.get("graph") == ref["graph"]
                    and learning.get("canonical_graph_digest") == ref["graph_digest"]
                    and reply["accepted_input_digest"] == ref["input_digest"]
                    and reply["state"] == ref["forwarding"]
                    and learning["routing_generation"]
                    == learning["dataplane_generation"]
                )
                timeline.append(
                    {
                        "observed_monotonic": time.monotonic(),
                        "router": rid,
                        "matched": matched,
                        "learning": learning,
                    }
                )
                ready &= matched
                if matched:
                    observed["routers"].update(reply["state"]["routers"])
            save(stage / "timeline.json", timeline)
            stable = stable + 1 if ready else 0
            if stable >= 3:
                for rid in active:
                    assert self.ctl(rid, "reconcile")["writes"] == 0
                return observed
            time.sleep(0.25)
        raise AssertionError(
            f"Holo convergence failed: {stage}; see graph diffs and provider errors"
        )

    def probes(self, inp, label, stage, observed, active, comp):
        for rid in active:
            m = self.machines[rid]
            if self.dataplane == "vpp":
                m.succeed("vppctl -s /run/vpp/cli.sock clear interfaces")
                m.succeed(
                    "vppctl -s /run/vpp/cli.sock pcap trace tx max 1000000 intfc any file spraypoint.pcap"
                )
            else:
                m.succeed(
                    "tcpdump -i any -Q out -s 128 -U -w /tmp/spraypoint.pcap 'udp dst port 45000' >/tmp/capture.log 2>&1 & echo $! >/tmp/capture.pid"
                )
                m.wait_until_succeeds("grep -q 'listening on' /tmp/capture.log")
        rows = self.manifest["routers"]
        count = self.manifest["flows_per_pair"]
        # Probe source jobs are asynchronous across VMs, not one blocking call per flow.
        for r in rows:
            rid = r["router"]
            if rid not in comp:
                continue
            job = {
                "host": r["host"],
                "address": r["host_address"],
                "flows_per_pair": count,
                "epoch": self.epoch,
                "destinations": [],
            }
            for j, d in enumerate(rows):
                if d["router"] == rid:
                    continue
                job["destinations"].append(
                    {
                        "host": d["host"],
                        "address": d["host_address"],
                        "pair_id": rows.index(r) * len(rows) + j,
                        "reachable": d["router"] in comp
                        and comp[d["router"]] == comp[rid],
                    }
                )
            machine = self.machines[rid]
            self.upload(machine, "/tmp/job.json", job)
            machine.succeed("rm -f /tmp/job.exit")
            machine.succeed(
                f"(set +e; ip netns exec {r['host_namespace']} python /etc/spraypoint-vm/probe.py send /tmp/job.json /tmp/probes.json; echo $? >/tmp/job.exit) >/tmp/job.log 2>&1 &"
            )
        results = []
        for rid in active:
            m = self.machines[rid]
            m.wait_for_file("/tmp/job.exit", timeout=timedelta(minutes=10))
            assert m.succeed("cat /tmp/job.exit").strip() == "0", m.succeed(
                "cat /tmp/job.log"
            )
            results.extend(self.read_json(m, "/tmp/probes.json"))
        expected_count = sum(
            count
            if d["router"] in comp and comp[d["router"]] == comp[r["router"]]
            else 1
            for r in rows
            if r["router"] in comp
            for d in rows
            if d["router"] != r["router"]
        )
        assert len(results) == expected_count
        assert len({r["flow_id"] for r in results}) == expected_count
        found = {}
        captures = []
        for rid in active:
            m = self.machines[rid]
            if self.dataplane == "vpp":
                m.succeed("vppctl -s /run/vpp/cli.sock pcap trace off")
                config = json.loads(m.succeed("cat /run/spraypoint-config.json"))
                macs = {
                    bytes(b["mac"]): int(i)
                    for i, b in config["bindings"]["interfaces"].items()
                }
                stats = m.succeed("vppctl -s /run/vpp/cli.sock show interface")
                (stage / f"counters-r{rid}.txt").write_text(stats)
            else:
                m.succeed("kill -INT $(cat /tmp/capture.pid)")
                m.wait_until_succeeds(
                    "grep -q 'packets dropped by kernel' /tmp/capture.log"
                )
                assert "0 packets dropped by kernel" in m.succeed(
                    "cat /tmp/capture.log"
                )
            destination = f"packet-captures/{label}/r{rid}"
            m.copy_from_machine("/tmp/spraypoint.pcap", destination)
            capture = Path(m.out_dir) / destination / "spraypoint.pcap"
            data = capture.read_bytes()
            digest = m.succeed("sha256sum /tmp/spraypoint.pcap").split()[0]
            assert hashlib.sha256(data).hexdigest() == digest, (
                "capture transfer corrupted"
            )
            captures.append(capture)
            if self.dataplane == "vpp":
                ethernet_pcap(capture, rid, macs, self.epoch, found)
            else:
                devices = json.loads(m.succeed("ip -j link"))
                indices = {
                    (rid, d["ifindex"]): int(d["ifname"][1:])
                    for d in devices
                    if d["ifname"].startswith("i") and d["ifname"][1:].isdigit()
                }
                linux_pcap(capture, rid, indices, self.epoch, found)
        paths, first, loads, lengths = {}, {}, {}, []
        revisit = False
        for result in results:
            assert result["delivered"] == result["reachable"]
            if not result["delivered"]:
                continue
            records = found.get((result["flow_id"], result["attempt"]), [])
            path, returned = validate_path(
                records, result["src"], result["dst"], observed, inp
            )
            assert min(record[0] for record in records) == result["received_ttl"], (
                "capture did not reach receiver TTL"
            )
            revisit |= returned
            pair = (result["src"], result["dst"])
            paths.setdefault(pair, set()).add(tuple(h["link"] for h in path))
            first.setdefault(pair, set()).add(path[0]["interface"])
            lengths.append(len(path))
            for h in path:
                key = (h["link"], h["router"], h["neighbor"])
                loads[key] = loads.get(key, 0) + 1
        for (src, dst), used in first.items():
            router = next(r["router"] for r in rows if r["host"] == src)
            fib = observed["routers"][str(router)]
            group = fib["spray"][str(dst)]["action"]["id"]
            assert used == {h["interface"] for h in fib["groups"][str(group)]}, (
                "increase flowsPerPair to expose all first hops"
            )
        assert sum(loads.values()) == sum(lengths)
        metrics = {
            "label": label,
            "delivered": sum(r["delivered"] for r in results),
            "physically_unreachable": sum(not r["reachable"] for r in results),
            "source_revisit": revisit,
            "mean_hops": sum(lengths) / len(lengths) if lengths else 0,
            "paths": [
                {"src": a, "dst": b, "count": len(p)}
                for (a, b), p in sorted(paths.items())
            ],
            "directed_load": [
                {"link": link, "src": a, "dst": b, "demand": d}
                for (link, a, b), d in sorted(loads.items())
            ],
        }
        save(stage / "probes.json", results)
        save(stage / "metrics.json", metrics)
        self.checkpoints.append(metrics)
        print(
            f"checkpoint passed: {label}; delivered={metrics['delivered']}; mean_hops={metrics['mean_hops']:.3f}",
            flush=True,
        )
        for capture in captures:
            capture.unlink()
        return observed

    def link(self, link, up):
        if self.topology_source == "holo":
            from holo import record_event

            record_event(self.root, "link_up" if up else "link_down", link=link["id"])
        for end in [link["a"], link["b"]]:
            # Query QEMU's observed device list; the NIC MAC is stable across binding.
            m = self.machines[end["router"]]
            if self.dataplane == "vpp":
                inventory = json.loads(m.succeed("cat /run/vpp/devices.json"))
                mac = next(
                    d["mac"] for d in inventory if d["interface"] == end["interface"]
                )
            else:
                mac = m.succeed(
                    f"cat /sys/class/net/{end['interface']}/address"
                ).strip()
            device = qemu_nic(m.send_monitor_command("info network"), mac)
            answer = m.send_monitor_command(
                f"set_link {device} {'on' if up else 'off'}"
            )
            assert not any(
                e in answer.lower() for e in ["not found", "error", "invalid"]
            ), answer

    def robustness(self, inp, baseline):
        """Real VAPI recovery, including reconnecting an existing daemon to VPP."""
        if self.dataplane != "vpp":
            return
        rid = min(self.machines)
        m = self.machines[rid]
        service = f"spraypoint-r{rid}"
        m.succeed(f"systemctl stop {service}")
        report = m.succeed("spraypoint-fixture vpp-test /run/spraypoint-config.json")
        (self.root / "operation-prefix-recovery.txt").write_text(report)
        m.succeed(f"systemctl start {service}")
        m.wait_until_succeeds(
            f"spraypointctl --socket /run/{service}/control.sock status"
        )
        assert self.ctl(rid, "reconcile")["writes"] == 0

        # Delete a real destination route outside the daemon, then rediscover it.
        # VPP CLI deletes only CLI-sourced routes, not API-sourced routes.
        m.succeed("spraypoint-fixture vpp-drift /run/spraypoint-config.json")
        assert self.ctl(rid, "reconcile")["writes"] > 0
        assert self.checkpoint(inp, "route-drift-recovered") == baseline

        # Logical routes are unchanged, but actual hash settings must prevent a
        # false converged status and be repaired without rewriting routes.
        m.succeed("spraypoint-fixture vpp-hash-drift /run/spraypoint-config.json")
        status = self.ctl(rid, "status", check=False)
        assert not status["ok"] and not status["converged"], status
        assert self.ctl(rid, "reconcile")["writes"] == 4
        assert self.ctl(rid, "reconcile")["writes"] == 0
        assert self.checkpoint(inp, "hash-drift-recovered") == baseline

        # VPP loses its FIB and interface indices; the daemon stays alive.
        pid = m.succeed(f"systemctl show {service} -p MainPID --value").strip()
        m.succeed("kill $(cat /tmp/probe.pid)")
        m.succeed("systemctl restart vpp")
        m.wait_for_open_unix_socket("/run/vpp/api.sock")
        m.succeed("python /etc/spraypoint-vm/vpp_guest.py setup vpp")
        m.wait_until_succeeds(
            f"spraypointctl --socket /run/{service}/control.sock reconcile"
        )
        assert m.succeed(f"systemctl show {service} -p MainPID --value").strip() == pid
        r = next(r for r in self.manifest["routers"] if r["router"] == rid)
        m.succeed(
            f"ip netns exec {r['host_namespace']} python /etc/spraypoint-vm/probe.py serve {r['host_address']} >/tmp/probe.log 2>&1 & echo $! >/tmp/probe.pid"
        )
        m.wait_until_succeeds(
            f"ip netns exec {r['host_namespace']} ss -lun | grep -q :45000"
        )
        assert self.checkpoint(inp, "vpp-restart-recovered") == baseline

    def holo_robustness(self, inp, baseline):
        from holo import fail_closed

        rid = min(self.machines)
        m = self.machines[rid]
        name = inp["strategy"]["kind"]
        service = f"spraypoint-r{rid}"
        r = next(r for r in self.manifest["routers"] if r["router"] == rid)
        m.succeed(f"systemctl kill --signal=STOP {service}")
        try:
            # Delete an API-owned route via the backend, not VPP CLI's
            # unrelated CLI route source. The helper reads no oracle topology.
            m.succeed(
                "spraypoint-fixture learned-drift /run/spraypoint-config.json > /tmp/deleted.json"
            )
            host = self.read_json(m, "/tmp/deleted.json")
            m.succeed(f"systemctl is-active holo-r{rid}")
            destination = str(ipaddress.ip_address(host["address"]))
            m.fail(f"ip netns exec {r['host_namespace']} ping -c 1 -W 1 {destination}")
        finally:
            m.succeed(f"systemctl kill --signal=CONT {service}")
        assert self.checkpoint(inp, f"{name}-drift-repaired") == baseline
        m.succeed(f"systemctl kill --signal=STOP holo-r{rid}")
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                reply = self.ctl(rid, "dump", check=False)
                save(self.root / f"{name}-provider-loss.json", reply)
                if fail_closed(reply, rid, baseline):
                    break
                time.sleep(0.25)
            else:
                raise AssertionError(
                    "provider failure did not withdraw remote forwarding"
                )
        finally:
            m.succeed(f"systemctl kill --signal=CONT holo-r{rid}")
        assert self.checkpoint(inp, f"{name}-provider-restored") == baseline


def run(machines, fixture, smoke=False, dataplane="vpp", topology_source="static"):
    f = Fabric(machines, fixture, dataplane, topology_source)
    success = False
    try:
        for m in machines:
            m.start()
        for rid in f.machines:
            f.start(rid)
        strategies = [f.initial["strategy"]]
        if f.initial["strategy"]["kind"] != "spf_ecmp":
            strategies.append({"kind": "spf_ecmp"})
        for strategy in strategies:
            inp = copy.deepcopy(f.initial)
            inp["strategy"] = strategy
            name = strategy["kind"]
            baseline = f.checkpoint(inp, f"{name}-baseline")
            if name == "spraypoint" and f.manifest["require_source_revisit"]:
                assert f.checkpoints[-1]["source_revisit"], (
                    "cube must exercise a source revisit"
                )
            if strategy == strategies[0] and topology_source == "static":
                f.robustness(inp, baseline)
            if topology_source == "holo":
                f.holo_robustness(inp, baseline)
            for kind, index, identifier in failure_cases(
                inp, smoke=smoke, representative=topology_source == "holo"
            ):
                if kind == "link":
                    link = f.manifest["links"][index]
                    f.link(link, False)
                    inp["topology"]["links"][index]["up"] = False
                    f.checkpoint(inp, f"{name}-link-{identifier}-down")
                    f.link(link, True)
                    inp["topology"]["links"][index]["up"] = True
                    assert (
                        f.checkpoint(inp, f"{name}-link-{identifier}-restored")
                        == baseline
                    )
                else:
                    router = inp["topology"]["routers"][index]
                    rid = identifier
                    if topology_source == "holo":
                        from holo import record_event

                        record_event(f.root, "router_down", router=rid)
                    f.machines[rid].crash()
                    router["up"] = False
                    f.checkpoint(inp, f"{name}-router-{rid}-down")
                    router["up"] = True
                    if topology_source == "holo":
                        record_event(f.root, "router_restore", router=rid)
                    f.start(rid)
                    assert (
                        f.checkpoint(inp, f"{name}-router-{rid}-restored") == baseline
                    )
        save(
            f.root / "success.json",
            {
                "dataplane": dataplane,
                "topology_source": topology_source,
                "checkpoints": f.checkpoints,
            },
        )
        success = True
    finally:
        # Preserve central evidence even when setup or a packet assertion fails.
        for m in f.machines.values():
            if m.is_up():
                if not success and dataplane == "vpp":
                    m.execute("vppctl -s /run/vpp/cli.sock pcap trace off")
                    m.execute(
                        "vppctl -s /run/vpp/cli.sock show ip fib > /tmp/spraypoint-results/resolved-fib.txt"
                    )
                    if m.execute("test -f /tmp/spraypoint.pcap")[0] == 0:
                        m.copy_from_machine(
                            "/tmp/spraypoint.pcap", f"failed-captures/{m.name}"
                        )
                for filename in ["job.log", "job.exit", "job.json", "probes.json"]:
                    m.execute(f"cp /tmp/{filename} /tmp/spraypoint-results/")
                m.execute("journalctl --no-pager > /tmp/spraypoint-results/journal.log")
                if topology_source == "holo":
                    m.execute(
                        "cp -r /var/lib/holo /var/lib/spraypoint-* /tmp/spraypoint-results/"
                    )
                m.execute("mkdir -p /tmp/spraypoint-results/vpp-runtime")
                for filename in ["devices.json", "startup.conf", "vpp.log"]:
                    m.execute(
                        f"cp /run/vpp/{filename} /tmp/spraypoint-results/vpp-runtime/"
                    )
                m.copy_from_machine("/tmp/spraypoint-results", f"{m.name}")
        import shutil

        output = Path(machines[0].out_dir) / "spraypoint-results"
        shutil.copytree(f.root, output, dirs_exist_ok=True)
