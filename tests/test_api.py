import json
import os
import re
import secrets

import psycopg
import pytest
from fastapi.testclient import TestClient
from prometheus_client.parser import text_string_to_metric_families
from psycopg.conninfo import make_conninfo
from pydantic import ValidationError

from app.main import Release, app
from scripts import postgres_data
from scripts.kind_monitoring import SIGNALS

ENTRY = {"service": "clouddeploy", "version": "v1.2.3", "status": "success", "duration_ms": 6000}


@pytest.mark.parametrize(
    "change",
    [
        {"service": "<img>"},
        {"version": "x/y"},
        {"status": "maybe"},
        {"duration_ms": -1},
        {"service": ""},
        {"environment": "override"},
    ],
)
def test_release_validation(change):
    with pytest.raises(ValidationError):
        Release(**(ENTRY | change))


def test_valid_release():
    assert Release(**ENTRY).model_dump() == ENTRY


@pytest.fixture()
def client(monkeypatch):
    dsn = os.getenv("TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("Set TEST_DATABASE_URL for PostgreSQL integration")
    # Isolate each test even if the developer is using the same Postgres instance.
    schema = "test_" + secrets.token_hex(12)
    token = secrets.token_urlsafe(36)
    monkeypatch.setenv("RELEASE_TOKEN", token)
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv(
        "DATABASE_URL",
        make_conninfo(dsn, options=f"-c search_path={schema} -c statement_timeout=5000"),
    )
    with psycopg.connect(dsn, autocommit=True) as db:
        db.execute(f"CREATE SCHEMA {schema}")
        try:
            with TestClient(app) as c:
                yield c, {"Authorization": f"Bearer {token}"}
        finally:
            db.execute(f"DROP SCHEMA {schema} CASCADE")


@pytest.mark.integration
def test_journal(client):
    c, auth = client
    assert c.get("/api/releases").json() == []
    assert c.post("/api/releases", json=ENTRY).status_code == 401
    assert (
        c.post("/api/releases", json=ENTRY, headers={"Authorization": "Bearer invalid"}).status_code
        == 401
    )
    assert c.post("/api/releases", json=ENTRY | {"status": "bad"}, headers=auth).status_code == 422
    for status in ("success", "rolled_back"):
        res = c.post("/api/releases", json=ENTRY | {"status": status}, headers=auth)
        assert res.status_code == 201
        assert res.json()["environment"] == "test"
    page = c.get("/api/releases?limit=1").json()
    assert page[0]["status"] == "rolled_back"
    assert c.get("/api/releases", params={"before": page[0]["id"]}).json()[0]["status"] == "success"
    assert c.get("/api/releases?limit=200").status_code == 422
    app.state.db.flush((10, 1, 0.5))
    for minutes in [5, 15, 60, 360, 1440]:
        series = c.get(f"/api/overview?minutes={minutes}").json()["series"]
        assert len(series) == 60
        assert sum(p["requests"] for p in series) >= 10
        assert sum(p["releases"] for p in series) == 2
    assert c.get("/api/overview?minutes=7").status_code == 422


@pytest.mark.integration
def test_sql_and_http_journal_integrity(client, monkeypatch):
    c, auth = client
    for status in ("success", "rolled_back"):
        assert (
            c.post("/api/releases", json=ENTRY | {"status": status}, headers=auth).status_code
            == 201
        )

    with psycopg.connect(os.environ["DATABASE_URL"]) as db:

        def query(*args):
            assert args[-1] == postgres_data.SQL
            return json.dumps(db.execute(args[-1]).fetchone()[0])

        monkeypatch.setattr(postgres_data, "read", query)
        monkeypatch.setattr(postgres_data, "get", lambda path: c.get(path).json())
        rows, info = postgres_data.snapshot("")
        assert info["count"] == 2 and rows[0]["status"] == "rolled_back"
        assert info["database_id"] and info["started_at"]
        # Same row count, different field on an older row, visible only to SQL.
        db.execute("UPDATE releases SET duration_ms=99 WHERE id=%s", (rows[-1]["id"],))
        with pytest.raises(RuntimeError, match="journals differ"):
            postgres_data.snapshot("")


@pytest.mark.integration
def test_monitoring_selectors_match_exported_release_metrics(client):
    c, _ = client
    assert c.get("/api/releases").status_code == 200
    metrics = c.get("/metrics").text
    samples = [
        sample for family in text_string_to_metric_families(metrics) for sample in family.samples
    ]
    for name in ("rps", "p95_ms"):
        metric, filters = re.search(r"(clouddeploy_\w+)\{([^}]+)\}", SIGNALS[name]).groups()
        labels = dict(re.findall(r'(\w+)="([^"]*)"', filters))
        # The ServiceMonitor adds the namespace during discovery.
        assert labels.pop("namespace") == "clouddeploy-development"
        assert labels["route"] == "/api/releases"
        assert any(
            sample.name == metric and labels.items() <= sample.labels.items() and sample.value > 0
            for sample in samples
        ), f"No exported series matches {name}"


@pytest.mark.integration
def test_health_and_metrics(client, monkeypatch):
    c, _ = client
    assert c.get("/readyz").json()["status"] == "ready"
    assert c.get("/").status_code == 200
    assert c.get("/api/releases").status_code == 200
    metrics = c.get("/metrics").text
    assert "clouddeploy_http_requests_total" in metrics
    assert "clouddeploy_request_duration_seconds_bucket" in metrics

    def offline():
        raise psycopg.OperationalError()

    monkeypatch.setattr(app.state.db, "ping", offline)
    assert c.get("/readyz").status_code == 503
    assert c.get("/healthz").status_code == 200
