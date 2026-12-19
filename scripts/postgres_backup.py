"""Binary PostgreSQL backup operations for the single, temporary kind database."""

import hashlib
import json
import re
import subprocess

from scripts.kind_ci import K, require
from scripts.postgres_data import POD, canonical, fingerprint

PRIMARY = "clouddeploy"
TRIAL = "clouddeploy_restore_check"
USER = ["-U", PRIMARY]

# Compare canonical timestamps and the exact binary representation of each elapsed float.
# Use names and definitions, not database-specific object IDs, for schema comparisons.
STATE_SQL = """
SELECT json_build_object(
    'database', current_database(),
    'system_id', (pg_control_system()).system_identifier::text,
    'server_version', current_setting('server_version'),
    'releases', (SELECT coalesce(json_agg(r ORDER BY id DESC), '[]') FROM public.releases r),
    'samples', (SELECT coalesce(json_agg(json_build_array(
        bucket, requests, failures, encode(float8send(elapsed), 'hex')) ORDER BY bucket), '[]')
        FROM public.samples),
    'sequence', (SELECT json_build_object('last_value',last_value,'is_called',is_called)
        FROM public.releases_id_seq),
    'schema', json_build_object(
        'columns', (SELECT json_agg(json_build_array(table_name, column_name, data_type,
            is_nullable, column_default, identity_generation, character_maximum_length)
            ORDER BY table_name, ordinal_position)
            FROM information_schema.columns WHERE table_schema='public'),
        'indexes', (SELECT json_agg(indexdef ORDER BY indexname)
            FROM pg_indexes WHERE schemaname='public'),
        'constraints', (SELECT json_agg(json_build_array(conrelid::regclass::text,
            conname, pg_get_constraintdef(oid)) ORDER BY conrelid::regclass::text, conname)
            FROM pg_constraint WHERE connamespace='public'::regnamespace)
    )
)
"""


def pg(*command, data=None):
    # Do not use the text-mode deployment helper or a TTY for a custom archive.
    args = [*K, "exec", *(["-i"] if data is not None else []), POD, "-c", "postgres", "--"]
    result = subprocess.run(
        [*args, *command], input=data, capture_output=True, timeout=45, check=False
    )
    if result.returncode:
        # Database tool errors may contain COPY values. Keep them out of reports and logs.
        raise RuntimeError(f"{command[0]} failed with exit code {result.returncode}")
    return result.stdout


def sql(statement, database=PRIMARY):
    return pg("psql", *USER, "-d", database, "-XAtq", "-v", "ON_ERROR_STOP=1", "-c", statement)


def capture(database=PRIMARY):
    return parse_state(sql(STATE_SQL, database), database)


def parse_state(data, database=PRIMARY):
    state = json.loads(data)
    require(state.pop("database") == database, "Unexpected database connection")
    state["releases"] = canonical(state["releases"])
    return state


def describe(state):
    return {
        "releases": fingerprint(state["releases"]),
        "samples": fingerprint(state["samples"]),
        "schema_sha256": fingerprint(state["schema"])["sha256"],
        "sequence": state["sequence"],
        "system_id": state["system_id"],
        "server_version": state["server_version"],
    }


def require_match(source, restored):
    for key in ("system_id", "server_version", "schema", "sequence", "releases", "samples"):
        require(source[key] == restored[key], f"Restore mismatch in {key}")


def backup():
    archive = pg("pg_dump", *USER, "--format=custom", "--dbname", PRIMARY)
    require(archive.startswith(b"PGDMP"), "Missing PostgreSQL archive signature")
    return archive, {
        "format": "custom",
        "bytes": len(archive),
        "sha256": hashlib.sha256(archive).hexdigest(),
    }


def check_archive(archive, metadata):
    require(
        len(archive) == metadata["bytes"]
        and hashlib.sha256(archive).hexdigest() == metadata["sha256"],
        "Archive length or digest changed",
    )


def restore(archive, metadata, *, trial):
    check_archive(archive, metadata)
    destination = TRIAL if trial else PRIMARY
    pg(
        "pg_restore",
        *USER,
        "--dbname",
        destination,
        "--single-transaction",
        "--exit-on-error",
        "--no-owner",
        "--no-privileges",
        *([] if trial else ["--data-only"]),
        data=archive,
    )


def trial_restore(archive, metadata):
    check_archive(archive, metadata)
    toc = pg("pg_restore", "--list", data=archive).decode()
    for name in (
        "TABLE DATA public releases",
        "TABLE DATA public samples",
        "SEQUENCE SET public releases_id_seq",
    ):
        require(name in toc, f"Archive missing {name}")
    pg("createdb", *USER, "--template=template0", TRIAL)
    try:
        restore(archive, metadata, trial=True)
        return capture(TRIAL)
    finally:
        # Only reached after this job successfully created its own scratch database.
        pg("dropdb", *USER, TRIAL)


def loss_statement(source, marker):
    """Fence the fixed target again under the same lock as the simulated loss."""
    system_id = source["system_id"]
    require(
        re.fullmatch(r"[0-9]+", system_id) and re.fullmatch(r"backup-[0-9]+-[0-9]+", marker),
        "Invalid database or drill identity",
    )
    require(
        source["samples"] and source["releases"] and source["releases"][0]["version"] == marker,
        "Expected nonempty tables and current marker",
    )
    return f"""
BEGIN;
LOCK TABLE public.releases, public.samples IN ACCESS EXCLUSIVE MODE NOWAIT;
DO $check$
BEGIN
    IF current_database() <> 'clouddeploy'
        OR (pg_control_system()).system_identifier::text <> '{system_id}'
        OR (SELECT count(*) FROM public.releases) <> {len(source["releases"])}
        OR (SELECT count(*) FROM public.samples) <> {len(source["samples"])}
        OR NOT EXISTS (SELECT FROM public.releases WHERE environment='development'
            AND service='postgres-drill' AND version='{marker}')
    THEN RAISE EXCEPTION 'Unexpected recovery drill target or contents';
    END IF;
END
$check$;
TRUNCATE TABLE public.releases, public.samples RESTART IDENTITY;
COMMIT;
"""


def require_empty(source, damaged):
    require(
        damaged["system_id"] == source["system_id"] and damaged["schema"] == source["schema"],
        "Database identity or schema changed during loss simulation",
    )
    require(
        damaged["releases"] == damaged["samples"] == []
        and damaged["sequence"] == {"last_value": 1, "is_called": False},
        "Could not confirm row loss and sequence reset",
    )
