"""Measure a hosted kind run through Prometheus, Grafana and Alertmanager."""

import base64
import json
import math
import os
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request

from scripts import kind_performance
from scripts.deploy import forward, get, read
from scripts.kind_ci import guard_hosted_kind, require
from scripts.monitoring_report import save

NAMESPACE = "monitoring"
ALERT = "CloudDeployCILoad"
APP = 'namespace="clouddeploy-development"'
READS = f'clouddeploy_http_requests_total{{{APP},method="GET",route="/api/releases"}}'
SIGNALS = {
    "up": f'sum(up{{{APP},service="clouddeploy"}})',
    "available": f'sum(kube_deployment_status_replicas_available{{{APP},deployment="clouddeploy"}})',
    "hpa_desired": f'sum(kube_horizontalpodautoscaler_status_desired_replicas{{{APP},horizontalpodautoscaler="clouddeploy"}})',
    "rps": f"sum(rate({READS}[45s]))",
    "errors_per_s": f'sum(rate(clouddeploy_http_requests_total{{{APP},status=~"5.."}}[45s])) or vector(0)',
    "p95_ms": f'histogram_quantile(0.95, sum by (le) (rate(clouddeploy_request_duration_seconds_bucket{{{APP},route="/api/releases",method="GET"}}[45s]))) * 1000',
    "cpu_cores": f'sum(rate(container_cpu_usage_seconds_total{{{APP},container="api"}}[45s]))',
    "memory_mib": f'sum(container_memory_working_set_bytes{{{APP},container="api"}}) / 1048576',
    "node_cpu_series": "count(node_cpu_seconds_total)",
}
# Evaluate the nine scalars at a common instant without nine separate network round trips.
QUERY = " or ".join(
    f'label_replace(({expr}), "signal", "{key}", "", "")' for key, expr in SIGNALS.items()
)


def now():
    return datetime.now(UTC).isoformat()


def grafana_auth():
    secret = json.loads(
        read("kubectl", "-n", NAMESPACE, "get", "secret", "grafana-login", "-o", "json")
    )
    credentials = b":".join(
        base64.b64decode(secret["data"][field]) for field in ("admin-user", "admin-password")
    )
    return {"Authorization": "Basic " + base64.b64encode(credentials).decode()}


def query(base, expression, headers=None):
    req = Request(base + "/api/v1/query?" + urlencode({"query": expression}), headers=headers or {})
    response = get(req, timeout=10)
    require(response["status"] == "success", "PromQL query failed")
    return response["data"]["result"]


def finite(value):
    number = float(value)
    return round(number, 6) if math.isfinite(number) else None


def snapshot(prom, am):
    at = now()
    rows = query(prom, QUERY)
    metrics = {row["metric"]["signal"]: finite(row["value"][1]) for row in rows}
    groups = get(prom + "/api/v1/rules?type=alert")["data"]["groups"]
    rules = {
        rule["name"]: rule
        for group in groups
        if group["name"] in ("clouddeploy", "clouddeploy-ci")
        for rule in group["rules"]
    }
    active = any(
        a["labels"].get("alertname") == ALERT and a["status"]["state"] == "active"
        for a in get(am + "/api/v2/alerts")
    )
    return {
        "at": at,
        **{key: metrics.get(key) for key in SIGNALS},
        "rule_state": rules.get(ALERT, {}).get("state"),
        "alertmanager_active": active,
        "rule_health": {key: rule["health"] for key, rule in rules.items()},
        "other_firing": [
            key for key, rule in rules.items() if key != ALERT and rule["state"] == "firing"
        ],
    }


def dashboard(grafana, auth):
    url = grafana + "/api/dashboards/uid/clouddeploy"
    dash = get(Request(url, headers=auth))["dashboard"]
    expected = json.loads(Path("monitoring/dashboard.json").read_text(encoding="utf-8"))
    panels = {p["id"]: p for p in dash["panels"]}
    require(
        dash["uid"] == expected["uid"] and len(panels) == 6, "Expected the CloudDeploy dashboard"
    )
    for p in expected["panels"]:
        live = panels[p["id"]]
        require(
            live["datasource"]["uid"] == "prometheus"
            and live["targets"][0]["expr"] == p["targets"][0]["expr"],
            "Dashboard query or data source mismatch",
        )
    return list(panels.values())


def check_panels(grafana, auth, panels):
    proxy = grafana + "/api/datasources/proxy/uid/prometheus"
    verified = []
    for panel in panels:
        rows = query(proxy, panel["targets"][0]["expr"], auth)
        values = [finite(row["value"][1]) for row in rows]
        if not values or None in values or (panel["id"] != 2 and max(values) <= 0):
            return []
        verified.append({"title": panel["title"], "series": len(values), "values": values})
    return verified


