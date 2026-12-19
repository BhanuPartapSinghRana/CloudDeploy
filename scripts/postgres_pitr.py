"""Physical backup and archive-only replay on the disposable PostgreSQL pod."""

import hashlib
import json
import re
import time
from datetime import UTC, datetime

from scripts import postgres_backup as db
from scripts.kind_ci import require

ARCHIVE = "/var/lib/postgresql/data/wal-archive"
ROOT = "/tmp/clouddeploy-pitr"
BASE = ROOT + "/base"
COPY = ROOT + "/replay"
TRACE = ROOT + "/restored"
SEGMENT = re.compile(r"[0-9A-F]{24}")
PORT = "55433"


def primary():
    status = json.loads(
        db.sql("""
        SELECT json_build_object(
            'system_id', (pg_control_system()).system_identifier::text,
            'archive_mode', current_setting('archive_mode'),
            'wal_level', current_setting('wal_level'),
            'commit_times', current_setting('track_commit_timestamp'),
            'full_pages', current_setting('full_page_writes'),
            'segment_bytes', pg_size_bytes(current_setting('wal_segment_size')),
            'in_recovery', pg_is_in_recovery(),
            'timeline', (pg_control_checkpoint()).timeline_id,
            'archive_failures', failed_count
        ) FROM pg_stat_archiver
    """)
    )
    require(
        status["archive_mode"] == status["commit_times"] == status["full_pages"] == "on"
        and status["wal_level"] == "replica"
        and not status["in_recovery"]
        and status["archive_failures"] == 0,
        "Expected a healthy primary with WAL archiving and commit tracking",
    )
    return status


def base_backup():
    # Refuse a pre-existing workspace. Use only the pod's local replication socket.
    db.pg("mkdir", "-m", "700", ROOT)
    db.pg(
        "pg_basebackup",
        *db.USER,
        "--no-password",
        "--checkpoint=fast",
        "--wal-method=none",
        "--manifest-checksums=SHA256",
        "-D",
        BASE,
    )
    db.pg("pg_verifybackup", "--wal-directory", ARCHIVE, BASE)
    manifest = db.pg("cat", BASE + "/backup_manifest")
    files = json.loads(manifest)
    (wal_range,) = files["WAL-Ranges"]
    label = db.pg("cat", BASE + "/backup_label").decode()
    segment = re.search(r"START WAL LOCATION: \S+ \(file ([0-9A-F]{24})\)", label)
    require(
        segment and not db.pg("find", BASE + "/pg_wal", "-type", "f"),
        "Expected a physical backup without bundled WAL",
    )
    return {
        "manifest_sha256": hashlib.sha256(manifest).hexdigest(),
        "files": len(files["Files"]),
        "bytes": sum(item["Size"] for item in files["Files"]),
        "wal_range": wal_range,
        "start_segment": segment[1],
        "verified": True,
    }


def timestamp(value):
    instant = datetime.fromisoformat(value)
    require(instant.tzinfo is not None, "Expected timezone-aware PostgreSQL time")
    return instant.astimezone(UTC)


def target_snapshot():
    # Block writers just while reading the timestamp and both tables in one transaction.
    # The target is the server clock, independent of runner time or API timestamps.
    result = json.loads(
        db.sql(f"""
        BEGIN;
        SET LOCAL lock_timeout = '3s';
        LOCK TABLE public.releases, public.samples IN SHARE MODE;
        SELECT json_build_object('at', clock_timestamp(), 'state', ({db.STATE_SQL}));
        COMMIT;
    """)
    )
    return timestamp(result["at"]).isoformat(), db.parse_state(json.dumps(result["state"]))


def commit_times(keep_id, late_id):
    require(
        type(keep_id) is int and type(late_id) is int and 0 < keep_id < late_id,
        "Invalid marker IDs",
    )
    results = json.loads(
        db.sql(f"""
        SELECT json_agg(json_build_object(
            'id', id, 'xid', xmin::text, 'committed_at', pg_xact_commit_timestamp(xmin)
        ) ORDER BY id) FROM public.releases WHERE id IN ({keep_id}, {late_id})
    """)
    )
    keep, late = results
    require(
        keep["id"] == keep_id and late["id"] == late_id and keep["xid"] != late["xid"],
        "Did not find two distinct marker commits",
    )
    return keep, late


