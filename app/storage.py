"""The database belongs to one environment. All queries use bound parameters."""

from pathlib import Path

import psycopg.conninfo
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool


class Journal:
    def __init__(self, dsn: str):
        self.pool = ConnectionPool(
            dsn,
            min_size=1,
            max_size=6,
            timeout=2,
            open=False,
            kwargs={
                "row_factory": dict_row,
                "connect_timeout": 3,
                "options": psycopg.conninfo.conninfo_to_dict(dsn).get(
                    "options", "-c statement_timeout=5000"
                ),
            },
        )

    def start(self):
        self.pool.open(wait=True, timeout=30)
        with self.pool.connection() as db:
            db.execute(Path(__file__).with_name("schema.sql").read_text())

    def ping(self):
        with self.pool.connection(timeout=1) as db:
            db.execute("SELECT 1 FROM releases LIMIT 1")

    def record(self, data, environment):
        with self.pool.connection() as db:
            return db.execute(
                """INSERT INTO releases(service, version, status, duration_ms, environment)
                VALUES (%(service)s,%(version)s,%(status)s,%(duration_ms)s,%(environment)s)
                RETURNING *""",
                dict(data, environment=environment),
            ).fetchone()

    def history(self, limit, before):
        with self.pool.connection() as db:
            return db.execute(
                "SELECT * FROM releases WHERE id < %s ORDER BY id DESC LIMIT %s",
                (before, limit),
            ).fetchall()

    def flush(self, sample):
        with self.pool.connection() as db:
            db.execute(
                """INSERT INTO samples VALUES (floor(extract(epoch FROM now()) / 5)*5, %s,%s,%s)
                ON CONFLICT(bucket) DO UPDATE SET
                requests=samples.requests+excluded.requests,
                failures=samples.failures+excluded.failures,
                elapsed=samples.elapsed+excluded.elapsed""",
                sample,
            )
            db.execute(
                "DELETE FROM samples WHERE bucket < extract(epoch FROM now())::bigint - 90000"
            )

    def overview(self, minutes):
        step = minutes  # 60 intervals in each requested window
        with self.pool.connection() as db:
            series = db.execute(
                """WITH t AS (SELECT floor(extract(epoch FROM now()) / %(s)s)::bigint * %(s)s AS last),
                points AS (SELECT generate_series(last - 59 * %(s)s, last, %(s)s) AS ts FROM t),
                traffic AS (
                    SELECT bucket / %(s)s * %(s)s AS ts, sum(requests)::bigint AS requests,
                    sum(failures)::bigint AS failures, sum(elapsed) AS elapsed
                    FROM samples,t WHERE bucket >= last - 59 * %(s)s GROUP BY 1),
                deploys AS (
                    SELECT floor(extract(epoch FROM created_at) / %(s)s)::bigint * %(s)s AS ts,
                    count(*) AS releases FROM releases,t
                    WHERE created_at >= to_timestamp(last - 59 * %(s)s) GROUP BY 1)
                SELECT ts, coalesce(requests,0) AS requests, coalesce(failures,0) AS failures,
                    coalesce(elapsed,0) AS elapsed, coalesce(releases,0) AS releases
                FROM points LEFT JOIN traffic USING(ts) LEFT JOIN deploys USING(ts) ORDER BY ts""",
                {"s": step},
            ).fetchall()
        return series
