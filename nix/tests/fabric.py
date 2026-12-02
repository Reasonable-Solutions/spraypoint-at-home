"""Exhaustive real-kernel test. This interprets FIB entries, never calculates routes."""

from concurrent.futures import ThreadPoolExecutor
import copy
import ipaddress
import json
import os
from pathlib import Path
import signal
import struct
import subprocess
import sys
import time

from probe import MAGIC, PAYLOAD

ROOT = Path("/tmp/spraypoint-results")
PROBE = "/etc/spraypoint-vm/probe.py"


def command(*args, check=True):
    p = subprocess.run(
        list(map(str, args)), capture_output=True, text=True, timeout=300
    )
    if check and p.returncode:
        raise RuntimeError(f"{args}: {p.stdout}\n{p.stderr}")
    return p


def save(path, value):
    Path(path).write_text(
        json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n"
    )


def load(path):
    return json.loads(Path(path).read_text())


def wait_for(fn, seconds=30):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if fn():
            return
        time.sleep(0.05)
    raise RuntimeError("condition did not become ready")


def ip(ns, *args, **kw):
    return command("ip", "-n", ns, *args, **kw)


def ip_batch(lines, ns=None, check=True):
    if not lines:
        return
    args = ["ip"]
    if ns is not None:
        args.extend(["-n", ns])
    args.extend(["-batch", "-"])
    for start in range(0, len(lines), 512):
        chunk = "\n".join(lines[start : start + 512]) + "\n"
        p = subprocess.run(
            args, input=chunk, capture_output=True, text=True, timeout=300
        )
        if check and p.returncode:
            raise RuntimeError(
                f"{args}: {p.stdout}\n{p.stderr}\nINPUT:\n{chunk[:1000]}"
            )


def ctl(router, action, path=None, check=True):
    args = [
        "spraypointctl",
        "--socket",
        f"/run/spraypoint-r{router}/control.sock",
        action,
    ]
    if path is not None:
        args.append(str(path))
    p = command(*args, check=False)
    if check and p.returncode:
        raise RuntimeError(f"router {router} {action}: {p.stdout}\n{p.stderr}")
    return json.loads(p.stdout)


def pid(router):
    return command(
        "systemctl", "show", f"spraypoint-r{router}", "-p", "MainPID", "--value"
    ).stdout.strip()


def pair(ns_a, if_a, ns_b, if_b):
    command("ip", "link", "add", "sp-a", "type", "veth", "peer", "name", "sp-b")
    command("ip", "link", "set", "sp-a", "netns", ns_a)
    command("ip", "link", "set", "sp-b", "netns", ns_b)
    ip(ns_a, "link", "set", "sp-a", "name", if_a)
    ip(ns_b, "link", "set", "sp-b", "name", if_b)


