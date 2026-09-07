"""Compare observed forwarding semantics, never backend-specific FIB encodings."""

import json
import sys
from pathlib import Path


def semantics(state):
    routers = {}
    for router, fib in state["routers"].items():
        entries = {}
        for context in ["spray", "pointing"]:
            for entry in fib[context].values():
                action = entry["action"]
                if action["kind"] == "group":
                    value = sorted(
                        (hop["neighbor"], hop["interface"])
                        for hop in fib["groups"][str(action["id"])]
                    )
                else:
                    value = action
                prefix = entry["prefix"]
                entries[f"{context}:{prefix['network']}/{prefix['length']}"] = value
        routers[router] = {"ingress": fib["ingress"], "entries": entries}
    return routers


def checkpoints(root, filename):
    found = {}
    for path in Path(root).rglob(filename):
        if not list(path.parent.glob("reference-r*.json")):
            continue
        # Linux netns prefixes checkpoints with the ordered event number.
        label = path.parent.name
        if label.split("-", 1)[0].isdigit():
            label = label.split("-", 1)[1]
        if label in found:
            raise AssertionError(f"duplicate checkpoint: {label}")
        found[label] = semantics(json.loads(path.read_text()))
    return found


def compare(linux, vpp):
    required = {
        f"{strategy}-{stage}"
        for strategy in ["spf_ecmp", "spraypoint"]
        for stage in [
            "baseline",
            "link-0-down",
            "link-0-restored",
            "router-0-down",
            "router-0-restored",
            "drift-repaired",
            "provider-restored",
        ]
    }
    assert required <= linux.keys(), (
        f"missing Linux checkpoints: {required - linux.keys()}"
    )
    assert required <= vpp.keys(), f"missing VPP checkpoints: {required - vpp.keys()}"
    for label in sorted(required):
        assert linux[label] == vpp[label], f"forwarding semantics differ at {label}"
    return {"equivalent_checkpoints": sorted(required)}


if __name__ == "__main__":
    print(
        json.dumps(
            compare(
                checkpoints(sys.argv[1], "observed.json"),
                checkpoints(sys.argv[2], "fib.json"),
            ),
            sort_keys=True,
        )
    )
