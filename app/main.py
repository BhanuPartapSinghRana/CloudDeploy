import asyncio
import logging
import os
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from psycopg_pool import PoolTimeout
from pydantic import BaseModel, ConfigDict, Field

from .storage import Journal

WEB = Path(__file__).with_name("web")
REQUESTS = Counter(
    "clouddeploy_http_requests", "Completed API calls", ["route", "method", "status"]
)
LATENCY = Histogram(
    "clouddeploy_request_duration_seconds",
    "API response time",
    ["route"],
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5),
)
bearer = HTTPBearer(auto_error=False)


class Release(BaseModel):
    model_config = ConfigDict(extra="forbid")
    service: str = Field(pattern=r"^[a-z][a-z0-9-]{0,62}$")
    version: str = Field(pattern=r"^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}$")
    status: Literal["success", "failed", "rolled_back"]
    duration_ms: int | None = Field(None, ge=0, le=2147483647)


def authorize(request: Request, credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
    if not credentials or not secrets.compare_digest(
        credentials.credentials.encode(), request.app.state.token.encode()
    ):
        raise HTTPException(401, "Invalid release token", headers={"WWW-Authenticate": "Bearer"})


async def flush():
    # Only the event loop mutates these counters. New calls accrue during I/O.
    sample = app.state.sample
    if not sample[0]:
        return
    app.state.sample = [0, 0, 0.0]
    try:
        await asyncio.to_thread(app.state.db.flush, tuple(sample))
    except (psycopg.Error, PoolTimeout):
        logging.warning("Database unavailable, dropping dashboard sample")


async def collect():
    while True:
        await asyncio.sleep(5)
        await flush()


@asynccontextmanager
async def lifespan(app):
    state = app.state
    state.token = os.environ["RELEASE_TOKEN"]
    if len(state.token) < 32:
        raise RuntimeError("RELEASE_TOKEN must have at least 32 characters")
    state.environment = os.getenv("APP_ENV", "development")
    state.version = os.getenv("APP_VERSION", "local")
    state.sample = [0, 0, 0.0]
    state.db = Journal(os.environ["DATABASE_URL"])
    try:
        await asyncio.to_thread(state.db.start)
        task = asyncio.create_task(collect())
        try:
            yield
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await flush()
    finally:
        state.db.pool.close()


app = FastAPI(title="CloudDeploy", lifespan=lifespan, redoc_url=None)
app.mount("/assets", StaticFiles(directory=WEB), name="assets")


@app.exception_handler(PoolTimeout)
@app.exception_handler(psycopg.OperationalError)
async def unavailable(request, exc):
    return JSONResponse({"detail": "Database unavailable"}, status_code=503)


@app.middleware("http")
async def metrics(request: Request, call_next):
    start = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path == "/":
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; object-src 'none'; base-uri 'none'"
            )
        response.headers["Cache-Control"] = "no-store"
        return response
    finally:
        if request.url.path.startswith("/api/"):
            elapsed = time.perf_counter() - start
            route = getattr(request.scope.get("route"), "path", "unmatched")
            method = request.method if request.method in ("GET", "POST") else "other"
            REQUESTS.labels(route, method, str(status)).inc()
            LATENCY.labels(route).observe(elapsed)
            sample = app.state.sample
            sample[0] += 1
            sample[1] += int(status >= 400)
            sample[2] += elapsed


@app.get("/", include_in_schema=False)
async def dashboard():
    return FileResponse(WEB / "index.html")


@app.get("/healthz")
async def live():
    return {"status": "ok", "version": app.state.version}


@app.get("/readyz")
def ready():
    app.state.db.ping()
    return {"status": "ready", "environment": app.state.environment, "version": app.state.version}


@app.get("/metrics", include_in_schema=False)
def prometheus():
    return Response(generate_latest(), headers={"Content-Type": CONTENT_TYPE_LATEST})


@app.get("/api/overview")
def overview(minutes: int = 15):
    if minutes not in (5, 15, 60, 360, 1440):
        raise HTTPException(422, "Unsupported time range")
    return {
        "series": app.state.db.overview(minutes),
        "environment": app.state.environment,
        "version": app.state.version,
    }


@app.get("/api/releases")
def releases(
    limit: int = Query(20, ge=1, le=100), before: int = Query(2**63 - 1, ge=1, le=2**63 - 1)
):
    return app.state.db.history(limit, before)


@app.post("/api/releases", status_code=201, dependencies=[Depends(authorize)])
def record(release: Release):
    return app.state.db.record(release.model_dump(), app.state.environment)