def setup(manifest, initial, start_daemons=True, adaptive=None):
    workers = min(32, max(4, (os.cpu_count() or 8) * 2))
    all_ns = []
    ns_renames = {}
    ns_addrs = {}
    for r in manifest["routers"]:
        for ns in [r["namespace"]] + (
            [r["host_namespace"]] if r.get("host_namespace") else []
        ):
            all_ns.append(ns)
            ns_renames[ns] = []
            ns_addrs[ns] = ["link set lo up"]

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(lambda ns: command("ip", "netns", "add", ns), all_ns))

    veth_lines = []
    for r in manifest["routers"]:
        if r.get("host_namespace"):
            rid = r["router"]
            rns = r["namespace"]
            hns = r["host_namespace"]
            hif = r["host_interface"]
            plen = r["prefix_length"]
            veth_lines.extend(
                [
                    f"link add sp-h{rid}-a type veth peer name sp-h{rid}-b",
                    f"link set sp-h{rid}-a netns {rns}",
                    f"link set sp-h{rid}-b netns {hns}",
                ]
            )
            ns_renames[rns].append(f"link set sp-h{rid}-a name {hif}")
            ns_renames[hns].append(f"link set sp-h{rid}-b name eth0")
            ns_addrs[rns].extend(
                [
                    f"address add {r['router_address']}/{plen} dev {hif}",
                    f"link set {hif} up",
                ]
            )
            ns_addrs[hns].extend(
                [
                    f"address add {r['host_address']}/{plen} dev eth0",
                    "link set eth0 up",
                    f"route add default via {r['router_address']}",
                ]
            )

    for idx, link in enumerate(manifest["links"]):
        a, b = link["a"], link["b"]
        nsa = f"r{a['router']}"
        nsb = f"r{b['router']}"
        veth_lines.extend(
            [
                f"link add sp-l{idx}-a type veth peer name sp-l{idx}-b",
                f"link set sp-l{idx}-a netns {nsa}",
                f"link set sp-l{idx}-b netns {nsb}",
            ]
        )
        ns_renames[nsa].append(f"link set sp-l{idx}-a name {a['interface']}")
        ns_renames[nsb].append(f"link set sp-l{idx}-b name {b['interface']}")
        ns_addrs[nsa].extend(
            [
                f"address add {a['address']}/31 dev {a['interface']}",
                f"link set {a['interface']} up",
            ]
        )
        ns_addrs[nsb].extend(
            [
                f"address add {b['address']}/31 dev {b['interface']}",
                f"link set {b['interface']} up",
            ]
        )

    ip_batch(veth_lines)

    def _cfg_ns(ns):
        ip_batch(ns_renames[ns], ns=ns)
        ip_batch(ns_addrs[ns], ns=ns)

    def _cfg_router(r):
        rid = r["router"]
        keys = [
            "net.ipv4.ip_forward=1",
            "net.ipv4.fib_multipath_hash_policy=1",
            f"net.ipv4.fib_multipath_hash_seed={initial['seed'] % 4294967295 + 1}",
            "net.ipv4.fib_multipath_use_neigh=0",
        ]
        for name in [
            "all",
            "default",
            *[b["name"] for b in r["bindings"]["interfaces"].values()],
        ]:
            for setting in ["rp_filter", "send_redirects", "accept_redirects"]:
                keys.append(f"net.ipv4.conf.{name}.{setting}=0")
        command("ip", "netns", "exec", r["namespace"], "sysctl", "-qw", *keys)
        daemon_cfg = {
            "input_file": "/etc/spraypoint-fixture/input.json",
            "bindings": r["bindings"],
            "socket": f"/run/spraypoint-r{rid}/control.sock",
            "state_file": f"/var/lib/spraypoint-r{rid}/desired.json",
        }
        if adaptive is not None:
            daemon_cfg["adaptive"] = adaptive
        save(f"/etc/spraypoint-r{rid}.json", daemon_cfg)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(_cfg_ns, all_ns))
        list(pool.map(_cfg_router, manifest["routers"]))

    if not start_daemons:
        return

    routers = manifest["routers"]
    for start in range(0, len(routers), 64):
        units = [f"spraypoint-r{r['router']}" for r in routers[start : start + 64]]
        command("systemctl", "start", *units)

    def _wait_daemon(r):
        try:
            wait_for(
                lambda r=r: (
                    command(
                        "spraypointctl",
                        "--socket",
                        f"/run/spraypoint-r{r['router']}/control.sock",
                        "status",
                        check=False,
                    ).returncode
                    == 0
                ),
                seconds=60,
            )
        except Exception:
            print(
                command(
                    "journalctl", "--no-pager", "-u", f"spraypoint-r{r['router']}"
                ).stdout,
                flush=True,
            )
            raise

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(_wait_daemon, routers))


def components(inp):
    up = {r["id"] for r in inp["topology"]["routers"] if r["up"]}
    interfaces = {i["id"]: i for i in inp["topology"]["interfaces"]}
    adj = {r: set() for r in up}
    for link in inp["topology"]["links"]:
        a, b = interfaces[link["a"]], interfaces[link["b"]]
        if (
            link["up"]
            and a["up"]
            and b["up"]
            and a["router"] in up
            and b["router"] in up
        ):
            adj[a["router"]].add(b["router"])
            adj[b["router"]].add(a["router"])
    result = {}
    for root in sorted(up):
        if root in result:
            continue
        todo = [root]
        while todo:
            r = todo.pop()
            if r in result:
                continue
            result[r] = root
            todo.extend(adj[r])
    return result


def failure_cases(inp, *, smoke=False, representative=False):
    """Shared physical failure schedule; topology/dataplane adapters realize it."""
    if smoke:
        return []
    links = [("link", i, link["id"]) for i, link in enumerate(inp["topology"]["links"])]
    routers = [("router", i, r["id"]) for i, r in enumerate(inp["topology"]["routers"])]
    return links[:1] + routers[:1] if representative else links + routers


