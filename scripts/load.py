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


def load(url, users, seconds, output):
    target = urlsplit(url)
    if target.hostname not in {"localhost", "127.0.0.1"} or target.scheme != "http":
        raise ValueError("Use a loopback URL or local port-forward")
    barrier = threading.Barrier(users)

    def worker():
        conn = http.client.HTTPConnection(target.hostname, target.port, timeout=5)
        samples = []
        codes = Counter()
        barrier.wait()
        until = time.monotonic() + seconds
        try:
            while time.monotonic() < until:
                start = time.perf_counter()
                try:
                    conn.request("GET", target.path)
                    response = conn.getresponse()
                    response.read()
                    codes[str(response.status)] += 1
                except (OSError, http.client.HTTPException) as exc:
                    conn.close()
                    codes[type(exc).__name__] += 1
                samples.append((time.perf_counter() - start) * 1000)
        finally:
            conn.close()
        return samples, codes

    started = datetime.now(UTC)
    start = time.monotonic()
    times = []
    statuses = Counter()
    with ThreadPoolExecutor(max_workers=users) as executor:
        for s, c in executor.map(lambda _: worker(), range(users)):
            times.extend(s)
            statuses.update(c)
    elapsed = time.monotonic() - start
    times.sort()
    n = len(times)
    report = dict(
        started_at=started.isoformat(),
        url=url,
        users=users,
        duration_s=round(elapsed, 3),
        requests=n,
        status=statuses,
        errors=n - statuses["200"],
        requests_per_second=round(n / elapsed, 2),
        latency_ms={
            "mean": round(sum(times) / n, 2),
            **{f"p{q}": round(times[math.ceil(q * n / 100) - 1], 2) for q in (50, 95, 99, 100)},
        },
    )
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(output.read_text())
    return report


if __name__ == "__main__":
    from cloud import local_url

    p = argparse.ArgumentParser()
    p.add_argument("--url", default=local_url() + "/api/releases")
    p.add_argument("--users", type=int, choices=range(1, 129), metavar="1..128", default=12)
    p.add_argument("--seconds", type=int, choices=range(1, 901), metavar="1..900", default=30)
    p.add_argument("--output", default="reports/runs/load.json")
    a = p.parse_args()
    raise SystemExit(int(load(a.url, a.users, a.seconds, a.output)["errors"] > 0))
