"""Shared Holo lifecycle and independent topology oracle for VM scenarios."""

import copy
import ipaddress
import json
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path

from fabric import (
    PROBE,
    ROOT,
    command,
    ctl,
    failure_cases,
    ip,
    load,
    save,
    setup,
    traffic,
    wait_for,
)

ENDPOINT = "http://127.0.0.1:10161"


def record_event(root, name, **details):
    path = Path(root) / "events.json"
    events = load(path) if path.exists() else []
    events.append(
        {
            "sequence": len(events),
            "observed_monotonic": time.monotonic(),
            "event": name,
            **details,
        }
    )
    save(path, events)


def fail_closed(reply, router, baseline):
    """Shared semantic assertion: only local delivery and all ingress guards."""
    learning = reply.get("learning") or {}
    if not learning.get("provider_error") or not reply.get("state"):
        return False
    fib = reply["state"]["routers"].get(str(router))
    original = baseline["routers"][str(router)]
    if not fib or fib["ingress"] != original["ingress"] or fib["groups"]:
        return False
    for context in ["spray", "pointing"]:
        local = {
            h: e
            for h, e in original[context].items()
            if e["action"]["kind"] == "deliver"
        }
        if fib[context] != local:
            return False
    return not reply["converged"] and reply["accepted_input_digest"] is None


def sid(router):
    return f"0000.0000.{router + 1:04x}"


def local_config(manifest, router):
    return {
        "router": router["router"],
        "instance": "fabric",
        "fabric": {
            end["interface"]: int(ipaddress.ip_address(end["address"]))
            for link in manifest["links"]
            for end in [link["a"], link["b"]]
            if end["router"] == router["router"]
        },
        "hosts": {
            router["host_interface"]: {
                "network": int(
                    ipaddress.ip_network(
                        f"{router['host_address']}/24", strict=False
                    ).network_address
                ),
                "length": 24,
            }
        },
    }


def yang_config(local):
    names = [*local["fabric"], *local["hosts"]]
    return {
        "ietf-interfaces:interfaces": {
            "interface": [
                {"name": n, "type": "iana-if-type:ethernetCsmacd", "ietf-ip:ipv4": {}}
                for n in names
            ]
        },
        "ietf-routing:routing": {
            "control-plane-protocols": {
                "control-plane-protocol": [
                    {
                        "type": "ietf-isis:isis",
                        "name": local["instance"],
                        "ietf-isis:isis": {
                            "level-type": "level-2",
                            "system-id": sid(local["router"]),
                            "area-address": ["49.0000"],
                            "metric-type": {"value": "wide-only"},
                            "address-families": {
                                "address-family-list": [
                                    {"address-family": "ipv4", "enabled": True}
                                ]
                            },
                            "interfaces": {
                                "interface": [
                                    {
                                        "name": n,
                                        "interface-type": "point-to-point",
                                        "passive": n in local["hosts"],
                                        "hello-interval": {"value": 1},
                                        "hello-multiplier": {"value": 3},
                                        "metric": {"value": 10},
                                        "address-families": {
                                            "address-family-list": [
                                                {"address-family": "ipv4"}
                                            ]
                                        },
                                    }
                                    for n in names
                                ]
                            },
                        },
                    }
                ]
            }
        },
        "ietf-system:system": {"hostname": f"r{local['router']}"},
    }


def bootstrap(manifest):
    for r in manifest["routers"]:
        rid = r["router"]
        folder = ROOT / f"r{rid}"
        folder.mkdir(parents=True, exist_ok=True)
        local = local_config(manifest, r)
        save(folder / "local.json", local)
        save(folder / "holo.json", yang_config(local))
        (folder / "holod.toml").write_text(f'''user = "root"
group = "root"
database_path = "{folder}/holo.db"
[logging.file]
enabled = false
[logging.stdout]
enabled = true
[plugins.grpc]
enabled = true
address = "127.0.0.1:50051"
[plugins.gnmi]
enabled = true
address = "127.0.0.1:10161"
''')
        command(
            "systemd-run",
            f"--unit=holo-r{rid}",
            f"--property=NetworkNamespacePath=/run/netns/r{rid}",
            "holod",
            "--config",
            folder / "holod.toml",
        )
    for r in manifest["routers"]:
        rid = r["router"]
        deadline = time.monotonic() + 30
        while True:
            result = command(
                "ip",
                "netns",
                "exec",
                f"r{rid}",
                "holo-topology",
                "configure",
                "http://127.0.0.1:50051",
                ROOT / f"r{rid}/holo.json",
                check=False,
            )
            if result.returncode == 0:
                break
            if time.monotonic() > deadline:
                raise RuntimeError(result.stderr)
            time.sleep(0.25)


