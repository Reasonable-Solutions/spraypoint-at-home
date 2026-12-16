"""Real-kernel Linux namespace flowlet experiment harness.

Routers run unmodified Linux FIBs installed by spraypointd. Host eth0 interfaces
attach the tc eBPF IP-in-UDP flowlet entropy shim (always returning TC_ACT_OK).
"""

from concurrent.futures import ThreadPoolExecutor
import copy
import json
import math
import os
from pathlib import Path
import platform
import random
import resource
import signal
import struct
import subprocess
import sys
import time

from fabric import (
    command,
    ctl,
    ip,
    ip_batch,
    load,
    save,
    setup,
    validate_path,
    wait_for,
)

ROOT = Path("/tmp/spraypoint-results")
OUTER_DPORT = 4799
# Keep server ports below Linux's default ephemeral range (32768-60999).
UDP_PORT = 16000
TCP_PORT = 17000
ROCE_PORT = 18000
SPFL_MAGIC = b"SPFL"
SPFL_HEADER = struct.Struct("!4sIIIQQ")  # magic, flow_id, burst_id, last, seq, tx_ns
BPF_CONFIG_FMT = struct.Struct("<QQQQQIIIIHHI")
BPF_STATS_FMT = struct.Struct("<12Q")
BPF_STATS_FIELDS = (
    "tx_packets",
    "tx_bytes",
    "gap_switches",
    "byte_switches",
    "per_pkt_switches",
    "rx_packets",
    "errors",
    "cut_armed",
    "cut_ack_drained",
    "cut_timeout",
    "ecn_ce_rx",
    "cong_triggers",
)

MODE_PASSTHROUGH = 0
MODE_STATIC = 1
MODE_FLOWLET = 2
MODE_PER_PACKET = 3
MODE_FLOWCUT = 4

FC_FLAG_ECN_TRIGGER = 1 << 0
FC_FLAG_DUPACK_TRIGGER = 1 << 1
FC_FLAG_ADAPTIVE_PAUSE = 1 << 2
FC_FLAG_ROCE_CNP_PACING = 1 << 3

ROCE_HW_COUNTER_FIELDS = (
    "sent_pkts",
    "rcvd_pkts",
    "out_of_seq_request",
    "out_of_sequence",
    "rcvd_seq_err",
    "duplicate_request",
    "rx_marked_pkts",
    "rcvd_rnr_err",
    "send_err",
    "retry_exceeded_err",
    "local_ack_timeout_err",
)


def hex_bytes(raw):
    return [f"{b:02x}" for b in raw]


def pack_bpf_config(
    mode,
    gap_ns=0,
    max_bytes=0,
    seed=1,
    generation=1,
    outer_dport=OUTER_DPORT,
    pause_ns=0,
    max_drain_ns=20_000_000,
    cooldown_ns=15_000_000,
    flags=0,
):
    return BPF_CONFIG_FMT.pack(
        gap_ns,
        max_bytes,
        pause_ns,
        max_drain_ns,
        cooldown_ns,
        mode,
        flags,
        seed,
        generation,
        outer_dport,
        0,
        0,
    )


def parse_mptcp_netstat(text):
    """Parse MPTcpExt counters from /proc/net/netstat."""
    lines = [line.strip() for line in text.splitlines() if line.startswith("MPTcpExt:")]
    if len(lines) < 2:
        return {}
    keys = lines[0].split()[1:]
    vals = [int(v) for v in lines[1].split()[1:]]
    return dict(zip(keys, vals))


def parse_roce_hw_counters_text(text):
    """Parse `rdma statistic show -j` JSON or `<counter> <val>` text into counter totals."""
    totals = {field: 0 for field in ROCE_HW_COUNTER_FIELDS}
    stripped = text.strip()
    if not stripped:
        return totals
    if stripped[0] in "[{":
        doc = json.loads(stripped)

        def _walk(node):
            if isinstance(node, list):
                for item in node:
                    _walk(item)
            elif isinstance(node, dict):
                for k, v in node.items():
                    if (
                        isinstance(v, int)
                        and not isinstance(v, bool)
                        and k not in ("port", "ifindex")
                    ):
                        totals[k] = totals.get(k, 0) + v
                    elif isinstance(v, (dict, list)):
                        _walk(v)

        _walk(doc)
        return totals
    for line in stripped.splitlines():
        parts = line.strip().split()
        if len(parts) == 2 and parts[1].isdigit():
            totals[parts[0]] = totals.get(parts[0], 0) + int(parts[1])
    return totals


def diff_roce_hw_counters(before, after):
    keys = sorted(set(before) | set(after))
    return {k: after.get(k, 0) - before.get(k, 0) for k in keys}


def parse_bpftool_percpu_stats(doc):
    """Parse bpftool -j map lookup output for a PERCPU_ARRAY of flowlet_stats."""
    totals = {field: 0 for field in BPF_STATS_FIELDS}
    if isinstance(doc, dict) and "formatted" in doc and "values" in doc["formatted"]:
        entries = doc["formatted"]["values"]
    elif isinstance(doc, dict) and "values" in doc:
        entries = doc["values"]
    else:
        raise ValueError(f"unexpected bpftool percpu output: {doc}")
    for entry in entries:
        val = entry["value"]
        if isinstance(val, dict):
            for field in BPF_STATS_FIELDS:
                totals[field] += int(val.get(field, 0))
        elif isinstance(val, list):
            raw = bytes(int(x, 16) if isinstance(x, str) else int(x) for x in val)
            assert len(raw) == BPF_STATS_FMT.size, f"bad stats size {len(raw)}"
            for field, num in zip(BPF_STATS_FIELDS, BPF_STATS_FMT.unpack(raw)):
                totals[field] += num
        else:
            raise ValueError(f"unexpected percpu value: {val}")
    return totals


def extract_bpf_prog_id(tc_filters):
    for item in tc_filters:
        opts = item.get("options") or {}
        for key in ("prog", "bpf"):
            sub = opts.get(key) or {}
            if "id" in sub:
                return int(sub["id"])
        if "id" in opts:
            return int(opts["id"])
    raise RuntimeError(f"no BPF program id found in tc filter output: {tc_filters}")


def parse_flowlet_pcap(
    path, router, indices, found, outer_dport=OUTER_DPORT, partial=False
):
    """Extract outer-UDP-encapped SPFL packets for path and flowlet verification."""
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
            if (
                packet[:2] != b"\x08\x00"
                or len(packet) < 20 + 20 + 8 + 20 + 8 + SPFL_HEADER.size
            ):
                continue
            iface = struct.unpack("!I", packet[4:8])[0]
            if (router, iface) not in indices:
                continue
            outer_ip = packet[20:]
            outer_ihl = (outer_ip[0] & 15) * 4
            if outer_ip[9] != 17 or outer_ihl != 20:
                continue
            outer_sport, dport = struct.unpack("!HH", outer_ip[20:24])
            if dport != outer_dport:
                continue
            inner_ip = outer_ip[28:]
            if len(inner_ip) < 20 + 8 + SPFL_HEADER.size:
                continue
            inner_ihl = (inner_ip[0] & 15) * 4
            if inner_ip[9] != 17 or len(inner_ip) < inner_ihl + 8 + SPFL_HEADER.size:
                continue
            payload = inner_ip[inner_ihl + 8 : inner_ihl + 8 + SPFL_HEADER.size]
            magic, flow_id, burst_id, _last, seq, _tx_ns = SPFL_HEADER.unpack(payload)
            if magic != SPFL_MAGIC:
                continue
            found.setdefault((flow_id, seq), []).append(
                (outer_ip[8], router, indices[(router, iface)], outer_sport, burst_id)
            )


def link_counter_deltas(before, after, elapsed_s, link_rate_bps):
    """Compute per-directed-link utilization, hop-work, and balance from counter snapshots."""
    rows = []
    for key in sorted(after):
        b = before[key]
        a = after[key]
        tx_bytes = a["tx_bytes"] - b["tx_bytes"]
        tx_packets = a["tx_packets"] - b["tx_packets"]
        qdisc_drops = a["qdisc_drops"] - b["qdisc_drops"]
        assert tx_bytes >= 0 and tx_packets >= 0 and qdisc_drops >= 0, (key, b, a)
        tx_bps = (tx_bytes * 8.0) / elapsed_s if elapsed_s > 0 else 0.0
        util = tx_bps / link_rate_bps if link_rate_bps > 0 else 0.0
        rows.append(
            {
                "link": key[0],
                "src": key[1],
                "dst": key[2],
                "tx_bytes": tx_bytes,
                "tx_packets": tx_packets,
                "qdisc_drops": qdisc_drops,
                "tx_bps": tx_bps,
                "utilization": util,
            }
        )
    utils = [r["utilization"] for r in rows]
    active = [u for u in utils if u > 0]
    jain = (
        (sum(active) ** 2) / (len(active) * sum(u * u for u in active))
        if active
        else 0.0
    )
    return {
        "peak_utilization": max(utils, default=0.0),
        "mean_utilization": sum(utils) / len(utils) if utils else 0.0,
        "total_fabric_tx_bytes": sum(r["tx_bytes"] for r in rows),
        "total_fabric_tx_packets": sum(r["tx_packets"] for r in rows),
        "total_qdisc_drops": sum(r["qdisc_drops"] for r in rows),
        "link_jain_fairness": jain,
        "links": rows,
    }


def jain_fairness(values):
    return (
        (sum(values) ** 2) / (len(values) * sum(v * v for v in values))
        if values and any(v > 0 for v in values)
        else 0.0
    )


def _pool_workers():
    return min(32, max(4, (os.cpu_count() or 8) * 2))


def tc_batch(ns, lines, check=True):
    if not lines:
        return
    args = ["ip", "netns", "exec", ns, "tc", "-batch", "-"]
    for start in range(0, len(lines), 512):
        chunk = "\n".join(lines[start : start + 512]) + "\n"
        p = subprocess.run(
            args, input=chunk, capture_output=True, text=True, timeout=300
        )
        if check and p.returncode:
            raise RuntimeError(
                f"{args}: {p.stdout}\n{p.stderr}\nINPUT:\n{chunk[:1000]}"
            )


def disable_offloads(ns, dev):
    ip(ns, "link", "set", "dev", dev, "gso_max_segs", "1")
    command(
        "ip",
        "netns",
        "exec",
        ns,
        "ethtool",
        "-K",
        dev,
        "tso",
        "off",
        "gso",
        "off",
        "gro",
        "off",
        "tx",
        "off",
        "rx",
        "off",
    )


def host_routers(manifest):
    """Return routers that have an attached host namespace (excludes Clos/Fat-Tree spines)."""
    return [r for r in manifest["routers"] if r.get("host_namespace")]


def warm_arp(manifest):
    """Install permanent fabric /31 and host-gateway ARP entries.

    Linux nexthop objects (`nexthop_select_path_hthr`) always consult
    `nexthop_is_good_nh()`, ignoring `fib_multipath_use_neigh=0`. On large
    fabrics (64-256 routers), dynamic ARP entries can be garbage-collected
    before traffic starts and briefly enter `NUD_INCOMPLETE` on packet #1,
    causing packet #2 of a static flow to skip the chosen nexthop. Permanent
    veth neighbor entries keep all UP links deterministically `NUD_VALID`.
    """
    workers = _pool_workers()
    h_routers = host_routers(manifest)

    def _router_links(r):
        rid, ns = r["router"], r["namespace"]
        return [
            ((rid, item["ifname"]), item["address"])
            for item in json.loads(ip(ns, "-j", "link", "show").stdout)
            if "address" in item
        ]

    def _host_eth0(r):
        rid, hns = r["router"], r["host_namespace"]
        for item in json.loads(ip(hns, "-j", "link", "show", "dev", "eth0").stdout):
            if "address" in item:
                return rid, item["address"]
        raise RuntimeError(f"missing eth0 MAC in {hns}")

    router_macs = {}
    host_macs = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for pairs in pool.map(_router_links, manifest["routers"]):
            router_macs.update(pairs)
        for rid, mac in pool.map(_host_eth0, h_routers):
            host_macs[rid] = mac

    neigh_by_ns = {}
    for link in manifest["links"]:
        a, b = link["a"], link["b"]
        mac_a = router_macs[(a["router"], a["interface"])]
        mac_b = router_macs[(b["router"], b["interface"])]
        neigh_by_ns.setdefault(f"r{a['router']}", []).append(
            f"neigh replace {b['address']} lladdr {mac_b} dev {a['interface']} nud permanent"
        )
        neigh_by_ns.setdefault(f"r{b['router']}", []).append(
            f"neigh replace {a['address']} lladdr {mac_a} dev {b['interface']} nud permanent"
        )
    for r in h_routers:
        rid = r["router"]
        r_mac = router_macs[(rid, r["host_interface"])]
        h_mac = host_macs[rid]
        neigh_by_ns.setdefault(r["host_namespace"], []).append(
            f"neigh replace {r['router_address']} lladdr {r_mac} dev eth0 nud permanent"
        )
        neigh_by_ns.setdefault(r["namespace"], []).append(
            f"neigh replace {r['host_address']} lladdr {h_mac} dev {r['host_interface']} nud permanent"
        )

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(
            pool.map(
                lambda item: ip_batch(item[1], ns=item[0]),
                sorted(neigh_by_ns.items()),
            )
        )


def configure_fabric_shaping_and_bpf(manifest, initial, cfg):
    """Configure MTU, offloads, calibrated tc shaping, ECN, and shared pinned host eBPF hooks."""
    rate = cfg["linkRateMbps"]
    delay = cfg["linkDelayMs"]
    limit_bytes = cfg["queueLimitBytes"]
    bpf_obj = cfg["bpfObject"]
    use_ecn = bool(cfg.get("ecn", False))
    ce_us = cfg.get("ecnCeThresholdUs")
    netem_limit = max(16, limit_bytes // 1500)
    workers = _pool_workers()

    # Mount bpffs outside /sys because `ip netns exec` remounts a fresh /sys.
    bpf_root = Path("/run/spraypoint-bpf")
    bpf_root.mkdir(exist_ok=True)
    if command("mountpoint", "-q", str(bpf_root), check=False).returncode != 0:
        command("mount", "-t", "bpf", "bpffs", str(bpf_root))

    router_fabric_devs = {}
    for link in manifest["links"]:
        for end in (link["a"], link["b"]):
            router_fabric_devs.setdefault(end["router"], []).append(end["interface"])

    def _cfg_router(r):
        rid = r["router"]
        ns = r["namespace"]
        f_devs = router_fabric_devs.get(rid, [])
        all_devs = list(f_devs)
        if r.get("host_namespace"):
            all_devs.append(r["host_interface"])
        if all_devs:
            ip_batch(
                [f"link set dev {d} mtu 1560 gso_max_segs 1" for d in all_devs],
                ns=ns,
            )
            command(
                "ip",
                "netns",
                "exec",
                ns,
                "sh",
                "-c",
                'for d in "$@"; do ethtool -K "$d" tso off gso off gro off tx off rx off; done',
                "sh",
                *all_devs,
            )
        tc_lines = []
        ce_tail = f" ce_threshold {int(ce_us)}us" if ce_us is not None else ""
        for dev in f_devs:
            tc_lines.append(
                f"qdisc replace dev {dev} root handle 1: netem delay {delay}ms limit 2000"
            )
            tc_lines.append(
                f"qdisc replace dev {dev} parent 1:1 handle 10: tbf rate {rate}mbit burst 128kbit limit {limit_bytes}"
            )
            if use_ecn:
                tc_lines.append(
                    f"qdisc replace dev {dev} parent 10:1 handle 20: fq_codel limit {netem_limit} target 2ms interval 10ms ecn{ce_tail}"
                )
        tc_batch(ns, tc_lines)
        # Distinct per-router ECMP seed avoids hop-1/hop-2 hash polarization on h>=2.
        rseed = (initial["seed"] + rid * 2654435761) % 4294967295 + 1
        command(
            "ip",
            "netns",
            "exec",
            ns,
            "sysctl",
            "-qw",
            f"net.ipv4.fib_multipath_hash_seed={rseed}",
        )

    def _cfg_host(r):
        rid = r["router"]
        hns = r["host_namespace"]
        # Give veth interfaces headroom for the 28-byte outer IP-in-UDP header while
        # locking inner host route MTU/MSS identically across passthrough and encap modes.
        ip_batch(
            [
                "link set dev eth0 mtu 1560 gso_max_segs 1",
                f"route replace default via {r['router_address']} mtu lock 1460 advmss 1420",
            ],
            ns=hns,
        )
        command(
            "ip",
            "netns",
            "exec",
            hns,
            "ethtool",
            "-K",
            "eth0",
            "tso",
            "off",
            "gso",
            "off",
            "gro",
            "off",
            "tx",
            "off",
            "rx",
            "off",
        )
        if use_ecn:
            command(
                "ip",
                "netns",
                "exec",
                hns,
                "sysctl",
                "-qw",
                "net.ipv4.tcp_ecn=1",
            )
        # Host root fq enables FlowCut EDT pacing (bpf_skb_set_tstamp) and BBR pacing.
        tc_batch(
            hns,
            [
                "qdisc replace dev eth0 root fq",
                "qdisc replace dev eth0 clsact",
            ],
        )
        pin_dir = bpf_root / f"sp_h{rid}"
        if pin_dir.exists():
            command("rm", "-rf", str(pin_dir))
        command(
            "bpftool",
            "prog",
            "loadall",
            bpf_obj,
            str(pin_dir),
            "pinmaps",
            str(pin_dir),
        )
        pinned_entries = sorted(pin_dir.iterdir())
        tc_filter_lines = []
        for direction in ("egress", "ingress"):
            prog_pin = next((p for p in pinned_entries if direction in p.name), None)
            assert prog_pin is not None, (
                f"missing pinned {direction} prog in {pin_dir}: "
                f"{[p.name for p in pinned_entries]}"
            )
            tc_filter_lines.append(
                f"filter replace dev eth0 {direction} bpf da pinned {prog_pin}"
            )
        tc_batch(hns, tc_filter_lines)
        cfg_pin = pin_dir / "config_map"
        stats_pin = pin_dir / "stats_map"
        assert cfg_pin.exists() and stats_pin.exists(), list(pin_dir.iterdir())
        return rid, {
            "config_map": str(cfg_pin),
            "stats_map": str(stats_pin),
        }

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(_cfg_router, manifest["routers"]))
    with ThreadPoolExecutor(max_workers=min(16, workers)) as pool:
        host_maps = dict(pool.map(_cfg_host, host_routers(manifest)))
    return host_maps