def archive_markers():
    segment = db.sql("SELECT pg_walfile_name(pg_current_wal_flush_lsn())").decode().strip()
    require(SEGMENT.fullmatch(segment), "Invalid WAL file name")
    db.sql("SELECT pg_switch_wal()")
    deadline = time.monotonic() + 35
    while time.monotonic() < deadline:
        status = json.loads(
            db.sql(f"""
            SELECT json_build_object('archived_count', archived_count,
                'last_archived_wal', last_archived_wal, 'failed_count', failed_count,
                'present', (pg_stat_file('{ARCHIVE}/{segment}', true)).size)
            FROM pg_stat_archiver
        """)
        )
        require(not status["failed_count"], "WAL archiver reported failures")
        if status["present"] and status["last_archived_wal"] == segment:
            return status
        time.sleep(0.4)
    raise TimeoutError("Marker WAL did not arrive in the archive")


def clone_sql(statement):
    return db.pg(
        "psql",
        "-h",
        ROOT,
        "-p",
        PORT,
        *db.USER,
        "-d",
        db.PRIMARY,
        "-XAtq",
        "-v",
        "ON_ERROR_STOP=1",
        "-c",
        statement,
    )


def start_replay(target):
    when = timestamp(target).isoformat()
    db.pg("cp", "-a", BASE, COPY)
    # No TCP, replication connection or archiving on the copy. Record only successful
    # archive reads so a healthy server alone cannot be mistaken for WAL replay.
    options = f"""
listen_addresses = ''
unix_socket_directories = '{ROOT}'
port = {PORT}
shared_buffers = '16MB'
archive_mode = 'off'
track_commit_timestamp = on
hot_standby = on
restore_command = 'cp "{ARCHIVE}/%f" "%p" && echo %f >> {TRACE}'
recovery_target_time = '{when}'
recovery_target_inclusive = on
recovery_target_timeline = 'current'
recovery_target_action = 'pause'
"""
    db.pg(
        "sh",
        "-ec",
        'cat >> "$1/postgresql.auto.conf"; touch "$1/recovery.signal"',
        "configure",
        COPY,
        data=options.encode(),
    )
    db.pg("pg_ctl", "-D", COPY, "-l", ROOT + "/server.log", "-w", "-t", "30", "start")


def stop_replay():
    db.pg("pg_ctl", "-D", COPY, "-w", "-t", "20", "-m", "fast", "stop")


def wait_for_replay(*, paused):
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        state = json.loads(
            clone_sql("""
            SELECT json_build_object(
                'in_recovery', pg_is_in_recovery(),
                'paused', CASE WHEN pg_is_in_recovery()
                    THEN pg_get_wal_replay_pause_state() = 'paused' ELSE false END,
                'replay_lsn', pg_last_wal_replay_lsn(),
                'last_replay_at', pg_last_xact_replay_timestamp(),
                'timeline', (pg_control_checkpoint()).timeline_id,
                'archive_mode', current_setting('archive_mode'),
                'tcp', current_setting('listen_addresses'),
                'data_directory', current_setting('data_directory')
            )
        """)
        )
        require(
            state.pop("data_directory") == COPY
            and state["tcp"] == ""
            and state["archive_mode"] == "off",
            "Unsafe recovery destination",
        )
        if paused:
            require(state["in_recovery"], "Server left recovery before the target pause")
            if state["paused"]:
                return state
        elif not state["in_recovery"]:
            return state
        time.sleep(0.3)
    raise TimeoutError("Recovery copy did not reach the requested state")


def archive_evidence(base, archived, segment_bytes):
    names = list(dict.fromkeys(db.pg("cat", TRACE).decode().splitlines()))
    require(names and all(SEGMENT.fullmatch(name) for name in names), "Invalid restore trace")
    require(
        names[0] == base["start_segment"]
        and archived["last_archived_wal"] in names
        and len(names) > 1,
        "Expected both base and post-backup WAL reads",
    )
    segments = []
    for name in names:
        path = ARCHIVE + "/" + name
        length = int(db.pg("stat", "-c", "%s", path))
        digest = db.pg("sha256sum", path).decode().split()[0]
        require(
            length == segment_bytes and re.fullmatch(r"[0-9a-f]{64}", digest),
            "Incomplete WAL segment",
        )
        segments.append({"name": name, "bytes": length, "sha256": digest})
    return segments


def clone_state():
    return db.parse_state(clone_sql(db.STATE_SQL))


def prove_write(restored):
    result = int(
        clone_sql("""
        INSERT INTO public.releases(service, version, environment, status)
        VALUES ('postgres-drill', 'pitr-copy-write', 'development', 'success') RETURNING id
    """)
    )
    after = clone_state()
    marker, *remaining = after["releases"]
    require(
        marker["version"] == "pitr-copy-write"
        and marker["id"] == result
        and result > restored["releases"][0]["id"]
        and remaining == restored["releases"]
        and after["samples"] == restored["samples"],
        "Write on promoted copy changed recovered records",
    )
    return {"id": result, **db.describe(after)["releases"]}
