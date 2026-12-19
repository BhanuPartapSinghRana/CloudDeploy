"""Local lifecycle commands. Run with Python 3.12+ from the repository root."""

import argparse
import json
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def initialize():
    if not Path(".env").exists():
        with open(".env", "x", opener=lambda p, f: os.open(p, f, 0o600)) as f:
            for name in ("POSTGRES_PASSWORD", "RELEASE_TOKEN"):
                f.write(f"{name}={secrets.token_hex(32)}\n")
    return dict(line.split("=", 1) for line in Path(".env").read_text().splitlines() if "=" in line)


def local_url():
    local = initialize() if Path(".env").exists() else {}
    port = int(os.getenv("APP_PORT", local.get("APP_PORT", "8080")))
    return f"http://127.0.0.1:{port}"


def test():
    env = initialize()
    run("docker", "compose", "up", "-d", "--wait", "db")
    dsn = f"postgresql://clouddeploy:{env['POSTGRES_PASSWORD']}@127.0.0.1:{env.get('PG_PORT', 55432)}/clouddeploy"
    run(sys.executable, "-m", "ruff", "check", ".")
    run(sys.executable, "-m", "pytest", "-q", env={**os.environ, "TEST_DATABASE_URL": dsn})


def up():
    env = initialize() | dict(os.environ)
    start = time.monotonic()
    run("docker", "compose", "up", "--build", "--wait", "-d")
    base = local_url()
    with urlopen(base + "/readyz", timeout=5) as response:
        ready = json.load(response)
    if ready["status"] != "ready" or ready["version"] != env.get("APP_VERSION", "local"):
        raise RuntimeError("Compose deployment did not match the requested version")
    data = {
        "service": "clouddeploy",
        "version": ready["version"],
        "status": "success",
        "duration_ms": round(1000 * (time.monotonic() - start)),
    }
    request = Request(
        base + "/api/releases",
        json.dumps(data).encode(),
        {"Content-Type": "application/json", "Authorization": "Bearer " + env["RELEASE_TOKEN"]},
    )
    with urlopen(request, timeout=5) as response:
        print("Verified and recorded release", json.load(response)["id"], "at", base)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["init", "up", "test", "down", "purge"])
    action = parser.parse_args().action
    initialize()
    if action == "up":
        up()
    elif action == "test":
        test()
    elif action in ("down", "purge"):
        flags = ["--volumes", "--rmi", "local"] if action == "purge" else []
        run("docker", "compose", "down", *flags)