def set_mptcp_subflows(manifest, total_subflows):
    """Set per-host Linux MPTCP additional-subflow limit (total_subflows - 1)."""
    extra = max(1, total_subflows - 1)
    for r in host_routers(manifest):
        hns = r["host_namespace"]
        command(
            "ip",
            "netns",
            "exec",
            hns,
            "ip",
            "mptcp",
            "limits",
            "set",
            "subflows",
            str(extra),
            "add_addr_accepted",
            str(extra),
        )


def configure_host_mptcp(manifest, max_subflows=8):
    """Enable Linux MPTCP and register extra /24 host subflow endpoints."""
    for r in host_routers(manifest):
        hns = r["host_namespace"]
        h_mac = json.loads(ip(hns, "-j", "link", "show", "dev", "eth0").stdout)[0][
            "address"
        ]
        command("ip", "netns", "exec", hns, "sysctl", "-qw", "net.mptcp.enabled=1")
        command("ip", "netns", "exec", hns, "ip", "mptcp", "endpoint", "flush")
        octets = r["host_address"].split(".")
        base_prefix = ".".join(octets[:3])
        plen = r["prefix_length"]
        # Primary host IP (.1) handles the initial subflow; add extra /24 IPs for subflows.
        for idx in range(1, max_subflows):
            extra_ip = f"{base_prefix}.{10 + idx}"
            ip(hns, "address", "replace", f"{extra_ip}/{plen}", "dev", "eth0")
            ip(
                r["namespace"],
                "neigh",
                "replace",
                extra_ip,
                "lladdr",
                h_mac,
                "dev",
                r["host_interface"],
                "nud",
                "permanent",
            )
            command(
                "ip",
                "netns",
                "exec",
                hns,
                "ip",
                "mptcp",
                "endpoint",
                "add",
                extra_ip,
                "dev",
                "eth0",
                "subflow",
            )
    set_mptcp_subflows(manifest, max_subflows)


def read_mptcp_joins(manifest):
    total = 0
    for r in host_routers(manifest):
        out = command(
            "ip", "netns", "exec", r["host_namespace"], "cat", "/proc/net/netstat"
        ).stdout
        m = parse_mptcp_netstat(out)
        total += m.get("MPJoinAckRx", 0)
    return total


def configure_host_roce(manifest):
    """Create per-host SoftRoCE (rdma_rxe) devices inside isolated RDMA netns."""
    h_routers = host_routers(manifest)
    for r in h_routers:
        rid = r["router"]
        hns = r["host_namespace"]
        dev = f"rxe_h{rid}"
        command(
            "ip",
            "netns",
            "exec",
            hns,
            "rdma",
            "link",
            "add",
            dev,
            "type",
            "rxe",
            "netdev",
            "eth0",
        )
    root_rdma_devs = command("rdma", "dev", "show", check=False).stdout
    for r in h_routers:
        dev = f"rxe_h{r['router']}"
        if dev in root_rdma_devs:
            command("rdma", "dev", "set", dev, "netns", r["host_namespace"])

    def _wait_rxe(r):
        rid = r["router"]
        hns = r["host_namespace"]
        last_probe = [""]

        def _ready(hns=hns, rid=rid, lp=last_probe):
            res = command(
                "ip",
                "netns",
                "exec",
                hns,
                "env",
                "VERBS_LOG_LEVEL=3",
                "ibv_devinfo",
                "-d",
                f"rxe_h{rid}",
                "-v",
                check=False,
            )
            if "PORT_ACTIVE" in res.stdout and ":ffff:" in res.stdout.lower():
                return True
            diag = command(
                "ip",
                "netns",
                "exec",
                hns,
                "sh",
                "-c",
                "rdma system show 2>&1; rdma dev show 2>&1; rdma link show 2>&1; ls -la /etc/libibverbs.d /sys/class/infiniband 2>&1",
                check=False,
            ).stdout
            root_devs = command("rdma", "dev", "show", check=False).stdout
            lp[0] = (
                f"rc={res.returncode} out={res.stdout!r} err={res.stderr!r}\n"
                f"ROOT_DEVS:\n{root_devs}\nDIAG:\n{diag}"
            )
            return False

        try:
            wait_for(_ready, seconds=60)
        except RuntimeError as exc:
            raise RuntimeError(
                f"RoCE device rxe_h{rid} in {hns} not ready: {last_probe[0]}"
            ) from exc

    with ThreadPoolExecutor(max_workers=_pool_workers()) as pool:
        list(pool.map(_wait_rxe, h_routers))


def read_roce_hw_counters(manifest):
    totals = {field: 0 for field in ROCE_HW_COUNTER_FIELDS}

    def _read_one(r):
        out = command(
            "ip",
            "netns",
            "exec",
            r["host_namespace"],
            "rdma",
            "statistic",
            "show",
            "-j",
            check=False,
        ).stdout
        return parse_roce_hw_counters_text(out)

    with ThreadPoolExecutor(max_workers=_pool_workers()) as pool:
        for part in pool.map(_read_one, host_routers(manifest)):
            for k, v in part.items():
                totals[k] = totals.get(k, 0) + v
    return totals


def set_bpf_mode(
    host_maps,
    mode,
    gap_ns=0,
    max_bytes=0,
    seed=1,
    generation=1,
    pause_ns=0,
    max_drain_ns=20_000_000,
    cooldown_ns=15_000_000,
    flags=0,
):
    val = hex_bytes(
        pack_bpf_config(
            mode,
            gap_ns=gap_ns,
            max_bytes=max_bytes,
            seed=seed,
            generation=generation,
            pause_ns=pause_ns,
            max_drain_ns=max_drain_ns,
            cooldown_ns=cooldown_ns,
            flags=flags,
        )
    )

    def _upd(maps):
        command(
            "bpftool",
            "map",
            "update",
            "pinned",
            maps["config_map"],
            "key",
            "hex",
            "00",
            "00",
            "00",
            "00",
            "value",
            "hex",
            *val,
        )

    with ThreadPoolExecutor(max_workers=_pool_workers()) as pool:
        list(pool.map(_upd, host_maps.values()))


def read_bpf_stats(host_maps):
    totals = {field: 0 for field in BPF_STATS_FIELDS}

    def _lookup(maps):
        doc = json.loads(
            command(
                "bpftool",
                "-j",
                "map",
                "lookup",
                "pinned",
                maps["stats_map"],
                "key",
                "hex",
                "00",
                "00",
                "00",
                "00",
            ).stdout
        )
        return parse_bpftool_percpu_stats(doc)

    with ThreadPoolExecutor(max_workers=_pool_workers()) as pool:
        for part in pool.map(_lookup, host_maps.values()):
            for field in BPF_STATS_FIELDS:
                totals[field] += part[field]
    return totals


def diff_bpf_stats(before, after):
    return {field: after[field] - before[field] for field in BPF_STATS_FIELDS}


def read_fabric_counters(manifest):
    link_index = {}
    for link in manifest["links"]:
        a, b = link["a"], link["b"]
        link_index[(a["router"], a["interface"])] = (
            link["id"],
            a["router"],
            b["router"],
        )
        link_index[(b["router"], b["interface"])] = (
            link["id"],
            b["router"],
            a["router"],
        )

    def _read_router(r):
        rid, ns = r["router"], r["namespace"]
        links_json = json.loads(ip(ns, "-s", "-j", "link", "show").stdout)
        qdiscs_json = json.loads(
            command("ip", "netns", "exec", ns, "tc", "-s", "-j", "qdisc", "show").stdout
        )
        drops_by_dev = {}
        for q in qdiscs_json:
            dev = q.get("dev")
            if dev:
                drops_by_dev[dev] = drops_by_dev.get(dev, 0) + int(q.get("drops", 0))
        local = {}
        for item in links_json:
            name = item["ifname"]
            key = link_index.get((rid, name))
            if key is None:
                continue
            tx = item["stats64"]["tx"]
            local[key] = {
                "tx_bytes": int(tx["bytes"]),
                "tx_packets": int(tx["packets"]),
                "qdisc_drops": drops_by_dev.get(name, 0),
            }
        return local

    out = {}
    with ThreadPoolExecutor(max_workers=_pool_workers()) as pool:
        for local in pool.map(_read_router, manifest["routers"]):
            out.update(local)
    return out


def build_strategy_map(initial):
    """Build named routing strategies supported on the fixture's design."""
    strategy_map = {
        "spf_ecmp": {"kind": "spf_ecmp"},
        "wcmp": {"kind": "wcmp"},
        "wcmp_chernoff": {
            "kind": "chernoff_reweight",
            "base": {"kind": "wcmp"},
            "sketches": [],
            "max_weight": 252,
            "prune_subquantum": True,
        },
        "spray_spf_chernoff": {
            "kind": "chernoff_reweight",
            "base": {
                "kind": "spray_dag",
                "dag": {"mode": "shortest_path_dag"},
                "weights": {
                    "mode": "capacity_hop_decay",
                    "max_weight": 252,
                    "decay": 2,
                },
            },
            "sketches": [],
            "max_weight": 252,
            "prune_subquantum": True,
        },
        "spray_spf_chernoff_noisy": {
            "kind": "chernoff_reweight",
            "base": {
                "kind": "spray_dag",
                "dag": {"mode": "shortest_path_dag"},
                "weights": {
                    "mode": "capacity_hop_decay",
                    "max_weight": 252,
                    "decay": 2,
                },
            },
            "sketches": [],
            "max_weight": 252,
            "prune_subquantum": True,
        },
    }
    fanout_h = int(initial.get("strategy", {}).get("params", {}).get("h", 2))
    # Pluggable PointingDAG strategies (100% admissible on every connected topology).
    for dag_key, dag_obj in (
        ("spray_spf", {"mode": "shortest_path_dag"}),
        ("spray_slack1", {"mode": "slack1_dag"}),
        ("spray_bal", {"mode": "balanced_spf_dag", "max_fanout": fanout_h}),
        ("spray_mara", {"mode": "mara_dag", "shortest_first": False}),
        ("spray_maraspe", {"mode": "mara_dag", "shortest_first": True}),
        ("spray_harm", {"mode": "harmonic_dag"}),
        ("spray_srlg", {"mode": "srlg_diverse_dag", "domain_count": 2}),
    ):
        strategy_map[dag_key] = {
            "kind": "spray_dag",
            "dag": dag_obj,
            "weights": {"mode": "uniform"},
        }
        for decay in (2, 4, 8, 16):
            strategy_map[f"{dag_key}_nd{decay}"] = {
                "kind": "spray_dag",
                "dag": dag_obj,
                "weights": {
                    "mode": "normalized_hop_decay",
                    "max_weight": 252,
                    "decay": decay,
                },
            }
            strategy_map[f"{dag_key}_cap_d{decay}"] = {
                "kind": "spray_dag",
                "dag": dag_obj,
                "weights": {
                    "mode": "capacity_hop_decay",
                    "max_weight": 252,
                    "decay": decay,
                },
            }
        strategy_map[f"{dag_key}_ad"] = {
            "kind": "spray_dag",
            "dag": dag_obj,
            "weights": {
                "mode": "adaptive_hop_decay",
                "max_weight": 252,
                "min_decay": 2,
                "base_decay": 8,
                "max_decay": 16,
            },
        }
        strategy_map[f"{dag_key}_adp"] = {
            "kind": "spray_dag",
            "dag": dag_obj,
            "weights": {
                "mode": "adaptive_hop_decay",
                "max_weight": 252,
                "min_decay": 2,
                "base_decay": 8,
                "max_decay": 16,
                "prune_subquantum": True,
            },
        }
        strategy_map[f"{dag_key}_cap_adp"] = {
            "kind": "spray_dag",
            "dag": dag_obj,
            "weights": {
                "mode": "adaptive_capacity_hop_decay",
                "max_weight": 252,
                "min_decay": 2,
                "base_decay": 8,
                "max_decay": 16,
                "prune_subquantum": True,
            },
        }
    if initial["strategy"].get("kind") == "spraypoint":
        sp_params = initial["strategy"]["params"]
        strategy_map["spraypoint"] = initial["strategy"]
        strategy_map["spraypoint_d4"] = {
            "kind": "spraypoint_weighted",
            "params": sp_params,
            "weights": {"mode": "hop_decay", "max_weight": 16, "decay": 4},
        }
        strategy_map["spraypoint_u252_d4"] = {
            "kind": "spraypoint_weighted",
            "params": sp_params,
            "weights": {"mode": "hop_decay", "max_weight": 252, "decay": 4},
        }
        for decay in (2, 3, 4, 6, 8, 16):
            strategy_map[f"spraypoint_nd{decay}"] = {
                "kind": "spraypoint_weighted",
                "params": sp_params,
                "weights": {
                    "mode": "normalized_hop_decay",
                    "max_weight": 252,
                    "decay": decay,
                },
            }
        for decay in (4, 8, 16):
            strategy_map[f"spraypoint_nd{decay}p"] = {
                "kind": "spraypoint_weighted",
                "params": sp_params,
                "weights": {
                    "mode": "normalized_hop_decay",
                    "max_weight": 252,
                    "decay": decay,
                    "prune_subquantum": True,
                },
            }
        strategy_map["spraypoint_ad"] = {
            "kind": "spraypoint_weighted",
            "params": sp_params,
            "weights": {
                "mode": "adaptive_hop_decay",
                "max_weight": 252,
                "min_decay": 2,
                "base_decay": 8,
                "max_decay": 16,
            },
        }
        strategy_map["spraypoint_adp"] = {
            "kind": "spraypoint_weighted",
            "params": sp_params,
            "weights": {
                "mode": "adaptive_hop_decay",
                "max_weight": 252,
                "min_decay": 2,
                "base_decay": 8,
                "max_decay": 16,
                "prune_subquantum": True,
            },
        }
        strategy_map["spraypoint_ad12"] = {
            "kind": "spraypoint_weighted",
            "params": sp_params,
            "weights": {
                "mode": "adaptive_hop_decay",
                "max_weight": 252,
                "min_decay": 2,
                "base_decay": 6,
                "max_decay": 12,
            },
        }
        strategy_map["spraypoint_w8"] = {
            "kind": "spraypoint_weighted",
            "params": sp_params,
            "weights": {"mode": "shortest_bias", "shortest": 8, "detour": 1},
        }
        strategy_map["spraypoint_w4"] = {
            "kind": "spraypoint_weighted",
            "params": sp_params,
            "weights": {"mode": "shortest_bias", "shortest": 4, "detour": 1},
        }
    elif initial["strategy"].get("kind") == "spraypoint_weighted":
        sp_params = initial["strategy"]["params"]
        strategy_map["spraypoint_weighted"] = initial["strategy"]
        strategy_map["spraypoint"] = {"kind": "spraypoint", "params": sp_params}
    return strategy_map


def is_adaptive_strategy(strategy_obj):
    return bool(
        strategy_obj
        and strategy_obj.get("kind") in ("spraypoint_weighted", "spray_dag")
        and strategy_obj.get("weights", {}).get("mode")
        in ("adaptive_hop_decay", "adaptive_capacity_hop_decay")
    )


def build_chernoff_sketches(
    initial_inp,
    pairs,
    flows_per_pair,
    workload,
    noisy=False,
    seed=0,
    elastic_streams=1,
):
    """Build 2-counter `(sum_d, sum_d2)` flow sketches per active `(src_router, dst_host)`."""
    host_by_router = {h["router"]: h["id"] for h in initial_inp["hosts"]}
    has_mix = any(h for _, _, h in pairs) and any(not h for _, _, h in pairs)
    rng = random.Random(seed)
    acc = {}
    qps = max(1, int(flows_per_pair))
    q_elastic = max(1, int(elastic_streams))
    is_mixed_fct = workload in ("roce-mixed-fct", "tcp-mixed-fct")
    is_moe = workload == "roce-moe-alltoall"
    is_skewed_rate = workload in ("udp-burst", "tcp-chunked")
    for src, dst, is_heavy in pairs:
        if is_mixed_fct and not is_heavy:
            continue
        s_rid = int(src["router"])
        d_rid = int(dst["router"])
        d_hid = host_by_router.get(d_rid)
        if d_hid is None or s_rid == d_rid:
            continue
        if is_mixed_fct or (is_skewed_rate and has_mix and is_heavy):
            pair_vol = 400.0
        elif is_moe and has_mix and is_heavy:
            pair_vol = 280.0
        else:
            pair_vol = 100.0
        if noisy:
            pair_vol *= math.exp(rng.gauss(0.0, 0.25))
        d_flow = max(1, int(round(pair_vol / qps)))
        s1, s2, prev_q = acc.get((s_rid, d_hid), (0, 0, 1))
        acc[(s_rid, d_hid)] = (
            s1 + qps * d_flow,
            s2 + qps * d_flow * d_flow,
            max(prev_q, q_elastic),
        )
    # Mixed FCT adds background mice alongside heavy elephants; sketch a sparse
    # 4-peer-per-host bulk background so the LP stays compact on large fabrics.
    if is_mixed_fct:
        routers = sorted(host_by_router)
        n_r = len(routers)
        for idx_s, s_rid in enumerate(routers):
            for offset in range(1, min(5, n_r)):
                d_rid = routers[(idx_s + offset) % n_r]
                d_hid = host_by_router[d_rid]
                mice_n = 16
                mice_d = 4
                s1, s2, prev_q = acc.get((s_rid, d_hid), (0, 0, 1))
                acc[(s_rid, d_hid)] = (
                    s1 + mice_n * mice_d,
                    s2 + mice_n * mice_d * mice_d,
                    prev_q,
                )
    out = []
    for (s_rid, d_hid), (s1, s2, q_el) in sorted(acc.items()):
        if s1 <= 0 or s2 <= 0:
            continue
        item = {
            "src_router": s_rid,
            "dst_host": d_hid,
            "sum_d": s1,
            "sum_d2": s2,
        }
        if q_el > 1:
            item["elastic_streams"] = q_el
        out.append(item)
    return out