def connect(stack, report, auth):
    deadline = time.monotonic() + 180
    while True:
        try:
            with ExitStack() as attempt:
                prom, am, grafana = [
                    attempt.enter_context(forward(NAMESPACE, "svc/" + service, port))
                    for service, port in [
                        ("observability-kube-prometh-prometheus", 9090),
                        ("observability-kube-prometh-alertmanager", 9093),
                        ("observability-grafana", 80),
                    ]
                ]
                health = get(grafana + "/api/health")
                require(health["database"] == "ok", "Grafana database unavailable")
                report["versions"] = {
                    "grafana": health["version"],
                    "prometheus": get(prom + "/api/v1/status/buildinfo")["data"]["version"],
                    "alertmanager": get(am + "/api/v2/status")["versionInfo"]["version"],
                }
                panels = dashboard(grafana, auth)
                baseline = snapshot(prom, am)
                require(
                    baseline["rule_state"] == "inactive"
                    and len(baseline["rule_health"]) == 6
                    and set(baseline["rule_health"].values()) == {"ok"}
                    and (baseline["up"] or 0) >= 2
                    and (baseline["node_cpu_series"] or 0) > 0
                    and get(prom + "/api/v1/alertmanagers")["data"]["activeAlertmanagers"],
                    "Waiting for scrape targets, rules and Alertmanager discovery",
                )
                report["baseline"] = baseline
                stack.enter_context(attempt.pop_all())
                return prom, am, grafana, panels
        except (OSError, RuntimeError, TimeoutError) as exc:
            if time.monotonic() >= deadline:
                raise
            print("Monitoring startup", str(exc)[:160], flush=True)
            time.sleep(6)


def deliveries():
    logs = read("kubectl", "-n", NAMESPACE, "logs", "ci-alert-receiver")
    return [json.loads(line) for line in logs.splitlines() if line.startswith("{")]


def verify(report):
    start = datetime.fromisoformat(report["load"]["started_at"])
    end = start + timedelta(seconds=report["load"]["duration_s"])
    samples = [s for s in report["samples"] if start <= datetime.fromisoformat(s["at"]) <= end]
    require(len(samples) >= 5, "Insufficient monitoring samples during load")
    require(
        all(
            s["rule_health"] == report["baseline"]["rule_health"] and not s["other_firing"]
            for s in samples
        ),
        "Missing, unhealthy or unexpectedly firing service rules",
    )
    require(
        any(
            s["rule_state"] == "firing" and s["alertmanager_active"] and (s["rps"] or 0) > 10
            for s in samples
        ),
        "No matching Prometheus and Alertmanager firing state under load",
    )
    require(
        any(
            (s["up"] or 0) > 2 and (s["available"] or 0) > 2 and (s["hpa_desired"] or 0) > 2
            for s in samples
        ),
        "Prometheus did not see newly available scrape targets and HPA scaling",
    )
    for key in ("p95_ms", "cpu_cores", "memory_mib", "node_cpu_series"):
        require(any((s[key] or 0) > 0 for s in samples), f"Missing {key} under load")
    require(all(s["errors_per_s"] == 0 for s in samples), "Server errors or missing error series")
    require(
        len(report.get("panels", [])) == 6
        and start <= datetime.fromisoformat(report["panels_at"]) <= end,
        "Missing live Grafana panel results during load",
    )
    receipts = report["deliveries"]
    require(
        any(
            a["status"] == "firing"
            and start <= datetime.fromisoformat(a["at"]) <= end
            and b["status"] == "resolved"
            and datetime.fromisoformat(b["at"]) >= end
            and a["fingerprint"] == b["fingerprint"]
            and a["starts_at"] == b["starts_at"]
            for a in receipts
            for b in receipts
        ),
        "Missing matched firing and resolved webhook receipts",
    )
    last = report["samples"][-1]
    require(
        last["rule_state"] == "inactive" and not last["alertmanager_active"], "Alert did not clear"
    )


def observe(report):
    auth = grafana_auth()
    with ExitStack() as stack:
        prom, am, grafana, panels = connect(stack, report, auth)
        # Both the HPA and the monitoring observer cover the same load pod.
        with ThreadPoolExecutor(max_workers=1) as pool:
            task = pool.submit(kind_performance.main)
            finish = None
            while True:
                sample = snapshot(prom, am)
                report["samples"].append(sample)
                print(
                    "Monitoring",
                    sample["at"],
                    sample["rps"],
                    sample["rule_state"],
                    sample["alertmanager_active"],
                    flush=True,
                )
                if sample["rule_state"] == "firing" and not report.get("panels"):
                    report["panels"] = check_panels(grafana, auth, panels)
                    report["panels_at"] = now()
                if task.done():
                    task.result()
                    finish = finish or time.monotonic() + 65
                    report["deliveries"] = deliveries()
                    resolved = any(e["status"] == "resolved" for e in report["deliveries"])
                    if (
                        resolved
                        and sample["rule_state"] == "inactive"
                        and not sample["alertmanager_active"]
                    ) or time.monotonic() >= finish:
                        break
                time.sleep(5)
    perf = json.loads((kind_performance.OUTPUT / "performance.json").read_text())
    require(perf["passed"] and perf["sha"] == report["sha"], "Unverified workload")
    report["load"] = {
        k: perf["load"][k] for k in ("started_at", "duration_s", "requests", "users", "errors")
    }
    verify(report)


def main():
    guard_hosted_kind()
    report = {"sha": os.environ["GITHUB_SHA"], "passed": False, "samples": [], "queries": SIGNALS}
    try:
        observe(report)
        report["passed"] = True
    finally:
        save(report)


if __name__ == "__main__":
    main()
