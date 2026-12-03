import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from agent_telemetry import pricing


class _Collector(BaseHTTPRequestHandler):
    received: list = []
    status = 200

    def do_POST(self):  # noqa: N802
        body = self.rfile.read(int(self.headers["Content-Length"]))
        type(self).received.append({"path": self.path, "headers": dict(self.headers), "body": json.loads(body)})
        self.send_response(type(self).status)
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture
def collector(monkeypatch, tmp_path):
    """A fake OTLP/HTTP collector on a random port; yields the list of received requests."""
    handler = type("Handler", (_Collector,), {"received": [], "status": 200})
    server = HTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("AGENT_TELEMETRY_STATE_DIR", str(tmp_path / "state"))
    for var in ("AGENT_TELEMETRY_DISABLED", "AGENT_TELEMETRY_DRY_RUN", "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT"):
        monkeypatch.delenv(var, raising=False)
    pricing._table.cache_clear()
    handler.server_obj = server
    yield handler
    server.shutdown()


def metrics_by_name(request_body):
    scope = request_body["resourceMetrics"][0]["scopeMetrics"][0]
    out = {}
    for m in scope["metrics"]:
        out[m["name"]] = m
    return out


def attrs(point):
    return {a["key"]: next(iter(a["value"].values())) for a in point["attributes"]}