def reset_adaptive_routers(manifest):
    with ThreadPoolExecutor(max_workers=_pool_workers()) as pool:
        list(
            pool.map(lambda r: ctl(r["router"], "reset-adaptive"), manifest["routers"])
        )


def snapshot_adaptive_status(manifest):
    def _stat(r):
        rid = r["router"]
        return rid, ctl(rid, "status").get("adaptive")

    items = {}
    with ThreadPoolExecutor(max_workers=_pool_workers()) as pool:
        for rid, st in pool.map(_stat, manifest["routers"]):
            if st:
                items[rid] = st
    if not items:
        return None
    decays = [s["current_decay"] for s in items.values()]
    return {
        "updates_total": sum(s["updates"] for s in items.values()),
        "min_decay_seen": min(s["min_decay_seen"] for s in items.values()),
        "max_decay_seen": max(s["max_decay_seen"] for s in items.values()),
        "current_min_decay": min(decays),
        "current_max_decay": max(decays),
        "current_mean_decay": round(sum(decays) / len(decays), 2),
        "current_decays": {
            str(rid): s["current_decay"] for rid, s in sorted(items.items())
        },
        "peak_hotspot": max((s["last_hotspot"] for s in items.values()), default=0.0),
        "peak_diffuse": max((s["last_diffuse"] for s in items.values()), default=0.0),
    }


def _extract_resolved_weights(expected):
    """Extract per-(router, dst_host, context) group weights in canonical (router, dst, ctx) order."""
    resolved = []
    for r_str, fib in sorted(
        expected.get("routers", {}).items(), key=lambda kv: int(kv[0])
    ):
        rid = int(r_str)
        groups = fib.get("groups", {})
        dsts = sorted(
            {int(d) for d in fib.get("spray", {})}
            | {int(d) for d in fib.get("pointing", {})}
        )
        for dst in dsts:
            d_str = str(dst)
            for ctx in ("spray", "pointing"):
                entry = (fib.get(ctx) or {}).get(d_str) or {}
                action = entry.get("action") or {}
                if action.get("kind") != "group":
                    continue
                hops = groups.get(str(action["id"])) or []
                if hops:
                    resolved.append(
                        {
                            "router": rid,
                            "dst_host": dst,
                            "context": ctx,
                            "hops": [
                                [int(h["link"]), int(h["neighbor"]), int(h["weight"])]
                                for h in hops
                            ],
                        }
                    )
    return resolved


def apply_strategy(manifest, initial, strategy, stage):
    inp = copy.deepcopy(initial)
    inp["strategy"] = strategy
    input_path = stage / "input.json"
    save(input_path, inp)
    command("spraypoint-fixture", "expected", input_path, stage / "expected.json")
    expected = load(stage / "expected.json")

    apply_path = input_path
    if strategy.get("kind") == "chernoff_reweight" and strategy.get("sketches"):
        resolved_inp = copy.deepcopy(inp)
        resolved_inp["strategy"]["resolved"] = _extract_resolved_weights(expected)
        apply_path = stage / "input_resolved.json"
        save(apply_path, resolved_inp)

    def _apply_one(r):
        rid = r["router"]
        ctl(rid, "apply", apply_path)
        dumped = ctl(rid, "dump")["state"]["routers"]
        assert ctl(rid, "reconcile")["writes"] == 0, "reconciliation not idempotent"
        return dumped

    observed = {"routers": {}}
    with ThreadPoolExecutor(max_workers=_pool_workers()) as pool:
        for dumped in pool.map(_apply_one, manifest["routers"]):
            observed["routers"].update(dumped)
    assert observed == expected, "observed FIB differs from expected"
    r0_id = str(manifest["routers"][0]["router"])
    r0_has_wcmp = any(
        nh.get("weight", 1) > 1
        for g in expected["routers"].get(r0_id, {}).get("groups", {}).values()
        for nh in g
    )
    if r0_has_wcmp and len(manifest["routers"]) >= 3:
        nh_json = json.loads(
            ip(manifest["routers"][0]["namespace"], "-j", "nexthop", "show").stdout
        )
        assert any(
            m.get("weight", 1) > 1 for nh in nh_json for m in nh.get("group", [])
        ), f"kernel NHA_GROUP lacked non-unit weights: {nh_json[:4]}"
    return inp, observed


def apply_static_link_failures(manifest, initial, down_links):
    """Bring specified `[router_a, router_b]` fabric links down before benchmarking."""
    if not down_links:
        return []
    targets = {tuple(sorted((int(a), int(b)))) for a, b in down_links}
    matched_ids = set()
    matched_pairs = set()
    for lnk in manifest["links"]:
        pair = tuple(sorted((int(lnk["a"]["router"]), int(lnk["b"]["router"]))))
        if pair in targets:
            matched_ids.add(lnk["id"])
            matched_pairs.add(pair)
            for end in (lnk["a"], lnk["b"]):
                ip(f"r{end['router']}", "link", "set", "dev", end["interface"], "down")
    missing = targets - matched_pairs
    assert not missing, f"downLinks pairs not found in manifest: {sorted(missing)}"
    for lnk in initial["topology"]["links"]:
        if lnk["id"] in matched_ids:
            lnk["up"] = False
    return sorted(matched_ids)


def _spray_alt_share(fib, src_router_id, dst_host_id):
    r_state = fib["routers"][str(src_router_id)]
    action = r_state["spray"][str(dst_host_id)]["action"]
    if action["kind"] != "group":
        return 0.0, 1
    group = r_state["groups"][str(action["id"])]
    if len(group) < 2:
        return 0.0, len(group)
    weights = [int(h.get("weight", 1)) for h in group]
    total = sum(weights)
    return (1.0 - (max(weights) / total) if total > 0 else 0.0), len(group)


def verify_flowlet_switching(
    manifest, inp, fib, host_maps, stage, generation, link_rate_mbps=100
):
    """Capture outer UDP 4799 packets and prove path compliance + single-tuple switching."""
    routers = manifest["routers"]
    h_routers = host_routers(manifest)
    src = h_routers[0]
    dst = h_routers[-1]
    best_alt, best_len = _spray_alt_share(fib, src["router"], dst["host"])
    if best_alt < 0.15:
        for cand_s in h_routers[: min(8, len(h_routers))]:
            for cand_d in reversed(h_routers):
                if cand_s["router"] == cand_d["router"]:
                    continue
                alt, glen = _spray_alt_share(fib, cand_s["router"], cand_d["host"])
                if alt > best_alt:
                    src, dst, best_alt, best_len = cand_s, cand_d, alt, glen
                if best_alt >= 0.40:
                    break
            if best_alt >= 0.40:
                break
    multi_hop_target = 2 if (best_len >= 2 and best_alt >= 0.05) else 1
    checks = [
        ("static", MODE_STATIC, 0, 0, 1400, 1400 * 8, 5000, 1200, 1),
        (
            "gap-2ms",
            MODE_FLOWLET,
            2_000_000,
            0,
            1360,
            1360 * 4,
            6000,
            1200,
            multi_hop_target,
        ),
        (
            "bytes-16k",
            MODE_FLOWLET,
            0,
            16384,
            1360,
            16384 * 8,
            0,
            1200,
            multi_hop_target,
        ),
    ]

    def _router_indices(r):
        ns, rid = r["namespace"], r["router"]
        reverse = {b["name"]: int(i) for i, b in r["bindings"]["interfaces"].items()}
        return [
            ((rid, link["ifindex"]), reverse[link["ifname"]])
            for link in json.loads(ip(ns, "-j", "link", "show").stdout)
            if link["ifname"] in reverse
        ]

    indices = {}
    with ThreadPoolExecutor(max_workers=_pool_workers()) as pool:
        for pairs in pool.map(_router_indices, routers):
            indices.update(pairs)

    pcap_buf = (
        "1024" if len(routers) > 64 else ("4096" if len(routers) > 32 else "16384")
    )
    summary = {}
    for idx, (
        name,
        mode,
        gap_ns,
        max_bytes,
        payload_bytes,
        burst_bytes,
        gap_us,
        duration_ms,
        min_first_hops,
    ) in enumerate(checks):
        gen = generation + idx
        sub = stage / name
        sub.mkdir()
        set_bpf_mode(
            host_maps, mode, gap_ns=gap_ns, max_bytes=max_bytes, seed=77, generation=gen
        )
        bpf_before = read_bpf_stats(host_maps)

        captures = []
        for r in routers:
            ns, rid = r["namespace"], r["router"]
            log = open(sub / f"cap-r{rid}.log", "w")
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
                    "160",
                    "-B",
                    pcap_buf,
                    "-Q",
                    "out",
                    "-i",
                    "any",
                    "-y",
                    "LINUX_SLL2",
                    "-w",
                    str(sub / f"r{rid}.pcap"),
                    f"udp dst port {OUTER_DPORT}",
                ],
                stdout=subprocess.DEVNULL,
                stderr=log,
            )
            captures.append((proc, log, rid))

        stop_file = sub / "stop"
        server_out = sub / "server.json"
        srv = subprocess.Popen(
            [
                "ip",
                "netns",
                "exec",
                dst["host_namespace"],
                "spraypoint-flowlet-bench",
                "udp-server",
                f"{dst['host_address']}:{UDP_PORT}",
                str(stop_file),
                str(server_out),
            ]
        )
        try:
            for _, _, rid in captures:
                wait_for(
                    lambda rid=rid: (
                        "listening on" in (sub / f"cap-r{rid}.log").read_text()
                    )
                )
            wait_for(
                lambda: (
                    f":{UDP_PORT}"
                    in command(
                        "ip", "netns", "exec", dst["host_namespace"], "ss", "-lun"
                    ).stdout
                )
            )
            job_path = sub / "job.json"
            client_out = sub / "client.json"
            save(
                job_path,
                {
                    "bind_ip": src["host_address"],
                    "start_barrier": None,
                    "duration_ms": duration_ms,
                    "flows": [
                        {
                            "flow_id": 0,
                            "dst": f"{dst['host_address']}:{UDP_PORT}",
                            "dst_host": dst["host"],
                            "payload_bytes": payload_bytes,
                            "burst_bytes": burst_bytes,
                            "gap_us": gap_us,
                            "burst_rate_bps": min(
                                40_000_000, int(link_rate_mbps * 600_000)
                            ),
                        }
                    ],
                },
            )
            command(
                "ip",
                "netns",
                "exec",
                src["host_namespace"],
                "spraypoint-flowlet-bench",
                "udp-client",
                str(job_path),
                str(client_out),
            )
            stop_file.touch()
            assert srv.wait(timeout=30) == 0
            time.sleep(0.25)
        finally:
            if srv.poll() is None:
                srv.kill()
                srv.wait()
            for proc, log, _ in captures:
                proc.send_signal(signal.SIGINT)
                proc.wait(timeout=10)
                log.close()

        bpf_delta = diff_bpf_stats(bpf_before, read_bpf_stats(host_maps))
        assert bpf_delta["errors"] == 0, f"BPF errors in {name}: {bpf_delta}"

        found = {}
        for proc, _, rid in captures:
            assert proc.returncode == 0
            text = (sub / f"cap-r{rid}.log").read_text()
            assert "0 packets dropped by kernel" in text, (
                f"capture drop in {name}: {text}"
            )
            parse_flowlet_pcap(sub / f"r{rid}.pcap", rid, indices, found)

        srv_report = load(server_out)
        assert srv_report["received_packets"] >= 20, (
            f"too few packets in {name}: {srv_report}"
        )

        first_hops = set()
        first_hop_counts = {}
        first_hop_samples = {}
        outer_sports = set()
        validated = 0
        for (_fid, seq), hops in sorted(found.items()):
            # Verify every hop of this packet uses one consistent outer_sport and valid FIB hops.
            sports = {h[3] for h in hops}
            assert len(sports) == 1, f"outer_sport changed mid-flight: {hops}"
            outer_sports.update(sports)
            records = [(h[0], h[1], h[2]) for h in hops]
            path, _revisit = validate_path(records, src["host"], dst["host"], fib, inp)
            nh = path[0]["neighbor"]
            first_hops.add(nh)
            first_hop_counts[nh] = first_hop_counts.get(nh, 0) + 1
            if len(first_hop_samples.get(nh, [])) < 5:
                first_hop_samples.setdefault(nh, []).append((seq, hops))
            validated += 1
        assert validated == srv_report["received_packets"], (
            f"validated {validated} != received {srv_report['received_packets']}"
        )
        if name == "static":
            if len(outer_sports) != 1 or len(first_hops) != 1:
                src_ns = src["namespace"]
                diag_sys = command(
                    "ip",
                    "netns",
                    "exec",
                    src_ns,
                    "sysctl",
                    "net.ipv4.fib_multipath_hash_policy",
                    "net.ipv4.fib_multipath_hash_seed",
                    "net.ipv4.fib_multipath_use_neigh",
                    check=False,
                ).stdout.strip()
                diag_nh = ip(src_ns, "nexthop", "show", check=False).stdout.strip()
                diag_rt = ip(
                    src_ns, "route", "show", "table", "10000", check=False
                ).stdout.strip()
                diag_neigh = ip(src_ns, "neigh", "show", check=False).stdout.strip()
                print(
                    f"STATIC_DIAG counts={first_hop_counts} samples={first_hop_samples}\n"
                    f"SYSCTL:\n{diag_sys}\nNEIGH:\n{diag_neigh}\n"
                    f"NEXTHOP:\n{diag_nh[:2000]}\nROUTE_10000:\n{diag_rt[:2000]}",
                    file=sys.stderr,
                    flush=True,
                )
            assert len(outer_sports) == 1 and len(first_hops) == 1, (
                f"static mode must stay pinned: sports={outer_sports}, hops={first_hops}, "
                f"counts={first_hop_counts}"
            )
        else:
            assert len(outer_sports) >= 2, (
                f"{name} did not rotate outer_sport: {outer_sports}"
            )
            assert len(first_hops) >= min_first_hops, (
                f"{name} did not exercise multiple first hops: {first_hops}"
            )
            if name == "gap-2ms":
                assert bpf_delta["gap_switches"] > 0, bpf_delta
            if name == "bytes-16k":
                assert bpf_delta["byte_switches"] > 0, bpf_delta

        for _, _, rid in captures:
            (sub / f"r{rid}.pcap").unlink()

        summary[name] = {
            "validated_packets": validated,
            "outer_sports_seen": len(outer_sports),
            "distinct_first_hops": sorted(first_hops),
            "bpf_stats": bpf_delta,
            "ooo_rate": srv_report["out_of_order_rate"],
        }
    return summary, generation + len(checks)


def find_physical_ring(routers, links):
    """Find a deterministic 1-hop Hamiltonian cycle over host-attached routers.

    Returns `[(src_router, dst_router, True), ...]` of length `len(routers)` where
    every step `(src, dst)` traverses a direct physical fabric link in `links`, or
    `None` when the host-router subgraph has no Hamiltonian cycle (e.g. bipartite
    Clos / Fat-Tree fabrics where host routers only connect through spines).
    """
    n = len(routers)
    if n < 3 or not links:
        return None
    by_id = {r["router"]: r for r in routers}
    adj = {rid: set() for rid in by_id}
    for link in links:
        a = link["a"]["router"]
        b = link["b"]["router"]
        if a in adj and b in adj and a != b:
            adj[a].add(b)
            adj[b].add(a)
    if any(len(nbrs) < 2 for nbrs in adj.values()):
        return None

    start = routers[0]["router"]
    visited = {start}
    path = [start]
    budget = [250_000]

    def _dfs(cur):
        if len(path) == n:
            return start in adj[cur]
        if budget[0] <= 0:
            return False
        budget[0] -= 1
        for rid, nbrs in adj.items():
            if rid not in visited:
                avail = sum(
                    1 for w in nbrs if w not in visited or w == cur or w == start
                )
                if avail < 2:
                    return False
        cands = sorted(
            (u for u in adj[cur] if u not in visited),
            key=lambda u: (sum(1 for w in adj[u] if w not in visited), u),
        )
        for nxt in cands:
            visited.add(nxt)
            path.append(nxt)
            if _dfs(nxt):
                return True
            path.pop()
            visited.remove(nxt)
        return False

    if not _dfs(start):
        return None
    return [(by_id[path[i]], by_id[path[(i + 1) % n]], True) for i in range(n)]