def pcap(path, router, indices, epoch, found, partial=False):
    with open(path, "rb") as f:
        global_header = f.read(24)
        if partial and len(global_header) != 24:
            return
        assert len(global_header) == 24, "missing capture header"
        endian = {b"\xd4\xc3\xb2\xa1": "<", b"\xa1\xb2\xc3\xd4": ">"}[global_header[:4]]
        assert struct.unpack(endian + "I", global_header[20:24])[0] == 276, (
            "expected Linux SLL2 capture"
        )
        while header := f.read(16):
            if partial and len(header) != 16:
                return
            assert len(header) == 16
            length = struct.unpack(endian + "IIII", header)[2]
            packet = f.read(length)
            if partial and len(packet) != length:
                return
            assert len(packet) == length
            if packet[:2] != b"\x08\x00" or len(packet) < 48:
                continue
            iface = struct.unpack("!I", packet[4:8])[0]
            ipv4 = packet[20:]
            ihl = (ipv4[0] & 15) * 4
            if ipv4[9] != 17 or len(ipv4) < ihl + 8 + PAYLOAD.size:
                continue
            payload = ipv4[ihl + 8 : ihl + 8 + PAYLOAD.size]
            magic, event, flow, attempt, _ = PAYLOAD.unpack(payload)
            if magic != MAGIC or event != epoch:
                continue
            found.setdefault((flow, attempt), []).append(
                (ipv4[8], router, indices[(router, iface)])
            )


def validate_path(records, src, dst, fib, inp):
    hosts = {h["id"]: h for h in inp["hosts"]}
    router = hosts[src]["router"]
    context = "spray"
    visited, path = set(), []
    records = sorted(records, reverse=True)
    assert records, f"delivered flow {src}->{dst} has no captured path"
    for position, (ttl, observed_router, interface) in enumerate(records):
        assert ttl == 63 - position, f"capture gap or duplicated hop: {records}"
        assert observed_router == router, f"unexpected router: {records}"
        assert (router, context) not in visited, f"forwarding loop: {records}"
        visited.add((router, context))
        entry = fib["routers"][str(router)][context][str(dst)]
        action = entry["action"]
        if action["kind"] == "deliver":
            assert interface == action["interface"] and router == hosts[dst]["router"]
            assert position == len(records) - 1, "forwarding continued after delivery"
            return path, (hosts[src]["router"], "pointing") in visited
        assert action["kind"] == "group", "packet forwarded through unreachable entry"
        group = fib["routers"][str(router)]["groups"][str(action["id"])]
        hop = next((h for h in group if h["interface"] == interface), None)
        assert hop is not None, "observed hop is not in installed group"
        path.append({"router": router, "context": context, **hop})
        router = hop["neighbor"]
        context = "pointing"
    raise AssertionError("capture did not end at host delivery")