def expected_graph(manifest):
    return {
        "routers": sorted(r["router"] for r in manifest["routers"]),
        "edges": sorted(
            [
                {
                    "a": min(link["a"]["router"], link["b"]["router"]),
                    "b": max(link["a"]["router"], link["b"]["router"]),
                    "metric": 10,
                }
                for link in manifest["links"]
            ],
            key=lambda e: (e["a"], e["b"]),
        ),
        "hosts": sorted(
            [
                {
                    "router": r["router"],
                    "prefix": next(iter(local_config(manifest, r)["hosts"].values())),
                }
                for r in manifest["routers"]
            ],
            key=lambda h: (h["prefix"]["network"], h["router"]),
        ),
    }


def gate(fixture):
    manifest, initial = load(fixture / "manifest.json"), load(fixture / "input.json")
    ROOT.mkdir(parents=True, exist_ok=True)
    setup(manifest, initial, start_daemons=False)
    bootstrap(manifest)
    expected = expected_graph(manifest)
    save(ROOT / "expected.json", expected)
    deadline = time.monotonic() + 120
    pending = {r["router"] for r in manifest["routers"]}
    while pending and time.monotonic() < deadline:
        for rid in sorted(pending):
            folder = ROOT / f"r{rid}"
            response = command(
                "ip",
                "netns",
                "exec",
                f"r{rid}",
                "holo-topology",
                "get",
                ENDPOINT,
                check=False,
            )
            (folder / "get-error.txt").write_text(response.stderr)
            if response.returncode:
                continue
            save(folder / "state.json", json.loads(response.stdout))
            parsed = command(
                "holo-topology",
                "decode",
                folder / "local.json",
                folder / "state.json",
                check=False,
            )
            (folder / "decode-error.txt").write_text(parsed.stderr)
            if parsed.returncode:
                continue
            snapshot = json.loads(parsed.stdout)
            save(folder / "snapshot.json", snapshot)
            save(folder / "diff.json", graph_diff(expected, snapshot["graph"]))
            if snapshot["graph"] == expected:
                pending.remove(rid)
        time.sleep(0.25)
    if pending:
        for rid in sorted(pending):
            folder = ROOT / f"r{rid}"
            print(f"r{rid}: {(folder / 'decode-error.txt').read_text()}", flush=True)
            if (folder / "snapshot.json").exists():
                print(json.dumps(load(folder / "snapshot.json")["graph"]), flush=True)
        raise RuntimeError(
            f"Holo graph mismatch on {pending}; see per-router state and decoder errors in {ROOT}"
        )
    print("Holo modeled topology equals physical graph on every router", flush=True)
    return manifest, initial


def graph_diff(expected, actual):
    actual = actual or {"routers": [], "edges": [], "hosts": []}
    diff = {}
    for kind in ["routers", "edges", "hosts"]:
        diff[f"missing_{kind}"] = [x for x in expected[kind] if x not in actual[kind]]
        diff[f"unexpected_{kind}"] = [
            x for x in actual[kind] if x not in expected[kind]
        ]
    metrics = {(e["a"], e["b"]): e["metric"] for e in expected["edges"]}
    diff["metric_differences"] = [
        {
            "a": e["a"],
            "b": e["b"],
            "expected": metrics[(e["a"], e["b"])],
            "actual": e["metric"],
        }
        for e in actual["edges"]
        if (e["a"], e["b"]) in metrics and metrics[(e["a"], e["b"])] != e["metric"]
    ]
    return diff


def configure_routers(manifest, initial):
    for r in manifest["routers"]:
        rid = r["router"]
        save(
            f"/etc/spraypoint-r{rid}.json",
            {
                "bindings": r["bindings"],
                "socket": f"/run/spraypoint-r{rid}/control.sock",
                "state_file": f"/var/lib/spraypoint-r{rid}/desired.json",
                "holo": {
                    "endpoint": ENDPOINT,
                    "local": local_config(manifest, r),
                    "seed": initial["seed"],
                    "strategy": initial["strategy"],
                },
            },
        )
        command("systemctl", "restart", f"spraypoint-r{rid}")


