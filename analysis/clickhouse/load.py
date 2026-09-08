"""Local-only, fail-closed import. No third-party Python dependencies.

Source JSON remains immutable. A fresh database is mandatory; an interrupted
import is left for inspection, never silently truncated or appended on retry.
"""

import argparse
import hashlib
import http.client
import json
import re
import sys
import urllib.parse
from pathlib import Path


class ClickHouse:
    def __init__(self, database, port=8123):
        if not re.fullmatch(r"spraypoint_[a-z0-9_]+", database):
            raise ValueError("database must be a spraypoint_-prefixed SQL identifier")
        self.database = database
        self.port = port

    def query(self, sql, data=None, database=True, output=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=600)
        params = {
            "query": sql,
            "max_threads": 4,
            "max_memory_usage": 4_000_000_000,
            "wait_end_of_query": 1,
        }
        if database:
            params["database"] = self.database
        target = "/?" + urllib.parse.urlencode(params)
        try:
            if isinstance(data, Path):
                connection.putrequest("POST", target)
                connection.putheader("Content-Length", str(data.stat().st_size))
                connection.endheaders()
                with data.open("rb") as stream:
                    while block := stream.read(1024 * 1024):
                        connection.send(block)
            else:
                connection.request("POST", target, body=data or b"")
            response = connection.getresponse()
            if output is not None and response.status == 200:
                with output.open("xb") as stream:
                    while block := response.read(1024 * 1024):
                        stream.write(block)
                return ""
            body = response.read()
            if response.status != 200:
                raise RuntimeError(body.decode())
            return body.decode()
        finally:
            connection.close()

    def rows(self, sql):
        return [
            json.loads(line)
            for line in self.query(sql + " FORMAT JSONEachRow").splitlines()
        ]

    def script(self, path):
        # These checked-in SQL files contain no semicolons in literals/comments.
        for statement in path.read_text().split(";"):
            if statement.strip():
                print(statement.strip().splitlines()[-1][:100], file=sys.stderr)
                self.query(statement)


def load(args):
    source = args.dataset.resolve()
    manifest = json.loads(args.manifest.read_text())
    config = json.loads((source / "config.json").read_text())
    if config != manifest["plan"]["config"]:
        raise ValueError("manifest/config mismatch")
    for filename, expected in manifest["sha256"].items():
        print(f"verify {filename}", file=sys.stderr)
        with (source / filename).open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if actual != expected:
            raise ValueError(f"checksum mismatch: {filename}")
    client = ClickHouse(args.database, args.port)
    # No IF NOT EXISTS: an existing database is never adopted or overwritten.
    client.query(f"CREATE DATABASE {args.database}", database=False)
    here = Path(__file__).parent
    client.script(here / "schema.sql")
    client.query("INSERT INTO provenance FORMAT JSONAsString", args.manifest)
    for table, filename in [
        ("raw_catalog", "catalog.jsonl"),
        ("raw_observations", "observations.jsonl"),
    ]:
        print(f"import {filename}", file=sys.stderr)
        client.query(f"INSERT INTO {table} FORMAT JSONAsString", source / filename)
    failures = []
    for path in sorted((source / "chunks").glob("*.failures.json")):
        graph_id = path.name.removesuffix(".failures.json")
        if not re.fullmatch(r"[0-9a-f]{64}", graph_id):
            raise ValueError("invalid failure catalog ID")
        for failure in json.loads(path.read_text()):
            failures.append(
                json.dumps(
                    {"graph_id": graph_id, "failure": failure}, separators=(",", ":")
                )
            )
    if len(failures) != manifest["plan"]["failure_graphs"]:
        raise ValueError("failure graph count mismatch")
    client.query(
        "INSERT INTO raw_failures FORMAT JSONAsString",
        ("\n".join(failures) + "\n").encode(),
    )
    print("project typed analytical tables", file=sys.stderr)
    client.script(here / "project.sql")
    counts = client.rows(
        "SELECT count() AS rows,uniqExact(case_id) AS distinct_cases,countIf(measured) AS measured,sum(delivered_flows) AS delivered,sum(unreachable_flows) AS unreachable FROM cases"
    )[0]
    expected = manifest["summary"]
    assert (
        int(counts["rows"]) == int(counts["distinct_cases"]) == expected["observations"]
    ), counts
    assert int(counts["measured"]) == expected["measured_cases"], counts
    assert int(counts["delivered"]) == expected["delivered_flows"], counts
    assert int(counts["unreachable"]) == expected["physically_unreachable_flows"], (
        counts
    )
    assert (
        int(client.rows("SELECT count() AS n FROM graphs")[0]["n"])
        == expected["graphs"]
    )
    missing = client.rows(
        "SELECT count() AS n FROM cases c LEFT ANTI JOIN topologies t ON c.graph_id=t.graph_id AND c.failures_key=t.failures_key"
    )[0]
    assert int(missing["n"]) == 0, missing
    print(json.dumps({"database": args.database, "verified": counts}, sort_keys=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument(
        "--manifest", type=Path, default=Path("docs/sweeps/small-v1/manifest.json")
    )
    parser.add_argument("--database", default="spraypoint_small_v1")
    parser.add_argument("--port", type=int, default=8123)
    load(parser.parse_args())
