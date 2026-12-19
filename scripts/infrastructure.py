"""Opt-in provisioning and cleanup. No AWS actions on local paths."""

import argparse
import json
import os
import secrets
from pathlib import Path

from deploy import read, run

TF = ["terraform", "-chdir=infra"]
ENVS = ("development", "staging", "production")


def outputs():
    return {k: v["value"] for k, v in json.loads(read(*TF, "output", "-json")).items()}


def connect(config):
    path = Path(".local/eks").resolve()
    path.parent.mkdir(exist_ok=True)
    os.environ["KUBECONFIG"] = str(path)
    run(
        "aws",
        "eks",
        "update-kubeconfig",
        "--name",
        config["cluster"],
        "--region",
        config["region"],
        "--kubeconfig",
        str(path),
        "--alias",
        "clouddeploy-eks",
    )
    if read("kubectl", "config", "current-context") != "clouddeploy-eks":
        raise RuntimeError("Unexpected context")


def resource(kind, name, ns, **attrs):
    version = "rbac.authorization.k8s.io/v1" if kind in ("Role", "RoleBinding") else "v1"
    obj = {
        "apiVersion": version,
        "kind": kind,
        "metadata": {"name": name, "namespace": ns},
        **attrs,
    }
    if kind == "Namespace":
        obj["metadata"].pop("namespace")
    run("kubectl", "apply", "--server-side", "-f", "-", input=json.dumps(obj))


def rbac(ns):
    resource("Namespace", ns, ns)
    groups = {
        "": ["configmaps", "secrets", "services"],
        "apps": ["deployments"],
        "autoscaling": ["horizontalpodautoscalers"],
        "networking.k8s.io": ["ingresses"],
        "policy": ["poddisruptionbudgets"],
        "monitoring.coreos.com": ["servicemonitors"],
    }
    rules = [
        {
            "apiGroups": [g],
            "resources": resources,
            "verbs": ["get", "list", "watch", "create", "update", "patch", "delete"],
        }
        for g, resources in groups.items()
    ]
    rules.extend(
        [
            {
                "apiGroups": [""],
                "resources": ["pods", "events", "endpoints"],
                "verbs": ["get", "list", "watch"],
            },
            {
                "apiGroups": ["apps"],
                "resources": ["replicasets"],
                "verbs": ["get", "list", "watch"],
            },
            {"apiGroups": [""], "resources": ["pods/portforward"], "verbs": ["get", "create"]},
        ]
    )
    resource("Role", "delivery", ns, rules=rules)
    group = "rbac.authorization.k8s.io"
    resource(
        "RoleBinding",
        "delivery",
        ns,
        roleRef={"apiGroup": group, "kind": "Role", "name": "delivery"},
        subjects=[{"kind": "Group", "name": ns + "-deployers", "apiGroup": group}],
    )


