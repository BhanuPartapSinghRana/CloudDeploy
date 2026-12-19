"""Purge the dedicated local demo and locally generated credentials. Does not touch AWS."""

import argparse
import os
import sys

from cloud import ROOT
from deploy import read, run

p = argparse.ArgumentParser()
p.add_argument("--confirm", required=True, choices=["clouddeploy"])
p.parse_args()
os.environ["KUBECONFIG"] = str(ROOT / ".local/kubeconfig")
if (ROOT / ".local/kubeconfig").exists() and "clouddeploy" in read(
    "kind", "get", "clusters"
).splitlines():
    run(sys.executable, "scripts/kind_demo.py", "delete")
if (ROOT / ".env").exists():
    run(sys.executable, "scripts/cloud.py", "purge")
tags = read(
    "docker", "image", "ls", "--format", "{{.Repository}}:{{.Tag}}", "clouddeploy"
).splitlines()
for tag in tags:
    if tag == "clouddeploy:local" or tag.startswith("clouddeploy:demo-"):
        run("docker", "image", "rm", tag)
for path in (ROOT / ".local/kubeconfig", ROOT / ".local/db-password", ROOT / ".env"):
    path.unlink(missing_ok=True)
print("Removed the local demo, database volumes and generated local credentials.")
