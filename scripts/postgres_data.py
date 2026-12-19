"""Compare the complete disposable release journal across the SQL and HTTP interfaces."""

import hashlib
import json
from datetime import UTC, datetime
from urllib.request import Request, urlopen

from scripts.deploy import get, read
from scripts.kind_ci import K, require

POD = "clouddeploy-db-0"
SQL = """
SELECT json_build_object(
    'database_id', (pg_control_system()).system_identifier::text,
    'started_at', pg_postmaster_start_time(),
    'in_recovery', pg_is_in_recovery(),
    'fsync', current_setting('fsync'),
    'synchronous_commit', current_setting('synchronous_commit'),
    'rows', (SELECT coalesce(json_agg(r ORDER BY id DESC), '[]'::json) FROM releases r)
)
"""
HISTORY = "/api/releases?limit=100"


def canonical(rows):
    """Normalize timestamptz formatting only. Preserve all fields, IDs and ordering."""
    result = []
    for item in rows:
        timestamp = datetime.fromisoformat(item["created_at"])
        require(timestamp.tzinfo is not None, "Release timestamp has no time zone")
        result.append(item | {"created_at": timestamp.astimezone(UTC).isoformat()})
    ids = [row["id"] for row in result]
    require(ids == sorted(set(ids), reverse=True), "Duplicate or unordered release IDs")
    return result


def fingerprint(rows):
    encoded = json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()
    return {"count": len(rows), "sha256": hashlib.sha256(encoded).hexdigest()}


def snapshot(base):
    # Inside the ephemeral database pod, psql uses the local Unix socket.
    db = json.loads(
        read(
            *K,
            "exec",
            POD,
            "-c",
            "postgres",
            "--",
            "psql",
            "-XAtq",
            "-v",
            "ON_ERROR_STOP=1",
            "-U",
            "clouddeploy",
            "-d",
            "clouddeploy",
            "-c",
            SQL,
        )
    )
    rows = canonical(db.pop("rows"))
    require(
        db["fsync"] == db["synchronous_commit"] == "on" and not db["in_recovery"],
        "PostgreSQL is not a writable primary with durable commits",
    )
    require(0 < len(rows) <= 100, "Expected a nonempty journal within one API page")
    require(rows == canonical(get(base + HISTORY)), "SQL and API journals differ")
    return rows, db | fingerprint(rows)


def verify_recovery(before, after):
    require(before["database_id"] == after["database_id"], "Database system identity changed")
    require(
        datetime.fromisoformat(after["started_at"]) > datetime.fromisoformat(before["started_at"]),
        "Postmaster did not restart",
    )
    require(
        before["count"] == after["count"] and before["sha256"] == after["sha256"],
        "Journal contents changed across the fault",
    )


def commit_marker(base, token, version, previous):
    """Write once. An ambiguous response must not be retried as a duplicate commit."""
    require(not any(r["version"] == version for r in previous), "Marker already exists")
    body = {"service": "postgres-drill", "version": version, "status": "success"}
    req = Request(
        base + "/api/releases",
        json.dumps(body).encode(),
        {"Authorization": "Bearer " + token, "Content-Type": "application/json"},
    )
    with urlopen(req, timeout=6) as response:
        require(response.status == 201, "Marker was not committed")
        (marker,) = canonical([json.load(response)])
    require(
        all(marker[k] == v for k, v in body.items())
        and marker["environment"] == "development"
        and marker["id"] > previous[0]["id"],
        "Unexpected marker identity",
    )
    rows, metadata = snapshot(base)
    require(rows == [marker, *previous], "Expected exactly one new row with prior records intact")
    return rows, metadata | {"marker_id": marker["id"], "marker_version": version}