def traffic_pairs(routers, pattern, links=None):
    n = len(routers)
    if pattern == "elephant-4":
        return [
            (routers[2 * i], routers[2 * i + 1], True) for i in range(min(4, n // 2))
        ]
    if pattern == "elephant-pairs":
        # Pick up to 4 vertex-disjoint directly connected neighbor pairs so every
        # pair has exactly 1 shortest path (single-link ceiling) under SPF/ECMP.
        # On bipartite fabrics (Clos/Fat-Tree) without direct host-to-host links,
        # fall back to 4 vertex-disjoint host pairs (`elephant-4`).
        by_id = {r["router"]: r for r in routers}
        used = set()
        selected = []
        for link in links or []:
            a = link["a"]["router"]
            b = link["b"]["router"]
            if a in by_id and b in by_id and a not in used and b not in used:
                used.add(a)
                used.add(b)
                selected.append((by_id[a], by_id[b], True))
                if len(selected) == min(4, n // 2):
                    break
        if not selected:
            return traffic_pairs(routers, "elephant-4", links)
        return selected
    if pattern == "ring":
        return [(routers[i], routers[(i + 1) % n], True) for i in range(n)]
    if pattern == "physical-ring":
        cyc = find_physical_ring(routers, links)
        if cyc is not None:
            return cyc
        return traffic_pairs(routers, "ring", links)
    if pattern == "skewed-permutation":
        # Full cyclic permutation, with 4 spaced heavy pairs.
        heavy = {0, n // 4, n // 2, (3 * n) // 4}
        return [(routers[i], routers[(i + 2) % n], i in heavy) for i in range(n)]
    if pattern == "uniform-permutation":
        return [(routers[i], routers[(i + 2) % n], True) for i in range(n)]
    if pattern in ("moe-4", "moe-8", "moe-16"):
        # Sharded MoE token dispatch/combine: each rank exchanges tokens with up to
        # `k` expert peers per step, including 1 globally popular hot expert (`heavy=True`)
        # so skewed token gating stresses both fabric paths and hot-expert fan-in.
        target_k = int(pattern.split("-")[1])
        k = min(target_k, max(0, n - 1))
        if k == 0:
            return []
        num_hot = max(2, min(n, max(4, n // 6)))
        hot_list = sorted({(m * n) // num_hot for m in range(num_hot)})
        pairs = []
        for i in range(n):
            chosen = []
            seen = {i}
            for offset in range(len(hot_list)):
                h_idx = hot_list[(i + offset) % len(hot_list)]
                if h_idx not in seen:
                    seen.add(h_idx)
                    chosen.append((routers[i], routers[h_idx], True))
                    break
            step = 1
            while len(chosen) < k and step <= n * 2:
                cand = (i + step * 3 + 1) % n
                if cand not in seen:
                    seen.add(cand)
                    chosen.append((routers[i], routers[cand], False))
                step += 1
            if len(chosen) < k:
                for cand in range(n):
                    if cand not in seen and len(chosen) < k:
                        seen.add(cand)
                        chosen.append((routers[i], routers[cand], False))
            pairs.extend(chosen)
        return pairs
    if pattern == "all-pairs":
        return [
            (routers[i], routers[j], False)
            for i in range(n)
            for j in range(n)
            if i != j
        ]
    raise ValueError(f"unknown pattern: {pattern}")


def _percentile(sorted_vals, pct):
    if not sorted_vals:
        return 0.0
    idx = (len(sorted_vals) - 1) * pct // 100
    return float(sorted_vals[idx])


def aggregate_tcp_transport(cli_reports, srv_reports, elapsed_s):
    """Aggregate TCP metrics using wall-clock goodput so async short flows never inflate totals."""
    all_cli_flows = [f for r in cli_reports for f in r["flows"]]
    sent_bytes = sum(f["sent_bytes"] for f in all_cli_flows)
    rx_bytes = sum(r["received_bytes"] for r in srv_reports)
    wall_sent_bps = (sent_bytes * 8.0) / elapsed_s if elapsed_s > 0 else 0.0
    wall_rx_bps = (rx_bytes * 8.0) / elapsed_s if elapsed_s > 0 else 0.0
    sum_flow_rx_bps = sum(r["goodput_bps"] for r in srv_reports)
    infos = [f["tcp_info"] for f in all_cli_flows if f.get("tcp_info") is not None]
    qp_errors = sum(int(f.get("qp_errors", 0)) for f in all_cli_flows)
    flow_rates = [f["goodput_bps"] for r in srv_reports for f in r["flows"]]
    out = {
        "sent_bytes": sent_bytes,
        "sent_bps": wall_sent_bps,
        "received_bytes": rx_bytes,
        "received_bps": wall_rx_bps,
        "sum_flow_goodput_bps": sum_flow_rx_bps,
        "tcp_total_retrans": sum(i["total_retrans"] for i in infos),
        "tcp_max_reordering": max((i["reordering"] for i in infos), default=0),
        "tcp_mean_rtt_us": (
            sum(i["rtt_us"] for i in infos) / len(infos) if infos else 0.0
        ),
        "tcp_lost": sum(i["lost"] for i in infos),
        "flow_jain_fairness": jain_fairness(flow_rates),
    }
    if qp_errors or any("qp_errors" in f for f in all_cli_flows):
        out["roce_qp_errors"] = qp_errors

    mice_samples = sorted(
        lat
        for f in all_cli_flows
        if f.get("role") == "mouse"
        for lat in f.get("sample_latencies_us", [])
    )
    if mice_samples:
        out["mice_count"] = len(mice_samples)
        out["mice_fct_p50_ms"] = _percentile(mice_samples, 50) / 1000.0
        out["mice_fct_p95_ms"] = _percentile(mice_samples, 95) / 1000.0
        out["mice_fct_p99_ms"] = _percentile(mice_samples, 99) / 1000.0
        out["mice_fct_mean_ms"] = (sum(mice_samples) / len(mice_samples)) / 1000.0
        ele_bytes = sum(
            f["sent_bytes"] for f in all_cli_flows if f.get("role") == "elephant"
        )
        out["elephant_goodput_bps"] = (
            (ele_bytes * 8.0) / elapsed_s if elapsed_s > 0 else 0.0
        )

    ring_flows = [f for f in all_cli_flows if f.get("role") == "ring"]
    if ring_flows:
        ring_samples = sorted(
            lat for f in ring_flows for lat in f.get("sample_latencies_us", [])
        )
        out["ring_barrier_ms"] = max(f["elapsed_ms"] for f in ring_flows)
        out["ring_rounds_min"] = min(f["chunks_sent"] for f in ring_flows)
        out["ring_step_p50_ms"] = _percentile(ring_samples, 50) / 1000.0
        out["ring_step_p95_ms"] = _percentile(ring_samples, 95) / 1000.0
        out["ring_step_p99_ms"] = _percentile(ring_samples, 99) / 1000.0

    moe_flows = [f for f in all_cli_flows if f.get("role") == "moe"]
    if moe_flows:
        moe_samples = sorted(
            lat for f in moe_flows for lat in f.get("sample_latencies_us", [])
        )
        out["moe_barrier_ms"] = max(f["elapsed_ms"] for f in moe_flows)
        out["moe_rounds_min"] = min(f["chunks_sent"] for f in moe_flows)
        out["moe_step_p50_ms"] = _percentile(moe_samples, 50) / 1000.0
        out["moe_step_p95_ms"] = _percentile(moe_samples, 95) / 1000.0
        out["moe_step_p99_ms"] = _percentile(moe_samples, 99) / 1000.0

    p1_bytes = sum(
        f["sent_bytes"] for f in all_cli_flows if f.get("role") == "phase1_hotspot"
    )
    p2_bytes = sum(
        f["sent_bytes"] for f in all_cli_flows if f.get("role") == "phase2_diffuse"
    )
    p3_bytes = sum(
        f["sent_bytes"] for f in all_cli_flows if f.get("role") == "phase3_hotspot"
    )
    if p1_bytes or p2_bytes or p3_bytes:
        phase_s = elapsed_s / 3.0 if elapsed_s > 0 else 1.0
        out["phase1_hotspot_bps"] = (p1_bytes * 8.0) / phase_s
        out["phase2_diffuse_bps"] = (p2_bytes * 8.0) / phase_s
        out["phase3_hotspot_bps"] = (p3_bytes * 8.0) / phase_s

    max_secs = max((len(f.get("interval_bytes", [])) for f in all_cli_flows), default=0)
    if max_secs > 0:
        buckets = [0] * max_secs
        for f in all_cli_flows:
            for idx, b in enumerate(f.get("interval_bytes", [])):
                buckets[idx] += b
        out["interval_mbps"] = [round((b * 8.0) / 1e6, 2) for b in buckets]

    return out


def set_host_tcp_cc(manifest, cc):
    """Configure per-host TCP congestion control (host eth0 always keeps root fq)."""
    # Restricted CCs like dctcp must be allowlisted in root netns before child netns use.
    avail = command(
        "sysctl", "-n", "net.ipv4.tcp_available_congestion_control"
    ).stdout.split()
    assert cc in avail, f"TCP CC {cc!r} not available: {avail}"
    command(
        "sysctl",
        "-qw",
        f"net.ipv4.tcp_allowed_congestion_control={' '.join(avail)}",
    )
    for r in host_routers(manifest):
        hns = r["host_namespace"]
        command(
            "ip",
            "netns",
            "exec",
            hns,
            "sysctl",
            "-qw",
            f"net.ipv4.tcp_congestion_control={cc}",
        )


def _inject_busiest_link_failure(
    manifest, initial, strategy_obj, links_before, sub, reconverge
):
    """Fail the busiest active fabric link; if reconverge=True, pick the busiest valid-FIB link."""
    links_mid = read_fabric_counters(manifest)
    by_link = {}
    for (lid, _src, _dst), after in links_mid.items():
        delta = after["tx_bytes"] - links_before[(lid, _src, _dst)]["tx_bytes"]
        by_link[lid] = by_link.get(lid, 0) + delta
    ranked = sorted(by_link.items(), key=lambda kv: (-kv[1], kv[0]))
    link_by_id = {lnk["id"]: lnk for lnk in manifest["links"]}
    chosen = None
    fail_inp = None
    for lid, _tx in ranked:
        if not reconverge:
            chosen = link_by_id[lid]
            break
        cand = copy.deepcopy(initial)
        cand["strategy"] = strategy_obj
        for lnk in cand["topology"]["links"]:
            if lnk["id"] == lid:
                lnk["up"] = False
        cand_path = sub / f"fail-cand-{lid}.json"
        save(cand_path, cand)
        probe = command(
            "spraypoint-fixture",
            "expected",
            cand_path,
            sub / f"fail-exp-{lid}.json",
            check=False,
        )
        if probe.returncode == 0:
            chosen = link_by_id[lid]
            fail_inp = cand_path
            break
    if chosen is None:
        return None
    for end in (chosen["a"], chosen["b"]):
        ip(f"r{end['router']}", "link", "set", "dev", end["interface"], "down")
    if reconverge and fail_inp is not None:
        for r in manifest["routers"]:
            ctl(r["router"], "apply", fail_inp)
    return chosen


def _restore_failed_link(manifest, initial, strategy_obj, failed_link, sub, reconverge):
    if failed_link is None:
        return
    for end in (failed_link["a"], failed_link["b"]):
        ip(f"r{end['router']}", "link", "set", "dev", end["interface"], "up")
    # Bringing a veth link down flushes Linux kernel routes/nexthops referencing that
    # interface even in blackhole mode (reconverge=False), so ALWAYS re-apply the clean
    # baseline FIB and re-warm /31 ARP before the next cell starts.
    restore_inp = copy.deepcopy(initial)
    restore_inp["strategy"] = strategy_obj
    restore_path = sub / "restore.json"
    save(restore_path, restore_inp)
    for r in manifest["routers"]:
        ctl(r["router"], "apply", restore_path)
    command(
        "ip",
        "netns",
        "exec",
        f"r{failed_link['a']['router']}",
        "ping",
        "-c",
        "1",
        "-W",
        "1",
        failed_link["b"]["address"],
    )


def run_cell(
    manifest,
    cfg,
    host_maps,
    stage,
    label,
    strategy_name,
    pattern,
    workload,
    treatment,
    generation,
    duration_ms,
    tcp_cc="cubic",
    initial_inp=None,
    strategy_obj=None,
    failure_at_ms=None,
    failure_reconverge=True,
):
    sub = stage / label
    sub.mkdir()
    print(f"starting cell {label}", file=sys.stderr, flush=True)
    adaptive_active = is_adaptive_strategy(strategy_obj)
    if adaptive_active:
        reset_adaptive_routers(manifest)
    set_bpf_mode(
        host_maps,
        mode=treatment["mode"],
        gap_ns=treatment["gap_ns"],
        max_bytes=treatment["max_bytes"],
        seed=treatment.get("seed", 101),
        generation=generation,
        pause_ns=treatment.get("pause_ns", 0),
        max_drain_ns=treatment.get("max_drain_ns", 20_000_000),
        cooldown_ns=treatment.get("cooldown_ns", 15_000_000),
        flags=treatment.get("flags", 0),
    )

    routers = host_routers(manifest)
    pairs = traffic_pairs(routers, pattern, manifest["links"])
    flows_per_pair = treatment["flows_per_pair"]
    is_roce_cell = workload.startswith("roce-") or bool(treatment.get("roce", False))
    use_mptcp = bool(treatment.get("mptcp", False))
    subflow_mult = (
        int(treatment.get("qps_per_flow", 1))
        if is_roce_cell
        else (int(treatment.get("mptcp_subflows", 4)) if use_mptcp else 1)
    )
    effective_streams = max(1, flows_per_pair * max(1, subflow_mult))
    if (
        strategy_obj
        and strategy_obj.get("kind") == "chernoff_reweight"
        and initial_inp is not None
    ):
        noisy = strategy_name.endswith("_noisy")
        det_seed = 202617
        if noisy:
            for ch in f"{strategy_name}:{pattern}:{workload}:{effective_streams}":
                det_seed = (det_seed * 131 + ord(ch)) & 0xFFFFFFFF
        sketches = build_chernoff_sketches(
            initial_inp,
            pairs,
            effective_streams,
            workload,
            noisy=noisy,
            seed=det_seed,
        )
        allow_prune = bool(strategy_obj.get("prune_subquantum", True)) and (
            treatment["mode"] != MODE_FLOWCUT
        )
        sketch_sig = (
            str(stage),
            strategy_name,
            allow_prune,
            json.dumps(sketches, sort_keys=True),
        )
        if getattr(run_cell, "_last_chernoff_sig", None) != sketch_sig:
            cell_strat = copy.deepcopy(strategy_obj)
            cell_strat["sketches"] = sketches
            cell_strat["prune_subquantum"] = allow_prune
            chernoff_stage = sub / "chernoff-fib"
            chernoff_stage.mkdir()
            apply_strategy(manifest, initial_inp, cell_strat, chernoff_stage)
            run_cell._last_chernoff_sig = sketch_sig
    if use_mptcp:
        set_mptcp_subflows(manifest, int(treatment.get("mptcp_subflows", 4)))
    barrier = sub / "start.barrier"
    stop_file = sub / "stop.barrier"

    dst_routers = sorted({dst["router"] for _, dst, _ in pairs})
    src_routers = sorted({src["router"] for src, _, _ in pairs})
    router_by_id = {r["router"]: r for r in routers}
    idx_by_router = {r["router"]: i for i, r in enumerate(routers)}

    is_udp = workload == "udp-burst"
    is_roce = workload.startswith("roce-") or bool(treatment.get("roce", False))
    base_port = UDP_PORT if is_udp else (ROCE_PORT if is_roce else TCP_PORT)
    port = base_port + (generation % 1000)
    bench_bin = "spraypoint-roce-bench" if is_roce else "spraypoint-flowlet-bench"
    srv_cmd = (
        "roce-server"
        if is_roce
        else (
            "udp-server" if is_udp else ("mptcp-server" if use_mptcp else "tcp-server")
        )
    )
    cli_cmd = "roce-client" if is_roce else ("udp-client" if is_udp else "tcp-client")

    # For mixed FCT and 3-phase shift, every host participates across the schedule.
    if workload in (
        "tcp-mixed-fct",
        "tcp-phase-shift",
        "roce-mixed-fct",
        "roce-phase-shift",
    ):
        dst_routers = sorted({r["router"] for r in routers})
        src_routers = sorted({r["router"] for r in routers})
    hotspot_pairs = (
        traffic_pairs(routers, "elephant-pairs", manifest["links"])
        if workload in ("tcp-phase-shift", "roce-phase-shift")
        else []
    )
    diffuse_pairs = (
        traffic_pairs(routers, "skewed-permutation", manifest["links"])
        if workload in ("tcp-phase-shift", "roce-phase-shift")
        else []
    )

    servers = []
    for rid in dst_routers:
        r = router_by_id[rid]
        out = sub / f"srv-r{rid}.json"
        log = open(sub / f"srv-r{rid}.log", "w")
        proc = subprocess.Popen(
            [
                "ip",
                "netns",
                "exec",
                r["host_namespace"],
                bench_bin,
                srv_cmd,
                f"{r['host_address']}:{port}",
                str(stop_file),
                str(out),
            ],
            stdout=log,
            stderr=log,
        )
        servers.append((rid, proc, log, out))

    ss_flag = "-lun" if is_udp else "-ltn"

    def _wait_srv(rid):
        hns = router_by_id[rid]["host_namespace"]
        wait_for(
            lambda hns=hns, f=ss_flag: (
                f":{port}" in command("ip", "netns", "exec", hns, "ss", f).stdout
            ),
            seconds=60,
        )

    with ThreadPoolExecutor(max_workers=_pool_workers()) as pool:
        list(pool.map(_wait_srv, dst_routers))

    roce_ele_chunk = 16384 if is_roce else 262144
    clients = []
    next_flow_id = 1
    for rid in src_routers:
        src = router_by_id[rid]
        my_pairs = [(dst, heavy) for s, dst, heavy in pairs if s["router"] == rid]
        flow_specs = []
        if workload in ("tcp-mixed-fct", "roce-mixed-fct"):
            # Heavy pairs run background continuous elephants; every host also sends 64 KB RPC mice.
            for dst, heavy in my_pairs:
                if heavy:
                    for _ in range(flows_per_pair):
                        flow_specs.append(
                            {
                                "flow_id": next_flow_id,
                                "dst": f"{dst['host_address']}:{port}",
                                "dst_host": dst["host"],
                                "chunk_bytes": roce_ele_chunk,
                                "think_us": 0,
                                "mode": "bulk",
                                "role": "elephant",
                            }
                        )
                        next_flow_id += 1
            mouse_dst = routers[(idx_by_router[rid] + 3) % len(routers)]
            if mouse_dst["router"] == rid:
                mouse_dst = routers[(idx_by_router[rid] + 1) % len(routers)]
            flow_specs.append(
                {
                    "flow_id": next_flow_id,
                    "dst": f"{mouse_dst['host_address']}:{port}",
                    "dst_host": mouse_dst["host"],
                    "chunk_bytes": 65536,
                    "think_us": 25000,
                    "mode": "rpc",
                    "start_delay_ms": 350,
                    "role": "mouse",
                }
            )
            next_flow_id += 1
        elif workload in ("tcp-allreduce-ring", "roce-allreduce-ring"):
            ring_rounds = 4 if duration_ms <= 3000 else 8
            ring_chunk = (
                131072
                if duration_ms <= 3000
                else (262144 if (len(routers) >= 64 or duration_ms <= 4500) else 524288)
            )
            for dst, _heavy in my_pairs:
                flow_specs.append(
                    {
                        "flow_id": next_flow_id,
                        "dst": f"{dst['host_address']}:{port}",
                        "dst_host": dst["host"],
                        "chunk_bytes": ring_chunk,
                        "think_us": 0,
                        "mode": "fixed",
                        "rounds": ring_rounds,
                        "role": "ring",
                    }
                )
                next_flow_id += 1
        elif workload == "roce-moe-alltoall":
            moe_rounds = 4 if duration_ms <= 3000 else 6
            fanout = max(1, len(my_pairs))
            cold_chunk = 16384 if fanout > 8 else 32768
            hot_chunk = 49152 if fanout > 8 else 81920
            for dst, heavy in my_pairs:
                flow_specs.append(
                    {
                        "flow_id": next_flow_id,
                        "dst": f"{dst['host_address']}:{port}",
                        "dst_host": dst["host"],
                        "chunk_bytes": hot_chunk if heavy else cold_chunk,
                        "think_us": 0,
                        "mode": "alltoall",
                        "rounds": moe_rounds,
                        "role": "moe",
                    }
                )
                next_flow_id += 1
        elif workload in ("tcp-phase-shift", "roce-phase-shift"):
            phase_ms = max(1000, duration_ms // 3)
            my_hot = [dst for s, dst, _ in hotspot_pairs if s["router"] == rid]
            my_diff = [dst for s, dst, _ in diffuse_pairs if s["router"] == rid]
            for dst in my_hot:
                for _ in range(flows_per_pair):
                    flow_specs.append(
                        {
                            "flow_id": next_flow_id,
                            "dst": f"{dst['host_address']}:{port}",
                            "dst_host": dst["host"],
                            "chunk_bytes": roce_ele_chunk,
                            "think_us": 0,
                            "mode": "bulk",
                            "start_delay_ms": 0,
                            "active_ms": phase_ms,
                            "role": "phase1_hotspot",
                        }
                    )
                    next_flow_id += 1
            for dst in my_diff:
                for _ in range(flows_per_pair):
                    flow_specs.append(
                        {
                            "flow_id": next_flow_id,
                            "dst": f"{dst['host_address']}:{port}",
                            "dst_host": dst["host"],
                            "chunk_bytes": roce_ele_chunk,
                            "think_us": 0,
                            "mode": "bulk",
                            "start_delay_ms": phase_ms,
                            "active_ms": phase_ms,
                            "role": "phase2_diffuse",
                        }
                    )
                    next_flow_id += 1
            for dst in my_hot:
                for _ in range(flows_per_pair):
                    flow_specs.append(
                        {
                            "flow_id": next_flow_id,
                            "dst": f"{dst['host_address']}:{port}",
                            "dst_host": dst["host"],
                            "chunk_bytes": roce_ele_chunk,
                            "think_us": 0,
                            "mode": "bulk",
                            "start_delay_ms": 2 * phase_ms,
                            "active_ms": phase_ms,
                            "role": "phase3_hotspot",
                        }
                    )
                    next_flow_id += 1
        else:
            for dst, heavy in my_pairs:
                for _ in range(flows_per_pair):
                    if is_udp:
                        if pattern == "skewed-permutation":
                            burst_bytes = (131072 if heavy else 16384) // flows_per_pair
                            gap_us = 3000 if heavy else 12000
                            rate_bps = (
                                800_000_000 if heavy else 40_000_000
                            ) // flows_per_pair
                        elif pattern == "uniform-permutation":
                            burst_bytes = 65536 // flows_per_pair
                            gap_us = 3500
                            rate_bps = 400_000_000 // flows_per_pair
                        else:
                            # All-pairs: scale per-pair rate so aggregate matches ~16 * 100 Mbps
                            burst_bytes = max(1360 * 4, 16384 // flows_per_pair)
                            gap_us = 6000
                            rate_bps = max(5_000_000, 60_000_000 // flows_per_pair)
                        flow_specs.append(
                            {
                                "flow_id": next_flow_id,
                                "dst": f"{dst['host_address']}:{port}",
                                "dst_host": dst["host"],
                                "payload_bytes": 1360,
                                "burst_bytes": max(1360, burst_bytes),
                                "gap_us": gap_us,
                                "burst_rate_bps": rate_bps,
                            }
                        )
                    else:
                        if workload == "tcp-chunked":
                            chunk_bytes = (
                                262144 if heavy or pattern != "all-pairs" else 65536
                            ) // flows_per_pair
                            think_us = 5000
                        elif is_roce:
                            chunk_bytes = 16384
                            think_us = 0
                        else:
                            chunk_bytes = 262144
                            think_us = 0
                        flow_specs.append(
                            {
                                "flow_id": next_flow_id,
                                "dst": f"{dst['host_address']}:{port}",
                                "dst_host": dst["host"],
                                "chunk_bytes": max(16384, chunk_bytes),
                                "think_us": think_us,
                            }
                        )
                    next_flow_id += 1
        job_path = sub / f"job-r{rid}.json"
        out_path = sub / f"cli-r{rid}.json"
        job_doc = {
            "bind_ip": src["host_address"],
            "start_barrier": str(barrier),
            "duration_ms": duration_ms,
            "flows": flow_specs,
        }
        if is_roce:
            job_doc["qps_per_flow"] = int(treatment.get("qps_per_flow", 1))
            if "window_wqes" in treatment:
                job_doc["window_wqes"] = int(treatment["window_wqes"])
            job_doc["ecn"] = bool(cfg.get("ecn", False))
        elif not is_udp and use_mptcp:
            job_doc["mptcp"] = True
        save(job_path, job_doc)
        log = open(sub / f"cli-r{rid}.log", "w")
        proc = subprocess.Popen(
            [
                "ip",
                "netns",
                "exec",
                src["host_namespace"],
                bench_bin,
                cli_cmd,
                str(job_path),
                str(out_path),
            ],
            stdout=log,
            stderr=log,
        )
        clients.append((rid, proc, log, out_path))

    time.sleep(0.5 if (is_roce and len(routers) >= 64) else (0.25 if is_roce else 0.15))
    bpf_before = read_bpf_stats(host_maps)
    links_before = read_fabric_counters(manifest)
    mptcp_before = read_mptcp_joins(manifest) if use_mptcp else 0
    roce_before = read_roce_hw_counters(manifest) if is_roce else None
    t0 = time.monotonic()
    barrier.touch()

    failed_link = None
    phase_snapshots = []
    try:
        if (
            failure_at_ms is not None
            and initial_inp is not None
            and strategy_obj is not None
        ):
            time.sleep(failure_at_ms / 1000.0)
            failed_link = _inject_busiest_link_failure(
                manifest,
                initial_inp,
                strategy_obj,
                links_before,
                sub,
                reconverge=bool(failure_reconverge),
            )
        elif adaptive_active and workload in ("tcp-phase-shift", "roce-phase-shift"):
            phase_ms = max(1000, duration_ms // 3)
            for p_idx in range(3):
                target_s = ((p_idx + 0.85) * phase_ms) / 1000.0
                rem_s = target_s - (time.monotonic() - t0)
                if rem_s > 0:
                    time.sleep(rem_s)
                snap = snapshot_adaptive_status(manifest)
                if snap is not None:
                    phase_snapshots.append(snap)
        for rid, proc, log, _ in clients:
            code = proc.wait(timeout=max(60, duration_ms // 1000 + 30))
            log.close()
            assert code == 0, (
                f"client r{rid} failed in {label}: {(sub / f'cli-r{rid}.log').read_text()}"
            )
        stop_file.touch()
        for rid, proc, log, _ in servers:
            code = proc.wait(timeout=60)
            log.close()
            assert code == 0, (
                f"server r{rid} failed in {label}: {(sub / f'srv-r{rid}.log').read_text()}"
            )
    finally:
        if failed_link is not None:
            _restore_failed_link(
                manifest,
                initial_inp,
                strategy_obj,
                failed_link,
                sub,
                reconverge=bool(failure_reconverge),
            )
        for _, proc, log, _ in clients + servers:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            if not log.closed:
                log.close()

    elapsed_s = time.monotonic() - t0
    adaptive_summary = snapshot_adaptive_status(manifest) if adaptive_active else None
    if adaptive_summary is not None and phase_snapshots:
        adaptive_summary["phases"] = phase_snapshots
    links_after = read_fabric_counters(manifest)
    bpf_delta = diff_bpf_stats(bpf_before, read_bpf_stats(host_maps))
    mptcp_joins = (read_mptcp_joins(manifest) - mptcp_before) if use_mptcp else 0
    roce_delta = (
        diff_roce_hw_counters(roce_before, read_roce_hw_counters(manifest))
        if is_roce and roce_before is not None
        else None
    )
    assert bpf_delta["errors"] == 0, f"BPF errors in {label}: {bpf_delta}"

    link_metrics = link_counter_deltas(
        links_before, links_after, elapsed_s, cfg["linkRateMbps"] * 1e6
    )

    cli_reports = [load(out) for _, _, _, out in clients]
    srv_reports = [load(out) for _, _, _, out in servers]

    if is_udp:
        sent_pkts = sum(f["sent_packets"] for r in cli_reports for f in r["flows"])
        sent_bytes = sum(f["sent_bytes"] for r in cli_reports for f in r["flows"])
        sent_bps = sum(f["sent_bps"] for r in cli_reports for f in r["flows"])
        rx_pkts = sum(r["received_packets"] for r in srv_reports)
        rx_bytes = sum(r["received_bytes"] for r in srv_reports)
        rx_bps = sum(r["goodput_bps"] for r in srv_reports)
        ooo_pkts = sum(r["out_of_order_packets"] for r in srv_reports)
        max_ooo = max((r["max_reorder_extent"] for r in srv_reports), default=0)
        flow_rates = [f["goodput_bps"] for r in srv_reports for f in r["flows"]]
        transport = {
            "sent_packets": sent_pkts,
            "sent_bytes": sent_bytes,
            "sent_bps": sent_bps,
            "received_packets": rx_pkts,
            "received_bytes": rx_bytes,
            "received_bps": rx_bps,
            "loss_rate": (sent_pkts - rx_pkts) / sent_pkts if sent_pkts else 0.0,
            "out_of_order_packets": ooo_pkts,
            "out_of_order_rate": ooo_pkts / rx_pkts if rx_pkts else 0.0,
            "max_reorder_extent": max_ooo,
            "flow_jain_fairness": jain_fairness(flow_rates),
        }
    else:
        transport = aggregate_tcp_transport(cli_reports, srv_reports, elapsed_s)
        if use_mptcp:
            transport["mptcp_joins"] = mptcp_joins
        if roce_delta is not None:
            transport["roce_hw"] = roce_delta
        if failed_link is not None:
            transport["failed_link"] = failed_link["id"]
            transport["failure_reconverge"] = bool(failure_reconverge)

    result = {
        "label": label,
        "strategy": strategy_name,
        "pattern": pattern,
        "workload": workload,
        "tcp_cc": tcp_cc,
        "treatment": treatment["name"],
        "gap_ns": treatment["gap_ns"],
        "max_bytes": treatment["max_bytes"],
        "flows_per_pair": flows_per_pair,
        "mptcp": use_mptcp,
        "elapsed_s": elapsed_s,
        "bpf": bpf_delta,
        "links": {k: v for k, v in link_metrics.items() if k != "links"},
        "transport": transport,
    }
    if is_roce:
        result["qps_per_flow"] = int(treatment.get("qps_per_flow", 1))
    if adaptive_summary is not None:
        result["adaptive"] = adaptive_summary
    save(sub / "result.json", result)
    ad_tag = ""
    if adaptive_summary is not None:
        ad_tag = (
            f" ad_upd={adaptive_summary['updates_total']}"
            f"[{adaptive_summary['min_decay_seen']}..{adaptive_summary['max_decay_seen']}]"
        )
    roce_tag = ""
    if roce_delta is not None:
        oos_val = roce_delta.get(
            "out_of_seq_request", roce_delta.get("out_of_sequence", 0)
        )
        roce_tag = (
            f" oos={oos_val}"
            f" nak={roce_delta.get('rcvd_seq_err', 0)}"
            f" dup={roce_delta.get('duplicate_request', 0)}"
        )
    print(
        f"cell {label}: rx={transport['received_bps'] / 1e6:.1f} Mbps "
        f"peak_util={link_metrics['peak_utilization']:.3f} "
        f"gap={bpf_delta['gap_switches']} byte={bpf_delta['byte_switches']} "
        f"cut={bpf_delta['cut_armed']}/{bpf_delta['cut_ack_drained']} "
        f"ecn={bpf_delta['ecn_ce_rx']} cong={bpf_delta['cong_triggers']}"
        + (f" joins={mptcp_joins}" if use_mptcp else "")
        + roce_tag
        + ad_tag,
        file=sys.stderr,
        flush=True,
    )
    return result


def treatments():
    return {
        "passthrough-1": {
            "name": "passthrough-1",
            "mode": MODE_PASSTHROUGH,
            "gap_ns": 0,
            "max_bytes": 0,
            "flows_per_pair": 1,
        },
        "static-1": {
            "name": "static-1",
            "mode": MODE_STATIC,
            "gap_ns": 0,
            "max_bytes": 0,
            "flows_per_pair": 1,
        },
        "gap-0.5ms": {
            "name": "gap-0.5ms",
            "mode": MODE_FLOWLET,
            "gap_ns": 500_000,
            "max_bytes": 0,
            "flows_per_pair": 1,
        },
        "gap-2ms": {
            "name": "gap-2ms",
            "mode": MODE_FLOWLET,
            "gap_ns": 2_000_000,
            "max_bytes": 0,
            "flows_per_pair": 1,
        },
        "gap-5ms": {
            "name": "gap-5ms",
            "mode": MODE_FLOWLET,
            "gap_ns": 5_000_000,
            "max_bytes": 0,
            "flows_per_pair": 1,
        },
        "gap-15ms": {
            "name": "gap-15ms",
            "mode": MODE_FLOWLET,
            "gap_ns": 15_000_000,
            "max_bytes": 0,
            "flows_per_pair": 1,
        },
        "bytes-only-64k": {
            "name": "bytes-only-64k",
            "mode": MODE_FLOWLET,
            "gap_ns": 0,
            "max_bytes": 65536,
            "flows_per_pair": 1,
        },
        "bytes-only-256k": {
            "name": "bytes-only-256k",
            "mode": MODE_FLOWLET,
            "gap_ns": 0,
            "max_bytes": 262144,
            "flows_per_pair": 1,
        },
        "bytes-only-512k": {
            "name": "bytes-only-512k",
            "mode": MODE_FLOWLET,
            "gap_ns": 0,
            "max_bytes": 524288,
            "flows_per_pair": 1,
        },
        "bytes-only-1m": {
            "name": "bytes-only-1m",
            "mode": MODE_FLOWLET,
            "gap_ns": 0,
            "max_bytes": 1048576,
            "flows_per_pair": 1,
        },
        "bytes-64k": {
            "name": "bytes-64k",
            "mode": MODE_FLOWLET,
            "gap_ns": 5_000_000,
            "max_bytes": 65536,
            "flows_per_pair": 1,
        },
        "bytes-256k": {
            "name": "bytes-256k",
            "mode": MODE_FLOWLET,
            "gap_ns": 5_000_000,
            "max_bytes": 262144,
            "flows_per_pair": 1,
        },
        "bytes-1m": {
            "name": "bytes-1m",
            "mode": MODE_FLOWLET,
            "gap_ns": 5_000_000,
            "max_bytes": 1048576,
            "flows_per_pair": 1,
        },
        "per-packet": {
            "name": "per-packet",
            "mode": MODE_PER_PACKET,
            "gap_ns": 0,
            "max_bytes": 0,
            "flows_per_pair": 1,
        },
        "flowcut-64k": {
            "name": "flowcut-64k",
            "mode": MODE_FLOWCUT,
            "gap_ns": 5_000_000,
            "max_bytes": 65536,
            "pause_ns": 2_000_000,
            "max_drain_ns": 15_000_000,
            "cooldown_ns": 15_000_000,
            "flags": FC_FLAG_ADAPTIVE_PAUSE,
            "flows_per_pair": 1,
        },
        "flowcut-256k": {
            "name": "flowcut-256k",
            "mode": MODE_FLOWCUT,
            "gap_ns": 5_000_000,
            "max_bytes": 262144,
            "pause_ns": 2_000_000,
            "max_drain_ns": 15_000_000,
            "cooldown_ns": 15_000_000,
            "flags": FC_FLAG_ADAPTIVE_PAUSE,
            "flows_per_pair": 1,
        },
        "flowcut-ecn": {
            "name": "flowcut-ecn",
            "mode": MODE_FLOWCUT,
            "gap_ns": 5_000_000,
            "max_bytes": 0,
            "pause_ns": 2_000_000,
            "max_drain_ns": 15_000_000,
            "cooldown_ns": 15_000_000,
            "flags": (
                FC_FLAG_ECN_TRIGGER | FC_FLAG_DUPACK_TRIGGER | FC_FLAG_ADAPTIVE_PAUSE
            ),
            "flows_per_pair": 1,
        },
        "flowcut-ecn-only": {
            "name": "flowcut-ecn-only",
            "mode": MODE_FLOWCUT,
            "gap_ns": 0,
            "max_bytes": 0,
            "pause_ns": 2_000_000,
            "max_drain_ns": 15_000_000,
            "cooldown_ns": 15_000_000,
            "flags": (
                FC_FLAG_ECN_TRIGGER | FC_FLAG_DUPACK_TRIGGER | FC_FLAG_ADAPTIVE_PAUSE
            ),
            "flows_per_pair": 1,
        },
        "flowcut-ecn-25ms": {
            "name": "flowcut-ecn-25ms",
            "mode": MODE_FLOWCUT,
            "gap_ns": 25_000_000,
            "max_bytes": 0,
            "pause_ns": 2_000_000,
            "max_drain_ns": 15_000_000,
            "cooldown_ns": 15_000_000,
            "flags": (
                FC_FLAG_ECN_TRIGGER | FC_FLAG_DUPACK_TRIGGER | FC_FLAG_ADAPTIVE_PAUSE
            ),
            "flows_per_pair": 1,
        },
        "flowcut-ecn-10ms": {
            "name": "flowcut-ecn-10ms",
            "mode": MODE_FLOWCUT,
            "gap_ns": 10_000_000,
            "max_bytes": 0,
            "pause_ns": 2_000_000,
            "max_drain_ns": 15_000_000,
            "cooldown_ns": 15_000_000,
            "flags": (
                FC_FLAG_ECN_TRIGGER | FC_FLAG_DUPACK_TRIGGER | FC_FLAG_ADAPTIVE_PAUSE
            ),
            "flows_per_pair": 1,
        },
        "flowcut-ecn-50ms": {
            "name": "flowcut-ecn-50ms",
            "mode": MODE_FLOWCUT,
            "gap_ns": 50_000_000,
            "max_bytes": 0,
            "pause_ns": 2_000_000,
            "max_drain_ns": 15_000_000,
            "cooldown_ns": 15_000_000,
            "flags": (
                FC_FLAG_ECN_TRIGGER | FC_FLAG_DUPACK_TRIGGER | FC_FLAG_ADAPTIVE_PAUSE
            ),
            "flows_per_pair": 1,
        },
        "flowcut-ecn-cd5": {
            "name": "flowcut-ecn-cd5",
            "mode": MODE_FLOWCUT,
            "gap_ns": 25_000_000,
            "max_bytes": 0,
            "pause_ns": 2_000_000,
            "max_drain_ns": 15_000_000,
            "cooldown_ns": 5_000_000,
            "flags": (
                FC_FLAG_ECN_TRIGGER | FC_FLAG_DUPACK_TRIGGER | FC_FLAG_ADAPTIVE_PAUSE
            ),
            "flows_per_pair": 1,
        },
        "flowcut-ecn-cd50": {
            "name": "flowcut-ecn-cd50",
            "mode": MODE_FLOWCUT,
            "gap_ns": 25_000_000,
            "max_bytes": 0,
            "pause_ns": 2_000_000,
            "max_drain_ns": 15_000_000,
            "cooldown_ns": 50_000_000,
            "flags": (
                FC_FLAG_ECN_TRIGGER | FC_FLAG_DUPACK_TRIGGER | FC_FLAG_ADAPTIVE_PAUSE
            ),
            "flows_per_pair": 1,
        },
        "mptcp-4-static": {
            "name": "mptcp-4-static",
            "mode": MODE_STATIC,
            "gap_ns": 0,
            "max_bytes": 0,
            "flows_per_pair": 1,
            "mptcp": True,
            "mptcp_subflows": 4,
        },
        "mptcp-4-flowcut-ecn": {
            "name": "mptcp-4-flowcut-ecn",
            "mode": MODE_FLOWCUT,
            "gap_ns": 5_000_000,
            "max_bytes": 0,
            "pause_ns": 2_000_000,
            "max_drain_ns": 15_000_000,
            "cooldown_ns": 15_000_000,
            "flags": (
                FC_FLAG_ECN_TRIGGER | FC_FLAG_DUPACK_TRIGGER | FC_FLAG_ADAPTIVE_PAUSE
            ),
            "flows_per_pair": 1,
            "mptcp": True,
            "mptcp_subflows": 4,
        },
        "mptcp-4-ecn-only": {
            "name": "mptcp-4-ecn-only",
            "mode": MODE_FLOWCUT,
            "gap_ns": 0,
            "max_bytes": 0,
            "pause_ns": 2_000_000,
            "max_drain_ns": 15_000_000,
            "cooldown_ns": 15_000_000,
            "flags": (
                FC_FLAG_ECN_TRIGGER | FC_FLAG_DUPACK_TRIGGER | FC_FLAG_ADAPTIVE_PAUSE
            ),
            "flows_per_pair": 1,
            "mptcp": True,
            "mptcp_subflows": 4,
        },
        "mptcp-4-ecn-25ms": {
            "name": "mptcp-4-ecn-25ms",
            "mode": MODE_FLOWCUT,
            "gap_ns": 25_000_000,
            "max_bytes": 0,
            "pause_ns": 2_000_000,
            "max_drain_ns": 15_000_000,
            "cooldown_ns": 15_000_000,
            "flags": (
                FC_FLAG_ECN_TRIGGER | FC_FLAG_DUPACK_TRIGGER | FC_FLAG_ADAPTIVE_PAUSE
            ),
            "flows_per_pair": 1,
            "mptcp": True,
            "mptcp_subflows": 4,
        },
        "mptcp-8-static": {
            "name": "mptcp-8-static",
            "mode": MODE_STATIC,
            "gap_ns": 0,
            "max_bytes": 0,
            "flows_per_pair": 1,
            "mptcp": True,
            "mptcp_subflows": 8,
        },
        "mptcp-8-ecn-only": {
            "name": "mptcp-8-ecn-only",
            "mode": MODE_FLOWCUT,
            "gap_ns": 0,
            "max_bytes": 0,
            "pause_ns": 2_000_000,
            "max_drain_ns": 15_000_000,
            "cooldown_ns": 15_000_000,
            "flags": (
                FC_FLAG_ECN_TRIGGER | FC_FLAG_DUPACK_TRIGGER | FC_FLAG_ADAPTIVE_PAUSE
            ),
            "flows_per_pair": 1,
            "mptcp": True,
            "mptcp_subflows": 8,
        },
        "mptcp-8-ecn-25ms": {
            "name": "mptcp-8-ecn-25ms",
            "mode": MODE_FLOWCUT,
            "gap_ns": 25_000_000,
            "max_bytes": 0,
            "pause_ns": 2_000_000,
            "max_drain_ns": 15_000_000,
            "cooldown_ns": 15_000_000,
            "flags": (
                FC_FLAG_ECN_TRIGGER | FC_FLAG_DUPACK_TRIGGER | FC_FLAG_ADAPTIVE_PAUSE
            ),
            "flows_per_pair": 1,
            "mptcp": True,
            "mptcp_subflows": 8,
        },
        "mptcp-8-ecn-10ms": {
            "name": "mptcp-8-ecn-10ms",
            "mode": MODE_FLOWCUT,
            "gap_ns": 10_000_000,
            "max_bytes": 0,
            "pause_ns": 2_000_000,
            "max_drain_ns": 15_000_000,
            "cooldown_ns": 15_000_000,
            "flags": (
                FC_FLAG_ECN_TRIGGER | FC_FLAG_DUPACK_TRIGGER | FC_FLAG_ADAPTIVE_PAUSE
            ),
            "flows_per_pair": 1,
            "mptcp": True,
            "mptcp_subflows": 8,
        },
        "mptcp-8-ecn-50ms": {
            "name": "mptcp-8-ecn-50ms",
            "mode": MODE_FLOWCUT,
            "gap_ns": 50_000_000,
            "max_bytes": 0,
            "pause_ns": 2_000_000,
            "max_drain_ns": 15_000_000,
            "cooldown_ns": 15_000_000,
            "flags": (
                FC_FLAG_ECN_TRIGGER | FC_FLAG_DUPACK_TRIGGER | FC_FLAG_ADAPTIVE_PAUSE
            ),
            "flows_per_pair": 1,
            "mptcp": True,
            "mptcp_subflows": 8,
        },
        "mptcp-8-ecn-cd5": {
            "name": "mptcp-8-ecn-cd5",
            "mode": MODE_FLOWCUT,
            "gap_ns": 25_000_000,
            "max_bytes": 0,
            "pause_ns": 2_000_000,
            "max_drain_ns": 15_000_000,
            "cooldown_ns": 5_000_000,
            "flags": (
                FC_FLAG_ECN_TRIGGER | FC_FLAG_DUPACK_TRIGGER | FC_FLAG_ADAPTIVE_PAUSE
            ),
            "flows_per_pair": 1,
            "mptcp": True,
            "mptcp_subflows": 8,
        },
        "mptcp-8-ecn-cd50": {
            "name": "mptcp-8-ecn-cd50",
            "mode": MODE_FLOWCUT,
            "gap_ns": 25_000_000,
            "max_bytes": 0,
            "pause_ns": 2_000_000,
            "max_drain_ns": 15_000_000,
            "cooldown_ns": 50_000_000,
            "flags": (
                FC_FLAG_ECN_TRIGGER | FC_FLAG_DUPACK_TRIGGER | FC_FLAG_ADAPTIVE_PAUSE
            ),
            "flows_per_pair": 1,
            "mptcp": True,
            "mptcp_subflows": 8,
        },
        "static-16": {
            "name": "static-16",
            "mode": MODE_STATIC,
            "gap_ns": 0,
            "max_bytes": 0,
            "flows_per_pair": 16,
        },
        "roce-1qp-static": {
            "name": "roce-1qp-static",
            "mode": MODE_STATIC,
            "gap_ns": 0,
            "max_bytes": 0,
            "flows_per_pair": 1,
            "roce": True,
            "qps_per_flow": 1,
        },
        "roce-1qp-per-packet": {
            "name": "roce-1qp-per-packet",
            "mode": MODE_PER_PACKET,
            "gap_ns": 0,
            "max_bytes": 0,
            "flows_per_pair": 1,
            "roce": True,
            "qps_per_flow": 1,
        },
        "roce-1qp-bytes-64k": {
            "name": "roce-1qp-bytes-64k",
            "mode": MODE_FLOWLET,
            "gap_ns": 5_000_000,
            "max_bytes": 65536,
            "flows_per_pair": 1,
            "roce": True,
            "qps_per_flow": 1,
        },
        "roce-1qp-flowcut-64k": {
            "name": "roce-1qp-flowcut-64k",
            "mode": MODE_FLOWCUT,
            "gap_ns": 5_000_000,
            "max_bytes": 65536,
            "pause_ns": 2_000_000,
            "max_drain_ns": 15_000_000,
            "cooldown_ns": 10_000_000,
            "flags": (
                FC_FLAG_ECN_TRIGGER
                | FC_FLAG_DUPACK_TRIGGER
                | FC_FLAG_ADAPTIVE_PAUSE
                | FC_FLAG_ROCE_CNP_PACING
            ),
            "flows_per_pair": 1,
            "roce": True,
            "qps_per_flow": 1,
        },
        "roce-1qp-flowcut-cnp": {
            "name": "roce-1qp-flowcut-cnp",
            "mode": MODE_FLOWCUT,
            "gap_ns": 5_000_000,
            "max_bytes": 0,
            "pause_ns": 2_000_000,
            "max_drain_ns": 15_000_000,
            "cooldown_ns": 10_000_000,
            "flags": (
                FC_FLAG_ECN_TRIGGER
                | FC_FLAG_DUPACK_TRIGGER
                | FC_FLAG_ADAPTIVE_PAUSE
                | FC_FLAG_ROCE_CNP_PACING
            ),
            "flows_per_pair": 1,
            "roce": True,
            "qps_per_flow": 1,
        },
        "roce-1qp-escape": {
            "name": "roce-1qp-escape",
            "mode": MODE_FLOWCUT,
            "gap_ns": 0,
            "max_bytes": 0,
            "pause_ns": 2_000_000,
            "max_drain_ns": 15_000_000,
            "cooldown_ns": 50_000_000,
            "flags": (
                FC_FLAG_ECN_TRIGGER
                | FC_FLAG_DUPACK_TRIGGER
                | FC_FLAG_ADAPTIVE_PAUSE
                | FC_FLAG_ROCE_CNP_PACING
            ),
            "flows_per_pair": 1,
            "roce": True,
            "qps_per_flow": 1,
        },
        "roce-4qp-static": {
            "name": "roce-4qp-static",
            "mode": MODE_STATIC,
            "gap_ns": 0,
            "max_bytes": 0,
            "flows_per_pair": 1,
            "roce": True,
            "qps_per_flow": 4,
        },
        "roce-4qp-flowcut-cnp": {
            "name": "roce-4qp-flowcut-cnp",
            "mode": MODE_FLOWCUT,
            "gap_ns": 10_000_000,
            "max_bytes": 0,
            "pause_ns": 2_000_000,
            "max_drain_ns": 15_000_000,
            "cooldown_ns": 10_000_000,
            "flags": (
                FC_FLAG_ECN_TRIGGER
                | FC_FLAG_DUPACK_TRIGGER
                | FC_FLAG_ADAPTIVE_PAUSE
                | FC_FLAG_ROCE_CNP_PACING
            ),
            "flows_per_pair": 1,
            "roce": True,
            "qps_per_flow": 4,
        },
        "roce-4qp-escape": {
            "name": "roce-4qp-escape",
            "mode": MODE_FLOWCUT,
            "gap_ns": 0,
            "max_bytes": 0,
            "pause_ns": 2_000_000,
            "max_drain_ns": 15_000_000,
            "cooldown_ns": 50_000_000,
            "flags": (
                FC_FLAG_ECN_TRIGGER
                | FC_FLAG_DUPACK_TRIGGER
                | FC_FLAG_ADAPTIVE_PAUSE
                | FC_FLAG_ROCE_CNP_PACING
            ),
            "flows_per_pair": 1,
            "roce": True,
            "qps_per_flow": 4,
        },
        "roce-8qp-static": {
            "name": "roce-8qp-static",
            "mode": MODE_STATIC,
            "gap_ns": 0,
            "max_bytes": 0,
            "flows_per_pair": 1,
            "roce": True,
            "qps_per_flow": 8,
        },
        "roce-8qp-flowcut-cnp": {
            "name": "roce-8qp-flowcut-cnp",
            "mode": MODE_FLOWCUT,
            "gap_ns": 10_000_000,
            "max_bytes": 0,
            "pause_ns": 2_000_000,
            "max_drain_ns": 15_000_000,
            "cooldown_ns": 10_000_000,
            "flags": (
                FC_FLAG_ECN_TRIGGER
                | FC_FLAG_DUPACK_TRIGGER
                | FC_FLAG_ADAPTIVE_PAUSE
                | FC_FLAG_ROCE_CNP_PACING
            ),
            "flows_per_pair": 1,
            "roce": True,
            "qps_per_flow": 8,
        },
        "roce-8qp-escape": {
            "name": "roce-8qp-escape",
            "mode": MODE_FLOWCUT,
            "gap_ns": 0,
            "max_bytes": 0,
            "pause_ns": 2_000_000,
            "max_drain_ns": 15_000_000,
            "cooldown_ns": 50_000_000,
            "flags": (
                FC_FLAG_ECN_TRIGGER
                | FC_FLAG_DUPACK_TRIGGER
                | FC_FLAG_ADAPTIVE_PAUSE
                | FC_FLAG_ROCE_CNP_PACING
            ),
            "flows_per_pair": 1,
            "roce": True,
            "qps_per_flow": 8,
        },
    }


def format_summary(cfg, verification, rows, kernel_version=None):
    profile = cfg.get("profile") or ("smoke" if cfg["smoke"] else "full")
    ce_note = (
        f", `ce_threshold={int(cfg['ecnCeThresholdUs'])}us`"
        if cfg.get("ecnCeThresholdUs") is not None
        else ""
    )
    k_note = f", kernel `{kernel_version}`" if kernel_version else ""
    lines = [
        "# Flowlet VM Experiment Summary",
        "",
        f"Link shaping: **{cfg['linkRateMbps']} Mbit/s**, **{cfg['linkDelayMs']} ms** per-hop delay, "
        f"**{cfg['queueLimitBytes']} B** TBF buffer (`profile={profile}`{ce_note}{k_note}).",
        "",
        "## Single-Tuple Switching Verification",
        "",
        "| Mode | Validated pkts | Outer sports | Distinct first hops | Gap switches | Byte switches | OOO rate |",
        "| --- | ---: | ---: | --- | ---: | ---: | ---: |",
    ]
    for name, v in verification.items():
        if "validated_packets" not in v:
            continue
        lines.append(
            f"| {name} | {v['validated_packets']} | {v['outer_sports_seen']} | "
            f"{v['distinct_first_hops']} | {v['bpf_stats']['gap_switches']} | "
            f"{v['bpf_stats']['byte_switches']} | {v['ooo_rate']:.4f} |"
        )
    if "flowcut_verify" in verification:
        fv = verification["flowcut_verify"]
        lines += [
            "",
            "## FlowCut / ECN / MPTCP Verification",
            "",
            f"- FlowCut cuts armed / ACK-drained / timeout: **{fv['cut_armed']} / {fv['cut_ack_drained']} / {fv['cut_timeout']}**",
            f"- RFC 6040 outer→inner ECN CE marks observed: **{fv['ecn_ce_rx']}**",
            f"- Linux MPTCP subflow joins (`MPJoinAckRx`): **{fv['mptcp_joins']}**",
        ]
    if "roce_verify" in verification:
        rv = verification["roce_verify"]
        lines += [
            "",
            "## RoCEv2 (`rdma_rxe`) BTH FlowCut Verification",
            "",
            f"- BTH PSN FlowCut cuts armed / ACK-drained: **{rv['cut_armed']} / {rv['cut_ack_drained']}**",
            f"- `rdma_rxe` PSN Seq Err NAKs / Out-of-Sequence: **{rv['rcvd_seq_err']} / {rv['out_of_sequence']}**",
        ]
    lines += [
        "",
        "## Measurements",
        "",
        "| Label | Strategy | Pattern | Workload | Treatment | Goodput (Mbps) | Peak Util | Hop Work (MB) | Loss / Retrans | OOO / Reord | Switches / Cuts / ECN |",
        "| --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in rows:
        t = r["transport"]
        rhw = t.get("roce_hw")
        if r["workload"] == "udp-burst":
            loss_col = f"{t['loss_rate'] * 100:.2f}%"
            reord_col = (
                f"{t['out_of_order_rate'] * 100:.2f}% (max {t['max_reorder_extent']})"
            )
        elif r["workload"].startswith("roce-"):
            nak = rhw.get("rcvd_seq_err", 0) if rhw else 0
            dup = rhw.get("duplicate_request", 0) if rhw else 0
            oos = (
                rhw.get("out_of_seq_request", rhw.get("out_of_sequence", 0))
                if rhw
                else 0
            )
            loss_col = f"nak={nak} dup={dup}"
            if r["workload"] == "roce-mixed-fct" and t.get("mice_count"):
                reord_col = (
                    f"mice p50/95/99={t['mice_fct_p50_ms']:.1f}/"
                    f"{t['mice_fct_p95_ms']:.1f}/{t['mice_fct_p99_ms']:.1f}ms "
                    f"(oos={oos})"
                )
            elif r["workload"] == "roce-allreduce-ring" and "ring_barrier_ms" in t:
                reord_col = (
                    f"barrier={t['ring_barrier_ms']}ms "
                    f"(p95={t['ring_step_p95_ms']:.1f}ms, oos={oos})"
                )
            elif r["workload"] == "roce-moe-alltoall" and "moe_barrier_ms" in t:
                reord_col = (
                    f"moe={t['moe_barrier_ms']}ms "
                    f"(p95={t['moe_step_p95_ms']:.1f}ms, oos={oos})"
                )
            else:
                reord_col = f"oos={oos}"
        elif r["workload"] == "tcp-mixed-fct" and t.get("mice_count"):
            loss_col = f"{t['tcp_total_retrans']} retx"
            reord_col = (
                f"mice p50/95/99={t['mice_fct_p50_ms']:.1f}/"
                f"{t['mice_fct_p95_ms']:.1f}/{t['mice_fct_p99_ms']:.1f}ms "
                f"(n={t['mice_count']})"
            )
        elif r["workload"] == "tcp-allreduce-ring" and "ring_barrier_ms" in t:
            loss_col = f"{t['tcp_total_retrans']} retx"
            reord_col = (
                f"barrier={t['ring_barrier_ms']}ms (p95={t['ring_step_p95_ms']:.1f}ms)"
            )
        else:
            loss_col = f"{t['tcp_total_retrans']} retx"
            reord_col = (
                f"reord={t['tcp_max_reordering']} ({t['tcp_mean_rtt_us'] / 1000:.1f}ms)"
            )
        b = r["bpf"]
        sw_parts = [f"g={b['gap_switches']}", f"b={b['byte_switches']}"]
        if b["cut_armed"] or b["cut_ack_drained"]:
            sw_parts.append(f"cut={b['cut_armed']}/{b['cut_ack_drained']}")
        if b["ecn_ce_rx"]:
            sw_parts.append(f"ce={b['ecn_ce_rx']}")
        if b["cong_triggers"]:
            sw_parts.append(f"cg={b['cong_triggers']}")
        if t.get("mptcp_joins"):
            sw_parts.append(f"mpj={t['mptcp_joins']}")
        if "failed_link" in t:
            mode_tag = "reconv" if t.get("failure_reconverge") else "blackhole"
            sw_parts.append(f"fail=L{t['failed_link']}({mode_tag})")
        sw_col = " ".join(sw_parts)
        lines.append(
            f"| {r['label']} | {r['strategy']} | {r['pattern']} | {r['workload']} | {r['treatment']} | "
            f"{t['received_bps'] / 1e6:.2f} | {r['links']['peak_utilization']:.3f} | "
            f"{r['links']['total_fabric_tx_bytes'] / 1e6:.2f} | {loss_col} | {reord_col} | {sw_col} |"
        )
    return "\n".join(lines) + "\n"


def main():
    fixture = Path(sys.argv[1])
    cfg = load(sys.argv[2])
    ROOT.mkdir(exist_ok=True)
    initial, manifest = load(fixture / "input.json"), load(fixture / "manifest.json")
    kernel_version = platform.release()
    save(ROOT / "manifest.json", manifest)
    save(ROOT / "config.json", cfg)

    soft_nofile, hard_nofile = resource.getrlimit(resource.RLIMIT_NOFILE)
    if soft_nofile < min(hard_nofile, 524288):
        resource.setrlimit(
            resource.RLIMIT_NOFILE, (min(hard_nofile, 524288), hard_nofile)
        )

    if cfg.get("roce"):
        resource.setrlimit(
            resource.RLIMIT_MEMLOCK,
            (resource.RLIM_INFINITY, resource.RLIM_INFINITY),
        )
        command("rdma", "system", "set", "netns", "exclusive")

    setup(
        manifest,
        initial,
        adaptive={
            "link_rate_mbps": int(cfg["linkRateMbps"]),
            "poll_ms": int(cfg.get("adaptivePollMs", 100)),
        },
    )
    host_maps = configure_fabric_shaping_and_bpf(manifest, initial, cfg)
    warm_arp(manifest)
    if cfg.get("downLinks"):
        down_ids = apply_static_link_failures(manifest, initial, cfg["downLinks"])
        print(
            f"stage: static downLinks applied: {cfg['downLinks']} (link ids {down_ids})",
            file=sys.stderr,
            flush=True,
        )
    if cfg.get("roce"):
        configure_host_roce(manifest)

    profile = cfg.get("profile") or ("smoke" if cfg["smoke"] else "full")
    mptcp8_profiles = (
        "ordered-chaos",
        "dctcp-mptcp",
        "scale",
        "campaign-multiseed",
        "campaign-topology",
        "campaign-scale",
        "campaign-fct",
        "campaign-failure",
        "campaign-aqm-sweep",
        "campaign-high-bdp",
        "campaign-smoke-features",
        "campaign-wcmp",
        "campaign-decay-sweep",
        "campaign-phase-shift",
    )
    flowcut_profiles = ("flowcut",) + mptcp8_profiles
    if profile in flowcut_profiles:
        configure_host_mptcp(
            manifest,
            max_subflows=8 if profile in mptcp8_profiles else 4,
        )

    all_treatments = treatments()
    strategy_map = build_strategy_map(initial)
    requested_strats = cfg.get("strategies")
    if requested_strats:
        strategies = [
            (s, strategy_map[s]) for s in requested_strats if s in strategy_map
        ]
    elif "spraypoint" in strategy_map:
        strategies = [
            ("spraypoint", strategy_map["spraypoint"]),
            ("spf_ecmp", strategy_map["spf_ecmp"]),
        ]
    else:
        strategies = [("spf_ecmp", strategy_map["spf_ecmp"])]
    assert strategies, f"no valid strategies selected from {requested_strats}"
    verify_strat_name, verify_strat_obj = strategies[0]

    print("stage: verify_flowlet_switching", file=sys.stderr, flush=True)
    verify_stage = ROOT / "00-verify"
    verify_stage.mkdir()
    inp_sp, fib_sp = apply_strategy(manifest, initial, verify_strat_obj, verify_stage)
    verification, generation = verify_flowlet_switching(
        manifest,
        inp_sp,
        fib_sp,
        host_maps,
        verify_stage,
        generation=1,
        link_rate_mbps=cfg["linkRateMbps"],
    )
    if profile in flowcut_profiles:
        print("stage: verify_flowcut_ecn_mptcp", file=sys.stderr, flush=True)
        generation += 1
        fc_row = run_cell(
            manifest,
            cfg,
            host_maps,
            verify_stage,
            "verify-flowcut-64k",
            verify_strat_name,
            "elephant-pairs",
            "tcp-bulk",
            all_treatments["flowcut-64k"],
            generation,
            duration_ms=2000,
            strategy_obj=verify_strat_obj,
        )
        assert (
            fc_row["bpf"]["cut_armed"] > 0 and fc_row["bpf"]["cut_ack_drained"] > 0
        ), f"FlowCut failed to arm/drain via ACK: {fc_row['bpf']}"
        if cfg.get("ecn"):
            assert fc_row["bpf"]["ecn_ce_rx"] > 0, (
                f"RFC 6040 ECN CE marks did not propagate across tunnel: {fc_row['bpf']}"
            )
        generation += 1
        mp_tname = "mptcp-8-static" if profile in mptcp8_profiles else "mptcp-4-static"
        mp_row = run_cell(
            manifest,
            cfg,
            host_maps,
            verify_stage,
            f"verify-{mp_tname}",
            verify_strat_name,
            "elephant-pairs",
            "tcp-bulk",
            all_treatments[mp_tname],
            generation,
            duration_ms=2000,
            strategy_obj=verify_strat_obj,
        )
        h_count = len(host_routers(manifest))
        min_joins = (
            min(16, max(1, (h_count // 2) * 3)) if profile in mptcp8_profiles else 1
        )
        assert mp_row["transport"].get("mptcp_joins", 0) >= min_joins, (
            f"MPTCP did not establish expected subflows ({min_joins}): {mp_row['transport']}"
        )
        verification["flowcut_verify"] = {
            "cut_armed": fc_row["bpf"]["cut_armed"],
            "cut_ack_drained": fc_row["bpf"]["cut_ack_drained"],
            "cut_timeout": fc_row["bpf"]["cut_timeout"],
            "ecn_ce_rx": fc_row["bpf"]["ecn_ce_rx"],
            "mptcp_joins": mp_row["transport"].get("mptcp_joins", 0),
        }
    if cfg.get("roce"):
        print("stage: verify_roce_flowcut", file=sys.stderr, flush=True)
        generation += 1
        rc_row = run_cell(
            manifest,
            cfg,
            host_maps,
            verify_stage,
            "verify-roce-flowcut-64k",
            verify_strat_name,
            "elephant-pairs",
            "roce-write",
            all_treatments["roce-1qp-flowcut-64k"],
            generation,
            duration_ms=2000,
            tcp_cc="roce",
            strategy_obj=verify_strat_obj,
        )
        assert rc_row["transport"]["received_bytes"] > 0, (
            f"RoCEv2 verification received 0 bytes: {rc_row}"
        )
        assert rc_row["transport"].get("roce_qp_errors", 0) == 0, (
            f"RoCEv2 QP errors in verification: {rc_row['transport']}"
        )
        assert (
            rc_row["bpf"]["cut_armed"] > 0 and rc_row["bpf"]["cut_ack_drained"] > 0
        ), f"RoCEv2 BTH FlowCut did not arm/drain via PSN ACK: {rc_row['bpf']}"
        rhw = rc_row["transport"].get("roce_hw", {})
        verification["roce_verify"] = {
            "received_bytes": rc_row["transport"]["received_bytes"],
            "cut_armed": rc_row["bpf"]["cut_armed"],
            "cut_ack_drained": rc_row["bpf"]["cut_ack_drained"],
            "ecn_ce_rx": rc_row["bpf"]["ecn_ce_rx"],
            "cong_triggers": rc_row["bpf"]["cong_triggers"],
            "out_of_sequence": rhw.get(
                "out_of_seq_request", rhw.get("out_of_sequence", 0)
            ),
            "rcvd_seq_err": rhw.get("rcvd_seq_err", 0),
        }
    save(ROOT / "verification.json", verification)
    print("stage: overhead check", file=sys.stderr, flush=True)

    # One-shot encap overhead sanity check on primary strategy uniform-permutation.
    overhead_stage = ROOT / "01-overhead"
    overhead_stage.mkdir()
    overhead_rows = []
    for tname in ["passthrough-1", "static-1"]:
        generation += 1
        row = run_cell(
            manifest,
            cfg,
            host_maps,
            overhead_stage,
            f"overhead-{tname}",
            verify_strat_name,
            "uniform-permutation",
            "tcp-bulk",
            all_treatments[tname],
            generation,
            duration_ms=1500 if cfg["smoke"] else 2500,
            strategy_obj=verify_strat_obj,
        )
        overhead_rows.append(row)
    passthrough_bps = overhead_rows[0]["transport"]["received_bps"]
    static_bps = overhead_rows[1]["transport"]["received_bps"]
    assert passthrough_bps > 0 and static_bps >= 0.5 * passthrough_bps, (
        f"encapsulated TCP degraded unexpectedly: passthrough={passthrough_bps / 1e6:.2f} Mbps "
        f"static={static_bps / 1e6:.2f} Mbps ({overhead_rows[1]})"
    )

    profile = cfg.get("profile") or ("smoke" if cfg["smoke"] else "full")
    if profile == "smoke":
        reps = 1
        duration_ms = 1500
        tcp_ccs = ["cubic"]
        schedule = [
            ("skewed-permutation", "udp-burst", ["static-1", "gap-2ms", "per-packet"]),
            ("skewed-permutation", "tcp-bulk", ["static-1", "bytes-64k", "static-16"]),
            ("all-pairs", "udp-burst", ["static-1", "gap-2ms"]),
        ]
    elif profile == "tcp-saturation":
        reps = 1
        duration_ms = 4000
        tcp_ccs = ["cubic", "bbr"]
        sat_treatments = [
            "static-1",
            "gap-5ms",
            "bytes-only-64k",
            "bytes-only-256k",
            "per-packet",
            "static-16",
        ]
        schedule = [
            ("elephant-pairs", "tcp-bulk", sat_treatments),
            ("skewed-permutation", "tcp-bulk", sat_treatments),
        ]
    elif profile == "flowcut":
        reps = 1
        duration_ms = 4000
        tcp_ccs = ["cubic", "bbr"]
        fc_treatments = [
            "static-1",
            "gap-5ms",
            "bytes-only-64k",
            "per-packet",
            "flowcut-64k",
            "flowcut-256k",
            "flowcut-ecn",
            "mptcp-4-static",
            "mptcp-4-flowcut-ecn",
            "static-16",
        ]
        schedule = [
            ("elephant-pairs", "tcp-bulk", fc_treatments),
            ("skewed-permutation", "tcp-bulk", fc_treatments),
        ]
    elif profile == "ordered-chaos":
        reps = 1
        duration_ms = 4000
        tcp_ccs = ["cubic", "dctcp", "bbr"]
        oc_treatments = [
            "static-1",
            "flowcut-ecn-only",
            "flowcut-ecn",
            "mptcp-4-ecn-only",
            "mptcp-8-static",
            "mptcp-8-ecn-only",
            "static-16",
        ]
        schedule = [
            ("elephant-pairs", "tcp-bulk", oc_treatments),
            ("skewed-permutation", "tcp-bulk", oc_treatments),
        ]
    elif profile == "dctcp-mptcp":
        reps = 1
        duration_ms = 4000
        tcp_ccs = ["dctcp", "cubic", "bbr"]
        dm_treatments = [
            "static-1",
            "flowcut-ecn-only",
            "flowcut-ecn-25ms",
            "mptcp-4-ecn-25ms",
            "mptcp-8-static",
            "mptcp-8-ecn-only",
            "mptcp-8-ecn-25ms",
            "static-16",
        ]
        schedule = [
            ("elephant-pairs", "tcp-bulk", dm_treatments),
            ("skewed-permutation", "tcp-bulk", dm_treatments),
        ]
    elif profile == "scale":
        reps = 1
        duration_ms = 4000
        tcp_ccs = ["cubic", "dctcp", "bbr"]
        scale_treatments = [
            "static-1",
            "flowcut-ecn-only",
            "mptcp-4-ecn-25ms",
            "mptcp-8-static",
            "mptcp-8-ecn-25ms",
            "static-16",
        ]
        schedule = [
            ("elephant-pairs", "tcp-bulk", scale_treatments),
            ("skewed-permutation", "tcp-bulk", scale_treatments),
        ]
    elif profile == "campaign-multiseed":
        reps = 3
        duration_ms = 4000
        tcp_ccs = ["cubic", "dctcp", "bbr"]
        core_treatments = [
            "static-1",
            "flowcut-ecn-only",
            "flowcut-ecn-25ms",
            "mptcp-4-ecn-25ms",
            "mptcp-8-static",
            "mptcp-8-ecn-25ms",
            "static-16",
        ]
        schedule = [
            ("elephant-pairs", "tcp-bulk", core_treatments),
            ("skewed-permutation", "tcp-bulk", core_treatments),
            (
                "all-pairs",
                "tcp-bulk",
                ["static-1", "flowcut-ecn-only", "mptcp-4-ecn-25ms"],
            ),
        ]
    elif profile == "campaign-topology":
        reps = 2
        duration_ms = 4000
        tcp_ccs = ["cubic", "dctcp", "bbr"]
        topo_treatments = [
            "static-1",
            "flowcut-ecn-only",
            "mptcp-4-ecn-25ms",
            "mptcp-8-static",
            "mptcp-8-ecn-25ms",
            "static-16",
        ]
        schedule = [
            ("elephant-4", "tcp-bulk", topo_treatments),
            ("skewed-permutation", "tcp-bulk", topo_treatments),
            (
                "all-pairs",
                "tcp-bulk",
                ["static-1", "flowcut-ecn-only", "mptcp-4-ecn-25ms"],
            ),
        ]
    elif profile == "campaign-scale":
        reps = 1
        duration_ms = 4000
        tcp_ccs = ["cubic", "dctcp", "bbr"]
        scale_treatments = [
            "static-1",
            "flowcut-ecn-only",
            "mptcp-4-ecn-25ms",
            "mptcp-8-static",
            "mptcp-8-ecn-25ms",
            "static-16",
        ]
        schedule = [
            ("elephant-pairs", "tcp-bulk", scale_treatments),
            ("skewed-permutation", "tcp-bulk", scale_treatments),
        ]
    elif profile == "campaign-fct":
        reps = 3
        duration_ms = 5000
        tcp_ccs = ["cubic", "dctcp", "bbr"]
        fct_treatments = [
            "static-1",
            "flowcut-ecn-only",
            "flowcut-ecn-25ms",
            "mptcp-4-ecn-25ms",
            "mptcp-8-static",
            "mptcp-8-ecn-25ms",
        ]
        schedule = [
            ("skewed-permutation", "tcp-mixed-fct", fct_treatments),
            ("ring", "tcp-allreduce-ring", fct_treatments),
        ]
    elif profile == "campaign-failure":
        reps = 1
        duration_ms = 9000
        tcp_ccs = ["cubic", "dctcp", "bbr"]
        fail_treatments = [
            "static-1",
            "flowcut-ecn-only",
            "flowcut-ecn-25ms",
            "mptcp-4-ecn-25ms",
            "mptcp-8-ecn-25ms",
        ]
        schedule = [
            ("elephant-pairs", "tcp-bulk", fail_treatments),
            ("skewed-permutation", "tcp-bulk", fail_treatments),
        ]
    elif profile == "campaign-aqm-sweep":
        reps = 1
        duration_ms = 4000
        tcp_ccs = ["cubic", "dctcp", "bbr"]
        sweep_treatments = [
            "static-1",
            "flowcut-ecn-only",
            "flowcut-ecn-10ms",
            "flowcut-ecn-25ms",
            "flowcut-ecn-50ms",
            "flowcut-ecn-cd5",
            "flowcut-ecn-cd50",
            "mptcp-8-static",
            "mptcp-8-ecn-only",
            "mptcp-8-ecn-10ms",
            "mptcp-8-ecn-25ms",
            "mptcp-8-ecn-50ms",
            "mptcp-8-ecn-cd5",
            "mptcp-8-ecn-cd50",
        ]
        schedule = [
            ("elephant-pairs", "tcp-bulk", sweep_treatments),
            ("skewed-permutation", "tcp-bulk", sweep_treatments),
        ]
    elif profile == "campaign-high-bdp":
        reps = 2
        duration_ms = 4000
        tcp_ccs = ["cubic", "dctcp", "bbr"]
        bdp_treatments = [
            "static-1",
            "flowcut-ecn-only",
            "flowcut-ecn-25ms",
            "mptcp-4-ecn-25ms",
            "mptcp-8-static",
            "mptcp-8-ecn-25ms",
            "static-16",
        ]
        schedule = [
            ("elephant-pairs", "tcp-bulk", bdp_treatments),
            ("skewed-permutation", "tcp-bulk", bdp_treatments),
        ]
    elif profile == "campaign-smoke-features":
        reps = 1
        duration_ms = 2500
        tcp_ccs = ["cubic"]
        schedule = [
            ("elephant-4", "tcp-bulk", ["static-1", "mptcp-4-ecn-25ms"]),
            ("skewed-permutation", "tcp-mixed-fct", ["static-1", "flowcut-ecn-25ms"]),
            ("ring", "tcp-allreduce-ring", ["static-1", "flowcut-ecn-25ms"]),
        ]
    elif profile == "campaign-wcmp":
        reps = 2
        duration_ms = 4000
        tcp_ccs = ["cubic", "dctcp", "bbr"]
        wcmp_treatments = [
            "static-1",
            "flowcut-ecn-only",
            "flowcut-ecn-25ms",
            "mptcp-4-ecn-25ms",
            "mptcp-8-static",
            "mptcp-8-ecn-25ms",
            "static-16",
        ]
        schedule = [
            ("elephant-pairs", "tcp-bulk", wcmp_treatments),
            ("skewed-permutation", "tcp-bulk", wcmp_treatments),
            (
                "all-pairs",
                "tcp-bulk",
                [
                    "static-1",
                    "flowcut-ecn-only",
                    "mptcp-4-ecn-25ms",
                    "mptcp-8-ecn-25ms",
                ],
            ),
        ]
    elif profile == "campaign-decay-sweep":
        reps = 2
        duration_ms = 4000
        tcp_ccs = ["cubic", "dctcp", "bbr"]
        schedule = [
            (
                "elephant-pairs",
                "tcp-bulk",
                ["static-1", "mptcp-8-static", "mptcp-8-ecn-25ms", "static-16"],
            ),
            (
                "skewed-permutation",
                "tcp-bulk",
                ["static-1", "flowcut-ecn-only", "mptcp-4-ecn-25ms"],
            ),
        ]
        if len(host_routers(manifest)) <= 16:
            schedule.append(("all-pairs", "tcp-bulk", ["static-1", "flowcut-ecn-only"]))
    elif profile == "campaign-phase-shift":
        reps = 3
        duration_ms = 12000
        tcp_ccs = ["cubic", "dctcp", "bbr"]
        schedule = [
            (
                "skewed-permutation",
                "tcp-phase-shift",
                [
                    "flowcut-ecn-25ms",
                    "mptcp-4-ecn-25ms",
                    "mptcp-8-ecn-25ms",
                    "static-16",
                ],
            ),
        ]
    elif profile == "roce-smoke":
        reps = 1
        duration_ms = 3000
        tcp_ccs = ["roce"]
        schedule = [
            (
                "elephant-pairs",
                "roce-write",
                [
                    "roce-1qp-static",
                    "roce-1qp-per-packet",
                    "roce-1qp-flowcut-64k",
                    "roce-1qp-escape",
                    "roce-4qp-static",
                    "roce-4qp-flowcut-cnp",
                    "roce-4qp-escape",
                    "roce-8qp-flowcut-cnp",
                ],
            ),
            (
                "skewed-permutation",
                "roce-write",
                [
                    "roce-1qp-static",
                    "roce-1qp-flowcut-cnp",
                    "roce-1qp-escape",
                    "roce-4qp-flowcut-cnp",
                    "roce-4qp-escape",
                ],
            ),
            (
                "ring",
                "roce-allreduce-ring",
                ["roce-1qp-static", "roce-4qp-flowcut-cnp", "roce-4qp-escape"],
            ),
            (
                "skewed-permutation",
                "roce-mixed-fct",
                ["roce-1qp-static", "roce-4qp-flowcut-cnp", "roce-4qp-escape"],
            ),
        ]
    elif profile == "campaign-roce":
        reps = 3
        duration_ms = 4000
        tcp_ccs = ["roce"]
        roce_core = [
            "roce-1qp-static",
            "roce-1qp-per-packet",
            "roce-1qp-bytes-64k",
            "roce-1qp-flowcut-64k",
            "roce-1qp-flowcut-cnp",
            "roce-1qp-escape",
            "roce-4qp-static",
            "roce-4qp-flowcut-cnp",
            "roce-4qp-escape",
            "roce-8qp-static",
            "roce-8qp-flowcut-cnp",
            "roce-8qp-escape",
        ]
        schedule = [
            ("elephant-pairs", "roce-write", roce_core),
            ("skewed-permutation", "roce-write", roce_core),
        ]
        if len(host_routers(manifest)) <= 16:
            schedule.append(
                (
                    "all-pairs",
                    "roce-write",
                    [
                        "roce-1qp-static",
                        "roce-1qp-flowcut-cnp",
                        "roce-1qp-escape",
                        "roce-4qp-flowcut-cnp",
                        "roce-4qp-escape",
                    ],
                )
            )
    elif profile == "campaign-roce-fct":
        reps = 3
        duration_ms = 5000
        tcp_ccs = ["roce"]
        roce_fct_t = [
            "roce-1qp-static",
            "roce-1qp-per-packet",
            "roce-1qp-flowcut-cnp",
            "roce-1qp-escape",
            "roce-4qp-static",
            "roce-4qp-flowcut-cnp",
            "roce-4qp-escape",
            "roce-8qp-flowcut-cnp",
            "roce-8qp-escape",
        ]
        schedule = [
            ("skewed-permutation", "roce-mixed-fct", roce_fct_t),
            ("ring", "roce-allreduce-ring", roce_fct_t),
            (
                "skewed-permutation",
                "roce-phase-shift",
                [
                    "roce-4qp-flowcut-cnp",
                    "roce-4qp-escape",
                    "roce-8qp-flowcut-cnp",
                    "roce-8qp-escape",
                ],
            ),
        ]
    elif profile == "roce-c12-smoke":
        reps = 1
        duration_ms = 2500
        tcp_ccs = ["roce"]
        schedule = [
            (
                "elephant-pairs",
                "roce-write",
                ["roce-1qp-static", "roce-4qp-static", "roce-4qp-escape"],
            ),
            (
                "skewed-permutation",
                "roce-write",
                ["roce-4qp-static", "roce-4qp-escape"],
            ),
            (
                "ring",
                "roce-allreduce-ring",
                ["roce-1qp-static", "roce-4qp-escape"],
            ),
            (
                "moe-8",
                "roce-moe-alltoall",
                ["roce-1qp-static", "roce-4qp-static", "roce-4qp-escape"],
            ),
        ]
    elif profile == "campaign-roce-radix":
        reps = 2
        duration_ms = 4000
        tcp_ccs = ["roce"]
        roce_c12_core = [
            "roce-1qp-static",
            "roce-1qp-escape",
            "roce-4qp-static",
            "roce-4qp-escape",
            "roce-8qp-static",
            "roce-8qp-escape",
        ]
        schedule = [
            ("elephant-pairs", "roce-write", roce_c12_core),
            ("skewed-permutation", "roce-write", roce_c12_core),
            (
                "moe-8",
                "roce-moe-alltoall",
                [
                    "roce-1qp-static",
                    "roce-4qp-static",
                    "roce-4qp-escape",
                    "roce-8qp-escape",
                ],
            ),
        ]
    elif profile == "campaign-roce-scale":
        reps = 2
        duration_ms = 4000
        tcp_ccs = ["roce"]
        roce_c12_core = [
            "roce-1qp-static",
            "roce-1qp-escape",
            "roce-4qp-static",
            "roce-4qp-escape",
            "roce-8qp-static",
            "roce-8qp-escape",
        ]
        schedule = [
            ("elephant-pairs", "roce-write", roce_c12_core),
            ("skewed-permutation", "roce-write", roce_c12_core),
        ]
    elif profile == "campaign-roce-collectives":
        reps = 2
        duration_ms = 8000
        tcp_ccs = ["roce"]
        roce_c12_core = [
            "roce-1qp-static",
            "roce-1qp-escape",
            "roce-4qp-static",
            "roce-4qp-escape",
            "roce-8qp-static",
            "roce-8qp-escape",
        ]
        schedule = [
            ("ring", "roce-allreduce-ring", roce_c12_core),
            ("moe-8", "roce-moe-alltoall", roce_c12_core),
            (
                "moe-16",
                "roce-moe-alltoall",
                [
                    "roce-1qp-static",
                    "roce-4qp-static",
                    "roce-4qp-escape",
                    "roce-8qp-static",
                    "roce-8qp-escape",
                ],
            ),
            (
                "skewed-permutation",
                "roce-mixed-fct",
                [
                    "roce-1qp-static",
                    "roce-4qp-static",
                    "roce-4qp-escape",
                    "roce-8qp-escape",
                ],
            ),
        ]
    elif profile == "campaign-roce-isocost":
        reps = 2
        duration_ms = 3000
        tcp_ccs = ["roce"]
        isocost_t = [
            "roce-1qp-static",
            "roce-1qp-escape",
            "roce-4qp-static",
            "roce-4qp-escape",
            "roce-8qp-escape",
        ]
        isocost_coll_t = [
            "roce-1qp-static",
            "roce-4qp-static",
            "roce-4qp-escape",
            "roce-8qp-escape",
        ]
        phys_ring = find_physical_ring(host_routers(manifest), manifest["links"])
        if phys_ring is not None:
            verification["physical_ring"] = [s["router"] for s, _, _ in phys_ring]
        schedule = [
            ("elephant-4", "roce-write", isocost_t),
            ("skewed-permutation", "roce-write", isocost_t),
            ("ring", "roce-allreduce-ring", isocost_coll_t),
        ]
        if phys_ring is not None:
            schedule.append(("physical-ring", "roce-allreduce-ring", isocost_coll_t))
        schedule.extend(
            [
                ("moe-8", "roce-moe-alltoall", isocost_coll_t),
                (
                    "skewed-permutation",
                    "roce-mixed-fct",
                    ["roce-1qp-static", "roce-4qp-static", "roce-4qp-escape"],
                ),
            ]
        )
    elif profile == "campaign-roce-c17-elastic":
        reps = 2
        duration_ms = 3000
        tcp_ccs = ["roce"]
        schedule = [
            (
                "skewed-permutation",
                "roce-write",
                ["roce-1qp-static", "roce-4qp-static", "roce-4qp-escape"],
            ),
        ]
    elif profile == "campaign-roce-physring":
        reps = 2
        duration_ms = 4500
        tcp_ccs = ["roce"]
        phys_ring = find_physical_ring(host_routers(manifest), manifest["links"])
        assert phys_ring is not None, (
            "campaign-roce-physring requires a 1-hop Hamiltonian cycle"
        )
        verification["physical_ring"] = [s["router"] for s, _, _ in phys_ring]
        print(
            f"selected 1-hop physical ring: {verification['physical_ring']}",
            file=sys.stderr,
            flush=True,
        )
        phys_coll_t = [
            "roce-1qp-static",
            "roce-4qp-static",
            "roce-4qp-escape",
            "roce-8qp-escape",
        ]
        schedule = [
            ("ring", "roce-allreduce-ring", phys_coll_t),
            ("physical-ring", "roce-allreduce-ring", phys_coll_t),
        ]
    elif profile == "full":
        reps = 2
        duration_ms = 3000
        tcp_ccs = ["cubic"]
        schedule = [
            (
                "skewed-permutation",
                "udp-burst",
                [
                    "static-1",
                    "gap-0.5ms",
                    "gap-2ms",
                    "gap-5ms",
                    "gap-15ms",
                    "per-packet",
                    "static-16",
                ],
            ),
            (
                "skewed-permutation",
                "tcp-chunked",
                [
                    "static-1",
                    "gap-2ms",
                    "gap-5ms",
                    "bytes-256k",
                    "per-packet",
                    "static-16",
                ],
            ),
            (
                "skewed-permutation",
                "tcp-bulk",
                [
                    "static-1",
                    "gap-2ms",
                    "gap-5ms",
                    "bytes-64k",
                    "bytes-256k",
                    "bytes-1m",
                    "per-packet",
                    "static-16",
                ],
            ),
            (
                "uniform-permutation",
                "udp-burst",
                ["static-1", "gap-2ms", "gap-5ms", "per-packet", "static-16"],
            ),
            (
                "uniform-permutation",
                "tcp-bulk",
                ["static-1", "gap-5ms", "bytes-256k", "per-packet", "static-16"],
            ),
            (
                "all-pairs",
                "udp-burst",
                ["static-1", "gap-2ms", "gap-5ms", "per-packet", "static-16"],
            ),
            (
                "all-pairs",
                "tcp-bulk",
                ["static-1", "gap-5ms", "bytes-256k", "per-packet", "static-16"],
            ),
        ]
    else:
        raise ValueError(f"unknown profile: {profile}")

    if cfg.get("reps") is not None:
        reps = int(cfg["reps"])
    if cfg.get("durationMs") is not None:
        duration_ms = int(cfg["durationMs"])
    if cfg.get("tcpCcs") is not None:
        tcp_ccs = list(cfg["tcpCcs"])
    failure_at_ms = cfg.get("failureAtMs")
    failure_reconverge = cfg.get("failureReconverge")

    rows = list(overhead_rows)
    for cc in tcp_ccs:
        if cc != "roce" and (len(tcp_ccs) > 1 or cc != "cubic"):
            set_host_tcp_cc(manifest, cc)
        for rep in range(reps):
            order = strategies if rep % 2 == 0 else list(reversed(strategies))
            for strat_name, strat_obj in order:
                strat_dir = ROOT / (
                    f"{cc}-rep{rep}-{strat_name}"
                    if len(tcp_ccs) > 1
                    else f"rep{rep}-{strat_name}"
                )
                strat_dir.mkdir()
                apply_strategy(manifest, initial, strat_obj, strat_dir)
                # Campaign 5 runs both reconvergence and dataplane-only blackhole unless pinned in cfg.
                failure_modes = (
                    [(failure_at_ms, True), (failure_at_ms, False)]
                    if (profile == "campaign-failure" and failure_reconverge is None)
                    else [
                        (
                            failure_at_ms,
                            True
                            if failure_reconverge is None
                            else bool(failure_reconverge),
                        )
                    ]
                )
                for pattern, workload, tnames in schedule:
                    for tname in tnames:
                        for f_at, f_reconv in failure_modes:
                            generation += 1
                            prefix = f"{cc}-r{rep}" if len(tcp_ccs) > 1 else f"r{rep}"
                            ftag = ""
                            if f_at is not None:
                                ftag = "-reconv" if f_reconv else "-blackhole"
                            label = f"{prefix}-{strat_name}-{pattern}-{workload}-{tname}{ftag}"
                            cell_duration_ms = (
                                max(duration_ms, 12000)
                                if (
                                    workload == "roce-phase-shift"
                                    and cfg.get("durationMs") is None
                                )
                                else (
                                    max(duration_ms, 4500)
                                    if (
                                        profile == "campaign-roce-isocost"
                                        and workload
                                        in (
                                            "roce-allreduce-ring",
                                            "roce-moe-alltoall",
                                            "roce-mixed-fct",
                                        )
                                        and cfg.get("durationMs") is None
                                    )
                                    else duration_ms
                                )
                            )
                            rows.append(
                                run_cell(
                                    manifest,
                                    cfg,
                                    host_maps,
                                    strat_dir,
                                    label,
                                    strat_name,
                                    pattern,
                                    workload,
                                    all_treatments[tname],
                                    generation,
                                    duration_ms=cell_duration_ms,
                                    tcp_cc=cc,
                                    initial_inp=initial,
                                    strategy_obj=strat_obj,
                                    failure_at_ms=f_at,
                                    failure_reconverge=f_reconv,
                                )
                            )

    save(
        ROOT / "results.json",
        {
            "kernel_version": kernel_version,
            "config": cfg,
            "verification": verification,
            "measurements": rows,
        },
    )
    (ROOT / "summary.md").write_text(
        format_summary(cfg, verification, rows, kernel_version=kernel_version)
    )
    print(f"PASS: {len(rows)} flowlet measurement cells completed", flush=True)


if __name__ == "__main__":
    main()
