"""Concurrent reads with a fixed wall-clock window and nearest-rank percentiles."""

import argparse
import http.client
import json
import math
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

KIND_URL = "http://clouddeploy.clouddeploy-development.svc.cluster.local/api/releases"


def latency(times):
    ordered = sorted(times)
    n = len(ordered)
    return {
        "mean": round(sum(ordered) / n, 2),
        **{f"p{q}": round(ordered[math.ceil(q * n / 100) - 1], 2) for q in (50, 95, 99, 100)},
    }


def load(url, users, seconds, output, *, kind_service=False):
    target = urlsplit(url)
    if kind_service:
        if url != KIND_URL:
            raise ValueError("Expected the kind development Service")
    elif target.hostname not in {"localhost", "127.0.0.1"} or target.scheme != "http":
        raise ValueError("Use a loopback URL or local port-forward")
    # A Kubernetes Service selects an endpoint per TCP connection.
    recycle = 10 if kind_service else 0
    start = started = None

    def begin():
        nonlocal start, started
        started = datetime.now(UTC)
        start = time.perf_counter()

    barrier = threading.Barrier(users, action=begin)

    def worker():
        conn = http.client.HTTPConnection(target.hostname, target.port, timeout=5)
        samples = []
        codes = Counter()
        barrier.wait()
        until = start + seconds
        try:
            while (sent := time.perf_counter()) < until:
                try:
                    conn.request("GET", target.path)
                    response = conn.getresponse()
                    response.read()
                    code = str(response.status)
                except (OSError, http.client.HTTPException) as exc:
                    conn.close()
                    code = type(exc).__name__
                elapsed = (time.perf_counter() - sent) * 1000
                codes[code] += 1
                samples.append((int((sent - start) // 10), elapsed, code))
                if recycle and len(samples) % recycle == 0:
                    conn.close()
        finally:
            conn.close()
        return samples, codes

    samples = []
    statuses = Counter()
    with ThreadPoolExecutor(max_workers=users) as executor:
        for s, c in executor.map(lambda _: worker(), range(users)):
            samples.extend(s)
            statuses.update(c)
    elapsed = time.perf_counter() - start
    n = len(samples)
    if not n:
        raise RuntimeError("No load samples collected")
    report = dict(
        started_at=started.isoformat(),
        url=url,
        users=users,
        duration_s=round(elapsed, 3),
        requests=n,
        status=statuses,
        errors=n - statuses["200"],
        requests_per_second=round(n / elapsed, 2),
        latency_ms=latency(t for _, t, _ in samples),
    )
    if kind_service:
        report["requests_per_connection"] = recycle
        report["intervals"] = []
        for index in range(math.ceil(seconds / 10)):
            window = [(ms, code) for bucket, ms, code in samples if bucket == index]
            report["intervals"].append(
                {
                    "start_s": index * 10,
                    "requests": len(window),
                    "errors": sum(code != "200" for _, code in window),
                    "latency_ms": latency(t for t, _ in window) if window else None,
                }
            )
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(output.read_text())
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    targets = p.add_mutually_exclusive_group()
    targets.add_argument("--url")
    targets.add_argument("--kind-service", action="store_true")
    p.add_argument("--users", type=int, choices=range(1, 129), metavar="1..128", default=12)
    p.add_argument("--seconds", type=int, choices=range(1, 901), metavar="1..900", default=30)
    p.add_argument("--output", default="reports/runs/load.json")
    a = p.parse_args()
    if a.kind_service:
        result = load(KIND_URL, a.users, a.seconds, a.output, kind_service=True)
    else:
        if not a.url:
            from cloud import local_url

            a.url = local_url() + "/api/releases"
        result = load(a.url, a.users, a.seconds, a.output)
    raise SystemExit(int(result["errors"] > 0))
