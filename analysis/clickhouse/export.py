"""Export immutable typed analytical snapshots, not a replacement for raw JSON."""

import argparse
import hashlib
import json
from pathlib import Path

from load import ClickHouse


def export(args):
    args.output.mkdir(parents=True, exist_ok=False)
    client = ClickHouse(args.database, args.port)
    metadata = {
        "database": args.database,
        "clickhouse_version": client.rows("SELECT version() AS version")[0]["version"],
        "provenance": json.loads(client.rows("SELECT raw FROM provenance")[0]["raw"]),
        "semantics": "Float64 analytical ratios; exact rationals/statuses remain in source JSON. No simulation rerun.",
        "tables": {},
    }
    for table in [
        "graphs",
        "topologies",
        "cases",
        "pairs",
        "link_loads",
        "pair_summary",
    ]:
        count = int(client.rows(f"SELECT count() AS n FROM {table}")[0]["n"])
        schema = client.rows(f"DESCRIBE TABLE {table}")
        order = client.rows(
            f"SELECT sorting_key FROM system.tables WHERE database=currentDatabase() AND name='{table}'"
        )[0]["sorting_key"]
        query = f"SELECT * FROM {table} ORDER BY {order} SETTINGS output_format_parquet_compression_method='zstd',output_format_parquet_row_group_size=100000,output_format_parquet_parallel_encoding=0 FORMAT Parquet"
        partial = args.output / f"{table}.partial"
        client.query(query, output=partial)
        with partial.open("rb") as stream:
            assert stream.read(4) == b"PAR1", f"invalid Parquet header: {table}"
            stream.seek(-4, 2)
            assert stream.read(4) == b"PAR1", f"invalid Parquet footer: {table}"
            stream.seek(0)
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        final = partial.with_suffix(".parquet")
        partial.rename(final)
        metadata["tables"][table] = {
            "rows": count,
            "bytes": final.stat().st_size,
            "sha256": digest,
            "schema": schema,
            "query": query,
        }
        print(f"{table}: {count} rows, {final.stat().st_size} bytes", flush=True)
    with (args.output / "manifest.json").open("x") as stream:
        json.dump(metadata, stream, indent=2, sort_keys=True)
        stream.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--database", default="spraypoint_small_v1")
    parser.add_argument("--port", type=int, default=8123)
    export(parser.parse_args())