def traffic(manifest, inp, fib, stage, epoch):
    comp = components(inp)
    routers = manifest["routers"]
    captures, senders = [], []
    indices, results = {}, []
    for r in routers:
        ns, rid = r["namespace"], r["router"]
        reverse = {b["name"]: int(i) for i, b in r["bindings"]["interfaces"].items()}
        for link in json.loads(ip(ns, "-j", "link", "show").stdout):
            if link["ifname"] in reverse:
                indices[(rid, link["ifindex"])] = reverse[link["ifname"]]
        log = open(stage / f"capture-r{rid}.log", "w")
        proc = subprocess.Popen(
            [
                "ip",
                "netns",
                "exec",
                ns,
                "tcpdump",
                "--immediate-mode",
                "-n",
                "-U",
                "-s",
                "128",
                "-B",
                "16384",
                "-Q",
                "out",
                "-i",
                "any",
                "-y",
                "LINUX_SLL2",
                "-w",
                str(stage / f"r{rid}.pcap"),
                "udp dst port 45000",
            ],
            stdout=subprocess.DEVNULL,
            stderr=log,
        )
        captures.append((proc, log, rid))
    try:
        for proc, log, rid in captures:
            wait_for(
                lambda rid=rid: (
                    "listening on" in (stage / f"capture-r{rid}.log").read_text()
                )
            )
        for si, r in enumerate(routers):
            if r["router"] not in comp:
                continue
            destinations = [
                {
                    "host": d["host"],
                    "address": d["host_address"],
                    "pair_id": si * len(routers) + di,
                    "reachable": d["router"] in comp
                    and comp[r["router"]] == comp[d["router"]],
                }
                for di, d in enumerate(routers)
                if d["host"] != r["host"]
            ]
            job = {
                "host": r["host"],
                "address": r["host_address"],
                "epoch": epoch,
                "flows_per_pair": manifest["flows_per_pair"],
                "destinations": destinations,
            }
            path = stage / f"job-{r['host']}.json"
            save(path, job)
            output = stage / f"flows-{r['host']}.json"
            log = open(stage / f"sender-{r['host']}.log", "w")
            proc = subprocess.Popen(
                [
                    "ip",
                    "netns",
                    "exec",
                    r["host_namespace"],
                    "python",
                    PROBE,
                    "send",
                    str(path),
                    str(output),
                ],
                stdout=log,
                stderr=log,
            )
            senders.append((proc, log, output))
        for proc, log, output in senders:
            code = proc.wait(timeout=600)
            log.close()
            assert code == 0, f"UDP sender failed; see {stage}"
            results.extend(load(output))

        # ACK receipt precedes capture-process scheduling. The destination's
        # observed TTL supplies an independent completion barrier: one outgoing
        # router observation for every decrement, including host delivery.
        def captures_drained():
            pending = {}
            for _, _, rid in captures:
                pcap(stage / f"r{rid}.pcap", rid, indices, epoch, pending, partial=True)
            return all(
                len(pending.get((r["flow_id"], r["attempt"]), []))
                >= 64 - r["received_ttl"]
                for r in results
                if r["delivered"]
            )

        wait_for(captures_drained)
    finally:
        for proc, log, _ in senders:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            if not log.closed:
                log.close()
        for proc, log, _ in captures:
            proc.send_signal(signal.SIGINT)
            proc.wait(timeout=10)
            log.close()
    found = {}
    for proc, _, rid in captures:
        assert proc.returncode == 0
        text = (stage / f"capture-r{rid}.log").read_text()
        assert "0 packets dropped by kernel" in text, (
            "capture lost packets; forwarding evidence is incomplete"
        )
        pcap(stage / f"r{rid}.pcap", rid, indices, epoch, found)
    paths, first_hops, lengths = {}, {}, []
    capacities = {link["id"]: link["capacity"] for link in inp["topology"]["links"]}
    loads = {}
    revisit = False
    for result in results:
        if not result["delivered"]:
            continue
        records = found.get((result["flow_id"], result["attempt"]), [])
        path, returned = validate_path(records, result["src"], result["dst"], fib, inp)
        revisit |= returned
        pair_key = (result["src"], result["dst"])
        paths.setdefault(pair_key, set()).add(tuple(h["link"] for h in path))
        first_hops.setdefault(pair_key, set()).add(path[0]["neighbor"])
        lengths.append(len(path))
        for hop in path:
            key = (hop["link"], hop["router"], hop["neighbor"])
            loads[key] = loads.get(key, 0) + 1
    assert sum(loads.values()) == sum(lengths), "equal-flow load accounting mismatch"
    assert len(results) == sum(
        manifest["flows_per_pair"]
        if d["router"] in comp and comp[r["router"]] == comp[d["router"]]
        else 1
        for r in routers
        if r["router"] in comp
        for d in routers
        if d != r
    )
    for (src, dst), used in first_hops.items():
        r = next(r["router"] for r in routers if r["host"] == src)
        entry = fib["routers"][str(r)]["spray"][str(dst)]
        group = fib["routers"][str(r)]["groups"][str(entry["action"]["id"])]
        assert used == {h["neighbor"] for h in group}, (
            f"insufficient probe diversity {src}->{dst}; increase flowsPerPair"
        )
    summary = {
        "delivered": sum(r["delivered"] for r in results),
        "physically_unreachable": sum(not r["reachable"] for r in results),
        "source_revisit": revisit,
        "minimum_hops": min(lengths),
        "maximum_hops": max(lengths),
        "mean_hops": sum(lengths) / len(lengths),
        "maximum_equal_flow_utilization": max(
            (load / capacities[link] for (link, _, _), load in loads.items()),
            default=0,
        ),
        "directed_link_load": [
            {
                "link": link,
                "src": src,
                "dst": dst,
                "demand": load,
                "capacity": capacities[link],
            }
            for (link, src, dst), load in sorted(loads.items())
        ],
        "pairs": [
            {"src": a, "dst": b, "paths": len(paths[(a, b)]), "first_hops": len(hops)}
            for (a, b), hops in sorted(first_hops.items())
        ],
    }
    save(stage / "metrics.json", summary)
    for _, _, rid in captures:
        (stage / f"r{rid}.pcap").unlink()  # keep captures only when a check fails
    return summary