def checkpoint(manifest, physical, name, epoch):
    stage = ROOT / f"{epoch:05d}-{name}"
    stage.mkdir()
    save(stage / "physical.json", physical)
    live = {r["id"] for r in physical["topology"]["routers"] if r["up"]}
    references = {}
    for rid in sorted(live):
        result = command(
            "spraypoint-fixture",
            "learned-reference",
            stage / "physical.json",
            f"/etc/spraypoint-r{rid}.json",
        )
        references[rid] = json.loads(result.stdout)
        save(stage / f"reference-r{rid}.json", references[rid])
    deadline = time.monotonic() + 60
    stable = 0
    timeline = []
    observed = {"routers": {}}
    while time.monotonic() < deadline:
        ready = True
        for rid in sorted(live):
            reply = ctl(rid, "dump", check=False)
            save(stage / f"observed-r{rid}.json", reply)
            learning = reply.get("learning") or {}
            expected = references[rid]
            diff = graph_diff(expected["graph"], learning.get("graph"))
            save(stage / f"diff-r{rid}.json", diff)
            matched = (
                reply["ok"]
                and learning.get("graph") == expected["graph"]
                and learning.get("canonical_graph_digest") == expected["graph_digest"]
                and reply["accepted_input_digest"] == expected["input_digest"]
                and reply["state"] == expected["forwarding"]
                and learning["routing_generation"] == learning["dataplane_generation"]
            )
            ready &= matched
            timeline.append(
                {
                    "observed_monotonic": time.monotonic(),
                    "router": rid,
                    "graph": learning.get("canonical_graph_digest"),
                    "routing_generation": learning.get("routing_generation"),
                    "dataplane_generation": learning.get("dataplane_generation"),
                    "error": reply.get("error"),
                    "matched": matched,
                    "learning": learning,
                }
            )
            if matched:
                observed["routers"].update(reply["state"]["routers"])
        save(stage / "timeline.json", timeline)
        stable = stable + 1 if ready else 0
        if stable >= 3:
            break
        time.sleep(0.25)
    else:
        raise RuntimeError(
            f"{name}: convergence failed; graph diffs, provider errors and timeline in {stage}"
        )
    for rid in sorted(live):
        assert ctl(rid, "reconcile")["writes"] == 0
    save(stage / "observed.json", observed)
    # The packet observer uses physical interface IDs; label links by canonical
    # router pairs to match the learned FIB. This does not feed any controller.
    measured = copy.deepcopy(physical)
    interfaces = {i["id"]: i["router"] for i in measured["topology"]["interfaces"]}
    for link in measured["topology"]["links"]:
        a, b = interfaces[link["a"]], interfaces[link["b"]]
        link["id"] = min(a, b) * 16384 + max(a, b)
        link["capacity"] = 1
    summary = traffic(manifest, measured, observed, stage, epoch)
    record_event(ROOT, "connectivity_verified", checkpoint=name)
    print(
        f"{name}: {summary['delivered']} delivered, {summary['physically_unreachable']} physically unreachable",
        flush=True,
    )
    return observed


