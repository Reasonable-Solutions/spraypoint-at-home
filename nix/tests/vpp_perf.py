"""Opt-in, sequential Linux/VPP x SprayPoint/SPF virtual-fabric benchmark."""

import copy
from datetime import timedelta
from pathlib import Path
import shutil

from vpp_fabric import Fabric, save


def pairs(routers, pattern):
    if pattern == "pair":
        return [(routers[0], routers[1])]
    if pattern == "permutation":
        return list(zip(routers, routers[1:] + routers[:1]))
    return [(a, b) for a in routers for b in routers if a != b]


def cpu_load(before, after):
    def counters(text):
        return {
            line.split()[0]: list(map(int, line.split()[1:9]))
            for line in text.splitlines()
            if line.startswith("cpu")
        }

    old, new = counters(before), counters(after)
    result = {}
    for cpu, values in new.items():
        delta = [b - a for a, b in zip(old[cpu], values)]
        assert len(delta) == 8 and min(delta) >= 0
        total = sum(delta)
        result[cpu] = {
            "busy_percent": 100 * (total - delta[3] - delta[4]) / total if total else 0,
            "softirq_percent": 100 * delta[6] / total if total else 0,
        }
    return result


def traffic_metrics(raw, protocol):
    """Never report a partially established matrix as a throughput result."""
    rates, sent_rates, setup_errors = [], [], []
    lost = packets = received_bytes = sent_bytes = retransmits = 0
    for node in raw:
        allowed_errors = []
        for flow in node["flows"]:
            result = flow["iperf"]
            if "error" in result:
                assert (
                    protocol == "udp"
                    and result["error"]
                    == "unable to read from stream socket: Resource temporarily unavailable"
                    and not result.get("intervals")
                ), result
                setup_errors.append(
                    {
                        "router": node["router"],
                        "dst": flow["dst"],
                        "error": result["error"],
                    }
                )
                allowed_errors.append({"dst": flow["dst"], "code": 1})
                continue
            end = result["end"]
            received = end.get("sum_received", end.get("sum"))
            assert received is not None
            rates.append(received["bits_per_second"])
            sent = end["sum_sent"]
            sent_rates.append(sent["bits_per_second"])
            sent_bytes += sent["bytes"]
            if protocol == "tcp":
                retransmits += sent["retransmits"]
            lost += received.get("lost_packets", 0)
            packets += received.get("packets", 0)
            received_bytes += received["bytes"]
        assert node["errors"] == allowed_errors, node
        assert node["exit_code"] == (1 if allowed_errors else 0), node
    complete = not setup_errors
    return {
        "status": "complete" if complete else "setup_failed",
        "setup_errors": setup_errors,
        "received_bps": sum(rates) if complete else None,
        "received_bytes": received_bytes if complete else None,
        "sent_bps": sum(sent_rates) if complete else None,
        "sent_bytes": sent_bytes if complete else None,
        "lost_packets": lost if complete and protocol == "udp" else None,
        "packets": packets if complete and protocol == "udp" else None,
        "tcp_retransmits": retransmits if complete and protocol == "tcp" else None,
        "jain_fairness": (
            sum(rates) ** 2 / (len(rates) * sum(r * r for r in rates))
            if any(rates)
            else 0
        )
        if complete
        else None,
        "pair_received_rates_bps": rates if complete else None,
        "pair_sent_rates_bps": sent_rates if complete else None,
    }


