"""Minimal OTLP/HTTP (JSON) metrics emitter, standard library only.

A hook runs after every agent execution, often as a short-lived process, so it
must be fast, dependency-free and must never break the agent: every network or
encoding error is swallowed and reported on stderr only in debug mode.

Spec: https://opentelemetry.io/docs/specs/otlp/#otlphttp
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any

DELTA = 1  # AggregationTemporality.DELTA
SCOPE = {"name": "agent-telemetry-hook", "version": "0.1.0"}

# Seconds. Covers a fast single LLM call up to a long agentic run.
DEFAULT_DURATION_BOUNDS = [0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60, 120, 300, 600, 1800]


def _kv(attrs: dict[str, Any]) -> list[dict]:
    out = []
    for key, value in attrs.items():
        if value is None:
            continue
        if isinstance(value, bool):
            v = {"boolValue": value}
        elif isinstance(value, int):
            v = {"intValue": str(value)}
        elif isinstance(value, float):
            v = {"doubleValue": value}
        else:
            v = {"stringValue": str(value)}
        out.append({"key": key, "value": v})
    return out


@dataclass
class MetricBatch:
    """Collects delta data points and serialises them as one OTLP request."""

    resource: dict[str, Any]
    start_ns: int
    end_ns: int
    _metrics: dict[str, dict] = field(default_factory=dict)

    def _point(self, attrs: dict[str, Any]) -> dict:
        return {
            "attributes": _kv(attrs),
            "startTimeUnixNano": str(self.start_ns),
            "timeUnixNano": str(self.end_ns),
        }

    def counter(self, name: str, value: float, attrs: dict[str, Any], unit: str = "") -> None:
        if not value:
            return  # zero deltas only add noise
        metric = self._metrics.setdefault(
            name,
            {"name": name, "unit": unit,
             "sum": {"aggregationTemporality": DELTA, "isMonotonic": True, "dataPoints": []}},
        )
        point = self._point(attrs)
        if isinstance(value, int):
            point["asInt"] = str(value)
        else:
            point["asDouble"] = float(value)
        metric["sum"]["dataPoints"].append(point)

    def histogram(self, name: str, value: float, attrs: dict[str, Any], unit: str = "",
                  bounds: list[float] | None = None) -> None:
        bounds = bounds or DEFAULT_DURATION_BOUNDS
        buckets = [0] * (len(bounds) + 1)
        idx = next((i for i, b in enumerate(bounds) if value <= b), len(bounds))
        buckets[idx] = 1
        metric = self._metrics.setdefault(
            name,
            {"name": name, "unit": unit,
             "histogram": {"aggregationTemporality": DELTA, "dataPoints": []}},
        )
        point = self._point(attrs)
        point.update({
            "count": "1",
            "sum": float(value),
            "min": float(value),
            "max": float(value),
            "bucketCounts": [str(c) for c in buckets],
            "explicitBounds": [float(b) for b in bounds],
        })
        metric["histogram"]["dataPoints"].append(point)

    def to_otlp(self) -> dict:
        return {
            "resourceMetrics": [{
                "resource": {"attributes": _kv(self.resource)},
                "scopeMetrics": [{"scope": SCOPE, "metrics": list(self._metrics.values())}],
            }]
        }

    def __len__(self) -> int:
        return len(self._metrics)


def endpoint() -> str:
    base = (os.environ.get("OTEL_EXPORTER_OTLP_METRICS_ENDPOINT")
            or os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4318"))
    base = base.rstrip("/")
    return base if base.endswith("/v1/metrics") else base + "/v1/metrics"


def _headers() -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    # Standard OTel env format: "key1=value1,key2=value2" (e.g. an API key for a SaaS backend)
    raw = os.environ.get("OTEL_EXPORTER_OTLP_HEADERS", "")
    for pair in filter(None, (p.strip() for p in raw.split(","))):
        if "=" in pair:
            k, v = pair.split("=", 1)
            headers[k.strip()] = v.strip()
    return headers


def debug(msg: str) -> None:
    if os.environ.get("AGENT_TELEMETRY_DEBUG"):
        print(f"[agent-telemetry] {msg}", file=sys.stderr)


def send(batch: MetricBatch, timeout: float | None = None) -> bool:
    """POST the batch. Returns True on 2xx, False on any failure (never raises)."""
    if not len(batch):
        return True
    if os.environ.get("AGENT_TELEMETRY_DISABLED"):
        return True
    payload = json.dumps(batch.to_otlp()).encode()
    if os.environ.get("AGENT_TELEMETRY_DRY_RUN"):
        print(json.dumps(batch.to_otlp(), indent=2))
        return True
    timeout = timeout if timeout is not None else float(os.environ.get("AGENT_TELEMETRY_TIMEOUT", "2"))
    req = urllib.request.Request(endpoint(), data=payload, headers=_headers(), method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ok = 200 <= resp.status < 300
            debug(f"POST {endpoint()} -> {resp.status}")
            return ok
    except (urllib.error.URLError, OSError, ValueError) as exc:
        debug(f"export failed: {exc}")
        return False


def now_ns() -> int:
    return time.time_ns()