def full(fixture):
    manifest, initial = gate(fixture)
    servers = []
    files = ExitStack()
    try:
        for r in manifest["routers"]:
            log = files.enter_context(open(ROOT / f"host-{r['host']}.log", "w"))  # noqa: SIM115 -- ExitStack owns the stream
            p = subprocess.Popen(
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
            servers.append((p, log))
            wait_for(
                lambda r=r: (
                    "45000"
                    in command(
                        "ip", "netns", "exec", r["host_namespace"], "ss", "-lun"
                    ).stdout
                )
            )
        strategies = [{"kind": "spf_ecmp"}]
        if len(manifest["routers"]) > 2:
            strategies.append(initial["strategy"])
        epoch = 0
        for strategy in strategies:
            base = copy.deepcopy(initial)
            base["strategy"] = strategy
            configure_routers(manifest, base)
            for r in manifest["routers"]:
                wait_for(
                    lambda r=r: Path(
                        f"/run/spraypoint-r{r['router']}/control.sock"
                    ).exists()
                )
            baseline = checkpoint(manifest, base, strategy["kind"] + "-baseline", epoch)
            epoch += 1
            if len(manifest["routers"]) > 2:
                for kind, index, identifier in failure_cases(
                    base, representative="--chaos" not in sys.argv
                ):
                    failed = copy.deepcopy(base)
                    links = (
                        [manifest["links"][index]]
                        if kind == "link"
                        else [
                            link
                            for link in manifest["links"]
                            if identifier in (link["a"]["router"], link["b"]["router"])
                        ]
                    )
                    if kind == "router":
                        record_event(
                            ROOT, "router_down", router=identifier, strategy=strategy
                        )
                        command(
                            "systemctl",
                            "stop",
                            f"spraypoint-r{identifier}",
                            f"holo-r{identifier}",
                        )
                        failed["topology"]["routers"][index]["up"] = False
                    else:
                        record_event(
                            ROOT, "link_down", link=identifier, strategy=strategy
                        )
                        failed["topology"]["links"][index]["up"] = False
                    for link in links:
                        for end in [link["a"], link["b"]]:
                            ip(
                                f"r{end['router']}",
                                "link",
                                "set",
                                end["interface"],
                                "down",
                            )
                    checkpoint(
                        manifest,
                        failed,
                        strategy["kind"] + f"-{kind}-{identifier}-down",
                        epoch,
                    )
                    epoch += 1
                    record_event(
                        ROOT,
                        f"{kind}_restore",
                        identifier=identifier,
                        strategy=strategy,
                    )
                    for link in links:
                        for end in [link["a"], link["b"]]:
                            ip(
                                f"r{end['router']}",
                                "link",
                                "set",
                                end["interface"],
                                "up",
                            )
                    if kind == "router":
                        bootstrap({**manifest, "routers": [manifest["routers"][index]]})
                        command("systemctl", "restart", f"spraypoint-r{identifier}")
                    restored = checkpoint(
                        manifest,
                        base,
                        strategy["kind"] + f"-{kind}-{identifier}-restored",
                        epoch,
                    )
                    assert restored == baseline, "restoration changed the FIB"
                    epoch += 1
            # Holo remains alive with SPF routes in main. Freeze our controller,
            # remove one remote route, and prove main cannot rescue the probe.
            first = manifest["routers"][0]
            rid = first["router"]
            command("systemctl", "kill", "--signal=STOP", f"spraypoint-r{rid}")
            destination = manifest["routers"][1]["host_address"]
            try:
                prefix = str(ipaddress.ip_network(f"{destination}/24", strict=False))
                ip(f"r{rid}", "route", "del", prefix, "table", "10000")
                command("systemctl", "is-active", f"holo-r{rid}")
                probe = command(
                    "ip",
                    "netns",
                    "exec",
                    manifest["routers"][0]["host_namespace"],
                    "ping",
                    "-c",
                    "1",
                    "-W",
                    "1",
                    destination,
                    check=False,
                )
                assert probe.returncode != 0, (
                    "Holo/kernel main rescued missing authoritative forwarding"
                )
            finally:
                command("systemctl", "kill", "--signal=CONT", f"spraypoint-r{rid}")
            checkpoint(manifest, base, strategy["kind"] + "-drift-repaired", epoch)
            epoch += 1
            # Freeze management and protocol processing without deleting Holo's
            # installed main-table routes. Our one-second RPC deadline expires.
            command("systemctl", "kill", "--signal=STOP", f"holo-r{rid}")
            record_event(ROOT, "provider_stopped", router=rid, strategy=strategy)
            try:

                def withdrawn():
                    reply = ctl(rid, "dump", check=False)
                    save(ROOT / f"{strategy['kind']}-provider-loss.json", reply)
                    return fail_closed(reply, rid, baseline)

                wait_for(withdrawn)
            finally:
                command("systemctl", "kill", "--signal=CONT", f"holo-r{rid}")
            assert (
                checkpoint(
                    manifest, base, strategy["kind"] + "-provider-restored", epoch
                )
                == baseline
            )
            epoch += 1
        save(
            ROOT / "success.json",
            {"dataplane": "linux", "topology_source": "holo", "checkpoints": epoch},
        )
    finally:
        for p, log in servers:
            p.terminate()
            p.wait(timeout=10)
            log.close()
        files.close()


if __name__ == "__main__":
    if "--gate" in sys.argv[2:]:
        gate(Path(sys.argv[1]))
    else:
        full(Path(sys.argv[1]))