def measure(f, protocol, pattern, rate, payload, label):
    print(f"measurement: {label}", flush=True)
    host_load_before = Path("/proc/loadavg").read_text().strip()
    rows = f.manifest["routers"]
    matrix = pairs(rows, pattern)
    stage = f.root / label
    stage.mkdir()
    shared = {m.shared_dir for m in f.machines.values()}
    assert len(shared) == 1
    barrier = next(iter(shared)) / "spraypoint-perf-start"
    barrier.unlink(missing_ok=True)
    for rid, m in f.machines.items():
        m.succeed(
            "mkdir -p /tmp/perf; rm -f /tmp/perf/exit /tmp/perf/ready /tmp/perf/result.json"
        )
        m.execute("pkill -x iperf3")
    for src, dst in matrix:
        port = 5201 + rows.index(src)
        m = f.machines[dst["router"]]
        m.succeed(
            f"taskset -c 0 ip netns exec {dst['host_namespace']} iperf3 -s -1 -p {port} >/tmp/perf/server-{port}.log 2>&1 &"
        )
    for src, dst in matrix:
        port = 5201 + rows.index(src)
        f.machines[dst["router"]].wait_until_succeeds(
            f"ip netns exec {dst['host_namespace']} ss -ltn | grep -q :{port}"
        )
    active = []
    for src in rows:
        flows = [
            {
                "dst": dst["host"],
                "address": dst["host_address"],
                "port": 5201 + rows.index(src),
            }
            for a, dst in matrix
            if a == src
        ]
        if not flows:
            continue
        job = {
            "namespace": src["host_namespace"],
            "protocol": protocol,
            "payload": payload,
            "rate_per_stream": max(1, rate // (len(matrix) * 8)),
            "start_barrier": "/tmp/shared/spraypoint-perf-start",
            "flows": flows,
        }
        m = f.machines[src["router"]]
        f.upload(m, "/tmp/perf/job.json", job)
        active.append(src["router"])
    for rid in active:
        f.machines[rid].succeed(
            "(set +e; python /etc/spraypoint-vm/perf_guest.py /tmp/perf/job.json; echo $? >/tmp/perf/exit) >/tmp/perf/client.log 2>&1 &"
        )
    for rid in active:
        f.machines[rid].wait_for_file("/tmp/perf/ready", timeout=timedelta(seconds=30))
    before = {rid: m.succeed("cat /proc/stat") for rid, m in f.machines.items()}
    barrier.touch()
    raw = []
    for rid in active:
        m = f.machines[rid]
        m.wait_for_file("/tmp/perf/exit", timeout=timedelta(seconds=90))
        result = f.read_json(m, "/tmp/perf/result.json")
        result["router"] = rid
        result["exit_code"] = int(m.succeed("cat /tmp/perf/exit").strip())
        raw.append(result)
    save(stage / "raw.json", raw)
    metrics = {
        **traffic_metrics(raw, protocol),
        "backend": f.dataplane,
        "protocol": protocol,
        "pattern": pattern,
        "target_bps": rate if protocol == "udp" else None,
        "udp_payload_bytes": payload if protocol == "udp" else None,
        "fairness_unit": "host pair (eight parallel streams)",
        "label": label,
        "host_load_before": host_load_before,
        "host_load_after": Path("/proc/loadavg").read_text().strip(),
    }
    metrics["cpu"] = {}
    for rid, m in f.machines.items():
        after = m.succeed("cat /proc/stat")
        metrics["cpu"][rid] = cpu_load(before[rid], after)
        (stage / f"cpu-before-r{rid}.txt").write_text(before[rid])
        (stage / f"cpu-after-r{rid}.txt").write_text(after)
        (stage / f"cpu-r{rid}.txt").write_text(
            m.succeed("cat /proc/stat /proc/softirqs; ps -eo pid,comm,time,pcpu")
        )
        if f.dataplane == "vpp":
            (stage / f"vpp-r{rid}.txt").write_text(
                m.succeed(
                    "vppctl -s /run/vpp/cli.sock show interface; vppctl -s /run/vpp/cli.sock show runtime"
                )
            )
    save(stage / "metrics.json", metrics)
    if metrics["status"] == "complete":
        print(
            f"measurement passed: {label}; received_mbps={metrics['received_bps'] / 1e6:.3f}; lost_packets={metrics['lost_packets']}",
            flush=True,
        )
    else:
        print(
            f"measurement setup failed: {label}; {metrics['setup_errors']}", flush=True
        )
        for rid, m in f.machines.items():
            m.copy_from_machine("/tmp/perf", f"performance-guests/{label}/r{rid}")
    return metrics


def run(machines, fixture):
    f = Fabric(machines, fixture, "linux")
    results = []
    strategies = [f.initial["strategy"]]
    if strategies[0]["kind"] != "spf_ecmp":
        strategies.append({"kind": "spf_ecmp"})
    try:
        # Alternate backend order between repetitions; never run competing cohorts.
        for repeat in range(3):
            for backend in ["linux", "vpp"] if repeat % 2 == 0 else ["vpp", "linux"]:
                for m in machines:
                    if m.is_up():
                        m.crash()
                f.dataplane = backend
                for m in machines:
                    m.start()
                for rid in f.machines:
                    f.start(rid)
                first = f.machines[min(f.machines)]
                versions = first.succeed("uname -r; iperf3 --version")
                if backend == "vpp":
                    versions += first.succeed(
                        "vppctl -s /run/vpp/cli.sock show version verbose"
                    )
                (f.root / f"r{repeat}-{backend}-versions.txt").write_text(versions)
                for strategy in strategies:
                    inp = copy.deepcopy(f.initial)
                    inp["strategy"] = strategy
                    prefix = f"r{repeat}-{backend}-{strategy['kind']}"
                    f.checkpoint(inp, prefix + "-correctness")
                    for pattern in ["pair", "permutation", "all-pairs"]:
                        results.append(
                            measure(f, "tcp", pattern, 0, 0, prefix + "-tcp-" + pattern)
                        )
                    for payload in [128, 1400]:
                        for rate in [10000000, 100000000, 1000000000]:
                            results.append(
                                measure(
                                    f,
                                    "udp",
                                    "permutation",
                                    rate,
                                    payload,
                                    f"{prefix}-udp-{payload}-{rate}",
                                )
                            )
        save(
            f.root / "performance.json",
            {
                "measurements": results,
                "scope": "virtual-fabric end-to-end; not bare-metal DPDK capacity",
                "fixture": f.manifest,
                "repetitions": 3,
                "streams_per_pair": 8,
                "warmup_seconds": 2,
                "measurement_seconds": 10,
            },
        )
        lines = [
            "# Virtual-fabric performance baseline",
            "",
            "Not a bare-metal DPDK throughput measurement.",
            "",
            "| Run | Status | Received Mbit/s | UDP lost packets | Pair fairness |",
            "| --- | --- | ---: | ---: | ---: |",
        ]
        lines += [
            (
                f"| {r['label']} | complete | {r['received_bps'] / 1e6:.3f} | {r['lost_packets'] if r['lost_packets'] is not None else '—'} | {r['jain_fairness']:.4f} |"
                if r["status"] == "complete"
                else f"| {r['label']} | setup failed | — | — | — |"
            )
            for r in results
        ]
        (f.root / "summary.md").write_text("\n".join(lines) + "\n")
    finally:
        for rid, m in f.machines.items():
            if m.is_up() and m.execute("test -d /tmp/perf")[0] == 0:
                m.copy_from_machine("/tmp/perf", f"performance-guests/r{rid}")
        shutil.copytree(
            f.root, Path(machines[0].out_dir) / "spraypoint-results", dirs_exist_ok=True
        )