def bootstrap(config):
    # Admin credentials live only in a short-lived secret in an operator-owned namespace.
    admin = "clouddeploy-bootstrap"
    resource("Namespace", admin, admin)
    master = json.loads(
        read(
            "aws",
            "secretsmanager",
            "get-secret-value",
            "--region",
            config["region"],
            "--secret-id",
            config["db_secret_arn"],
            "--query",
            "SecretString",
            "--output",
            "text",
        )
    )
    k = ["kubectl", "-n", admin]
    name = "pg-" + secrets.token_hex(5)
    resource("Secret", name, admin, stringData={"PGPASSWORD": master["password"]})
    try:
        resource(
            "Pod",
            name,
            admin,
            spec={
                "automountServiceAccountToken": False,
                "restartPolicy": "Never",
                "activeDeadlineSeconds": 300,
                "securityContext": {
                    "runAsUser": 70,
                    "runAsNonRoot": True,
                    "seccompProfile": {"type": "RuntimeDefault"},
                },
                "containers": [
                    {
                        "name": "sql",
                        "image": "postgres:16-alpine",
                        "command": ["sleep", "300"],
                        "securityContext": {
                            "allowPrivilegeEscalation": False,
                            "capabilities": {"drop": ["ALL"]},
                        },
                        "envFrom": [{"secretRef": {"name": name}}],
                        "env": [
                            {"name": "PGHOST", "value": config["db_host"]},
                            {"name": "PGUSER", "value": master["username"]},
                            {"name": "PGSSLMODE", "value": "require"},
                            {"name": "PGCONNECT_TIMEOUT", "value": "8"},
                        ],
                    }
                ],
            },
        )
        run(*k, "wait", "--for=condition=Ready", "pod/" + name, "--timeout=150s")
        for env in ENVS:
            ns = "clouddeploy-" + env
            rbac(ns)
            if read(
                "kubectl",
                "-n",
                ns,
                "get",
                "secret",
                "clouddeploy-runtime",
                "--ignore-not-found",
                "-o",
                "name",
            ):
                continue
            # Identifiers come only from ENVS. Password is hex, sent over stdin.
            user = "cd_" + env
            password = secrets.token_hex(32)
            sql = f"""CREATE ROLE {user} LOGIN PASSWORD '{password}';
GRANT {user} TO platform_admin;
CREATE DATABASE {user} OWNER {user};
REVOKE ALL ON DATABASE {user} FROM PUBLIC;
"""
            run(
                *k,
                "exec",
                "-i",
                name,
                "--",
                "psql",
                "-X",
                "-d",
                "postgres",
                "-v",
                "ON_ERROR_STOP=1",
                input=sql,
            )
            resource(
                "Secret",
                "clouddeploy-runtime",
                ns,
                stringData={
                    "DATABASE_URL": f"postgresql://{user}:{password}@{config['db_host']}:5432/{user}?sslmode=require",
                    "RELEASE_TOKEN": secrets.token_hex(32),
                },
            )
    finally:
        run(*k, "delete", "pod/" + name, "secret/" + name, "--ignore-not-found", "--wait=false")


def main():
    p = argparse.ArgumentParser()
    p.add_argument(
        "action", choices=["validate", "plan", "apply", "bootstrap", "cleanup", "destroy"]
    )
    p.add_argument("--confirm-account")
    a = p.parse_args()
    if a.action == "validate":
        run(*TF, "fmt", "-check")
        run(*TF, "init", "-backend=false", "-input=false")
        run(*TF, "validate")
        run(*TF, "test")
        return
    if a.action == "plan":
        run(*TF, "init")
        run(*TF, "plan", "-out=clouddeploy.tfplan")
        return
    account = read("aws", "sts", "get-caller-identity", "--query", "Account", "--output", "text")
    if account != a.confirm_account:
        raise SystemExit("Supply --confirm-account with the target AWS account ID")
    if a.action == "apply":
        run(*TF, "apply", "clouddeploy.tfplan")
    elif a.action == "destroy":
        run(*TF, "destroy")
    else:
        config = outputs()
        if config["repository"].split(".")[0] != account:
            raise SystemExit("AWS account differs from infrastructure state")
        connect(config)
        if a.action == "bootstrap":
            bootstrap(config)
        else:
            for env in ENVS:
                run(
                    "helm",
                    "uninstall",
                    "clouddeploy",
                    "-n",
                    "clouddeploy-" + env,
                    "--ignore-not-found",
                    "--wait",
                )
            run(
                "helm",
                "uninstall",
                "observability",
                "-n",
                "monitoring",
                "--ignore-not-found",
                "--wait",
            )
            run(
                "kubectl",
                "delete",
                "namespace",
                *["clouddeploy-" + e for e in ENVS],
                "clouddeploy-bootstrap",
                "--ignore-not-found",
            )
            # ECR refuses destroy until empty. Delete only these two project repositories' images.
            for repo in ("clouddeploy/api", "clouddeploy/tools"):
                aws = ["aws", "ecr", "--region", config["region"]]
                ids = json.loads(
                    read(*aws, "list-images", "--repository-name", repo, "--output", "json")
                )["imageIds"]
                for i in range(0, len(ids), 100):
                    run(
                        *aws,
                        "batch-delete-image",
                        "--repository-name",
                        repo,
                        "--image-ids",
                        json.dumps(ids[i : i + 100]),
                    )


if __name__ == "__main__":
    main()