def checkpoint(manifest, inp, name, epoch, baseline=None):
    print(f"checkpoint {epoch}: {name}", file=sys.stderr, flush=True)
    stage = ROOT / f"{epoch:05d}-{name}"
    stage.mkdir()
    input_path = stage / "input.json"
    save(input_path, inp)
    command("spraypoint-fixture", "expected", input_path, stage / "expected.json")
    expected = load(stage / "expected.json")
    if baseline is not None:
        assert expected == baseline, "restoration changed expected forwarding state"
    observed = {"routers": {}}
    for r in manifest["routers"]:
        rid = r["router"]
        reply = ctl(rid, "apply", input_path)
        save(stage / f"apply-r{rid}.json", reply)
        observed["routers"].update(ctl(rid, "dump")["state"]["routers"])
        assert ctl(rid, "reconcile")["writes"] == 0, "reconciliation is not idempotent"
        for kind, args in [
            ("routes", ["-j", "route", "show", "table", "all"]),
            ("rules", ["-j", "rule", "show"]),
            ("nexthops", ["-j", "nexthop", "show"]),
        ]:
            (stage / f"kernel-r{rid}-{kind}.json").write_text(
                ip(r["namespace"], *args).stdout
            )
    save(stage / "observed.json", observed)
    command("spraypoint-fixture", "verify", input_path, stage / "observed.json")
    assert observed == expected
    return expected, traffic(manifest, inp, observed, stage, epoch)


def adversarial(manifest, initial, baseline):
    r = manifest["routers"][0]
    rid, ns = r["router"], r["namespace"]
    prefix = next(h["prefix"] for h in initial["hosts"] if h["router"] != rid)
    cidr = f"{ipaddress.IPv4Address(prefix['network'])}/{prefix['length']}"
    ip(
        ns,
        "route",
        "add",
        "blackhole",
        "203.0.113.0/24",
        "table",
        "12345",
        "proto",
        "99",
    )
    foreign = ip(ns, "-j", "route", "show", "table", "12345").stdout
    assert ctl(rid, "reconcile")["writes"] == 0
    assert ip(ns, "-j", "route", "show", "table", "12345").stdout == foreign
    ip(
        ns,
        "route",
        "add",
        "blackhole",
        "203.0.113.0/24",
        "table",
        "10000",
        "proto",
        "99",
    )
    failed = ctl(rid, "reconcile", check=False)
    assert not failed["ok"] and failed["writes"] == 0 and "foreign" in failed["error"]
    ip(
        ns,
        "route",
        "del",
        "blackhole",
        "203.0.113.0/24",
        "table",
        "10000",
        "proto",
        "99",
    )
    ctl(rid, "reconcile")
    bad = copy.deepcopy(initial)
    bad["strategy"] = {
        "kind": "spraypoint",
        "params": {"p": 99999, "h": 1, "levels": 1, "design_degree": 3},
    }
    save(ROOT / "unsupported.json", bad)
    previous = ctl(rid, "dump")
    rejected = ctl(rid, "apply", ROOT / "unsupported.json", check=False)
    after = ctl(rid, "dump", check=False)
    assert not rejected["ok"] and rejected["writes"] == 0
    assert (
        after["state"] == previous["state"]
        and after["accepted_input_digest"] == previous["accepted_input_digest"]
    )
    ctl(rid, "reconcile")
    ip(ns, "route", "del", cidr, "table", "10000")
    assert not ctl(rid, "status", check=False)["converged"]
    assert ctl(rid, "reconcile")["writes"] > 0
    command("systemctl", "stop", f"spraypoint-r{rid}")
    recovery = command(
        "ip",
        "netns",
        "exec",
        ns,
        "spraypoint-fixture",
        "kernel-test",
        f"/etc/spraypoint-r{rid}.json",
    )
    (ROOT / "kernel-recovery.log").write_text(recovery.stdout)
    command("systemctl", "start", f"spraypoint-r{rid}")
    wait_for(
        lambda: (
            command(
                "spraypointctl",
                "--socket",
                f"/run/spraypoint-r{rid}/control.sock",
                "status",
                check=False,
            ).returncode
            == 0
        )
    )
    assert ctl(rid, "reconcile")["writes"] == 0
    assert (
        ctl(rid, "dump")["state"]["routers"][str(rid)] == baseline["routers"][str(rid)]
    )
    # Restart must recover accepted updates, not silently reload the bootstrap FIB.
    updated = copy.deepcopy(initial)
    updated["strategy"] = {"kind": "spf_ecmp"}
    save(ROOT / "persisted-update.json", updated)
    ctl(rid, "apply", ROOT / "persisted-update.json")
    accepted = ctl(rid, "dump")
    command("systemctl", "restart", f"spraypoint-r{rid}")
    wait_for(lambda: Path(f"/run/spraypoint-r{rid}/control.sock").exists())
    restored = ctl(rid, "dump")
    assert restored["accepted_input_digest"] == accepted["accepted_input_digest"]
    assert restored["state"] == accepted["state"]
    assert ctl(rid, "reconcile")["writes"] == 0
    save(ROOT / "baseline-input.json", initial)
    ctl(rid, "apply", ROOT / "baseline-input.json")
    invalid = copy.deepcopy(baseline)
    invalid["routers"][str(rid)]["pointing"].pop(
        str(next(h["id"] for h in initial["hosts"] if h["router"] != rid))
    )
    save(ROOT / "invalid-observation.json", invalid)
    assert (
        command(
            "spraypoint-fixture",
            "verify",
            ROOT / "baseline-input.json",
            ROOT / "invalid-observation.json",
            check=False,
        ).returncode
        != 0
    )


