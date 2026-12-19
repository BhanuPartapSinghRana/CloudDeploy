"""Receive the CI-only Alertmanager webhook. Emit just the delivery evidence."""

import json
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer

CI_ALERTS = {
    "CloudDeployCILoad",
    "CloudDeployCIPodLoss",
    "CloudDeployCIPostgresPodLoss",
    "CloudDeployCIPostgresRestart",
    "CloudDeployCIProcessRestart",
}


def receipts(payload):
    if payload.get("receiver") != "ci":
        return []
    return [
        {
            "at": datetime.now(UTC).isoformat(),
            "alert": alert["labels"]["alertname"],
            "pod": alert["labels"].get("pod"),
            "status": alert["status"],
            "fingerprint": alert["fingerprint"],
            "starts_at": alert["startsAt"],
        }
        for alert in payload["alerts"]
        if alert["labels"].get("alertname") in CI_ALERTS
        and alert["labels"].get("scope") == "kind-ci"
        and alert.get("status") in ("firing", "resolved")
    ]


class Receiver(BaseHTTPRequestHandler):
    def do_POST(self):
        try:
            size = int(self.headers.get("Content-Length", 0))
            if self.path != "/alerts" or not 0 < size <= 65536:
                raise ValueError
            events = receipts(json.loads(self.rfile.read(size)))
            if not events:
                raise ValueError
        except (AttributeError, KeyError, ValueError, TypeError):
            self.send_error(400)
            return
        for event in events:
            print(json.dumps(event), flush=True)
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 8080), Receiver).serve_forever()
