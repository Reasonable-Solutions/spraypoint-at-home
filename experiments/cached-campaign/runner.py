"""Versioned composition of verified flat CPU and cached selection executors."""

import fcntl
import importlib.util
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "experiments/selection"))
import selector

spec = importlib.util.spec_from_file_location(
    "flat_executor", ROOT / "experiments/flat-cpu/campaign.py"
)
flat = importlib.util.module_from_spec(spec)
spec.loader.exec_module(flat)
original = selector.original


def sources():
    return {
        str(p.relative_to(ROOT)): original.base.sha(p)
        for p in sorted(Path(__file__).parent.glob("*.py"))
    }


def proof(out, evidence):
    config, catalog = original.frozen(out, out / "bin/spraypoint-experiments")
    report = original.read(evidence / "report.json")
    candidate = original.read(evidence / "selection.json")
    chosen = original.read(out / "selection.json")
    if (
        report.get("reference_equal") is not True
        or original.encoded(candidate) != original.encoded(chosen)
        or report["selection_digest"] != original.protocol.digest(chosen)
        or report["sources"] != selector.identity()
        or report["plan_sha256"] != original.base.sha(out / "plan.json")
    ):
        raise ValueError("full selection equivalence/identity gate failed")
    namespace = original.protocol.digest(
        {
            "sources": selector.identity(),
            "python": sys.version,
            "numpy": original.np.__version__,
        }
    )
    if report["namespace"] != namespace:
        raise ValueError("selector cache environment differs")
    cache = ROOT / "target/selection-cache-v1" / f"{namespace}.sqlite"
    if not cache.is_file():
        raise ValueError("verified summary cache missing")
    activation = original.read(out / "executors/flat-cpu-v1/activation.json")
    if (
        activation["sources"] != flat.sources()
        or activation["binary_sha256"]
        != flat.sha(out / "executors/flat-cpu-v1/spraypoint-flat-cpu")
        or activation["oracle_sha256"] != flat.sha(out / "bin/spraypoint-experiments")
        or activation["plan_sha256"] != flat.sha(out / "plan.json")
    ):
        raise ValueError("flat CPU activation changed")
    return {
        "version": 1,
        "executor": "cached-selection-v1",
        "sources": sources(),
        "evidence": str(evidence.resolve()),
        "report_sha256": original.base.sha(evidence / "report.json"),
        "selection_digest": original.protocol.digest(chosen),
        "namespace": namespace,
        "config_digest": original.protocol.digest(config),
        "catalog_digest": original.protocol.digest(catalog),
        "plan_sha256": original.base.sha(out / "plan.json"),
        "flat_activation_sha256": original.base.sha(
            out / "executors/flat-cpu-v1/activation.json"
        ),
    }


def install(out):
    folder = out / "executors/cached-selection-v1"
    activation = original.read(folder / "activation.json")
    if activation != proof(out, Path(activation["evidence"])):
        raise ValueError("cached selector activation changed")
    flat.install(out)
    reference = original.read(out / "selection.json")

    def cached_selection(directory, config, catalog):
        if (
            directory.resolve() != out.resolve()
            or original.protocol.digest(config) != activation["config_digest"]
            or original.protocol.digest(catalog) != activation["catalog_digest"]
            or sources() != activation["sources"]
        ):
            raise ValueError("unexpected cached selection inputs or changed adapter")
        start = time.monotonic()
        # The original full freeze check stays in force, including source/binary checks.
        original.frozen(out, out / "bin/spraypoint-experiments")
        if activation != proof(out, Path(activation["evidence"])):
            raise ValueError("selection evidence changed")
        result, stats = selector.select(
            out,
            config,
            catalog,
            ROOT / "target/selection-cache-v1" / f"{activation['namespace']}.sqlite",
            2,
        )
        if original.encoded(result) != original.encoded(reference):
            raise ValueError("cached selection changed from verified reference")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
        original.write(
            folder / "runs" / f"{stamp}.json",
            {
                "activation_sha256": original.base.sha(folder / "activation.json"),
                "seconds": time.monotonic() - start,
                "counts": stats["counts"],
                "selection_digest": original.protocol.digest(result),
                "reference_equal": True,
            },
        )
        print(
            f"cached selection verified in {time.monotonic() - start:.3f}s", flush=True
        )
        return result

    original.selection = cached_selection


def main():
    if len(sys.argv) < 3:
        raise SystemExit(
            "usage: runner.py all|discovery|validation|... CAMPAIGN [original options]"
        )
    out = Path(sys.argv[2]).resolve()
    with (out / "locks/flat-cpu-coordinator").open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        install(out)
        original.main()


if __name__ == "__main__":
    main()