def main():
    fixture = Path(sys.argv[1])
    smoke = "--smoke" in sys.argv[2:]
    ROOT.mkdir(exist_ok=True)
    initial, manifest = load(fixture / "input.json"), load(fixture / "manifest.json")
    save(ROOT / "manifest.json", manifest)
    setup(manifest, initial)
    servers = []
    try:
        for r in manifest["routers"]:
            log = open(ROOT / f"host-{r['host']}.log", "w")
            proc = subprocess.Popen(
                [
                    "ip",
                    "netns",
                    "exec",
                    r["host_namespace"],
                    "python",
                    PROBE,
                    "serve",
                    r["host_address"],
                ],
                stdout=log,
                stderr=log,
            )
            servers.append((proc, log))
            wait_for(
                lambda r=r: (
                    "45000"
                    in command(
                        "ip", "netns", "exec", r["host_namespace"], "ss", "-lun"
                    ).stdout
                )
            )
        epoch = 0
        for strategy in [initial["strategy"], {"kind": "spf_ecmp"}]:
            base = copy.deepcopy(initial)
            base["strategy"] = strategy
            expected, summary = checkpoint(
                manifest, base, strategy["kind"] + "-baseline", epoch
            )
            if strategy["kind"] == "spraypoint" and manifest["require_source_revisit"]:
                assert summary["source_revisit"], "cube must exercise a source revisit"
            if epoch == 0:
                adversarial(manifest, base, expected)
            epoch += 1
            pids = {r["router"]: pid(r["router"]) for r in manifest["routers"]}
            cases = failure_cases(base, smoke=smoke)
            for kind, index, identifier in cases:
                inp = copy.deepcopy(base)
                inp["topology"]["links" if kind == "link" else "routers"][index][
                    "up"
                ] = False
                if kind == "link":
                    link = next(
                        link for link in manifest["links"] if link["id"] == identifier
                    )
                    ends = [
                        (f"r{e['router']}", e["interface"])
                        for e in [link["a"], link["b"]]
                    ]
                else:
                    router = next(
                        r for r in manifest["routers"] if r["router"] == identifier
                    )
                    ends = [
                        (router["namespace"], b["name"])
                        for b in router["bindings"]["interfaces"].values()
                    ]
                for ns, interface in ends:
                    ip(ns, "link", "set", interface, "down")
                checkpoint(
                    manifest, inp, f"{strategy['kind']}-{kind}-{identifier}-down", epoch
                )
                epoch += 1
                for ns, interface in ends:
                    ip(ns, "link", "set", interface, "up")
                checkpoint(
                    manifest,
                    base,
                    f"{strategy['kind']}-{kind}-{identifier}-restored",
                    epoch,
                    baseline=expected,
                )
                epoch += 1
                assert pids == {
                    r["router"]: pid(r["router"]) for r in manifest["routers"]
                }, "daemon restarted during failure experiment"
        expected_epochs = (
            2
            if smoke
            else 2 * (1 + 2 * (len(manifest["links"]) + len(manifest["routers"])))
        )
        assert epoch == expected_epochs, "exhaustive failure enumeration was incomplete"
        save(
            ROOT / "success.json",
            {
                "smoke": smoke,
                "checkpoints": epoch,
                "routers": len(manifest["routers"]),
                "links": len(manifest["links"]),
            },
        )
        print(f"PASS: {epoch} checkpoints", flush=True)
    finally:
        for proc, log in servers:
            proc.terminate()
            proc.wait(timeout=10)
            log.close()


if __name__ == "__main__":
    main()
