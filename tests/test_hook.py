import time

import pytest

from agent_telemetry import current_run, telemetry_hook, track_run
from agent_telemetry.otlp import endpoint
from tests.conftest import attrs, metrics_by_name


def test_hook_fires_once_after_execution_with_usage(collector):
    with track_run("travel-agent", model="gemini-2.5-flash") as run:
        assert collector.received == []  # nothing is sent while the agent is running
        run.add_usage(input=1000, output=200)
        run.add_usage(input=500, output=100, cache_read=3000)
        run.add_tool_call("search_flights")
        run.add_tool_call("book", ok=False)

    assert len(collector.received) == 1
    req = collector.received[0]
    assert req["path"] == "/v1/metrics"
    m = metrics_by_name(req["body"])

    runs = m["agent.runs"]["sum"]
    assert runs["aggregationTemporality"] == 1 and runs["isMonotonic"]
    assert attrs(runs["dataPoints"][0]) == {
        "agent.name": "travel-agent", "model": "gemini-2.5-flash", "source": "python", "status": "success"}

    tokens = {attrs(p)["type"]: int(p["asInt"]) for p in m["agent.tokens"]["sum"]["dataPoints"]}
    assert tokens == {"input": 1500, "output": 300, "cache_read": 3000}  # zero cache_write is skipped

    assert int(m["agent.llm_calls"]["sum"]["dataPoints"][0]["asInt"]) == 2
    tools = {(attrs(p)["tool"], attrs(p)["status"]): int(p["asInt"]) for p in m["agent.tool_calls"]["sum"]["dataPoints"]}
    assert tools == {("search_flights", "success"): 1, ("book", "error"): 1}


def test_cost_uses_pricing_table(collector):
    with track_run("a", model="mock-model") as run:  # 1.0 in / 4.0 out per 1M
        run.add_usage(input=1_000_000, output=500_000)
    cost = metrics_by_name(collector.received[0]["body"])["agent.cost_usd"]["sum"]["dataPoints"][0]
    assert cost["asDouble"] == pytest.approx(3.0)


def test_unknown_model_sends_no_cost(collector):
    with track_run("a", model="some-new-model") as run:
        run.add_usage(input=10, output=10)
    assert "agent.cost_usd" not in metrics_by_name(collector.received[0]["body"])


def test_duration_histogram(collector):
    with track_run("a"):
        time.sleep(0.05)
    h = metrics_by_name(collector.received[0]["body"])["agent.run.duration"]
    assert h["unit"] == "s" and h["histogram"]["aggregationTemporality"] == 1
    point = h["histogram"]["dataPoints"][0]
    assert point["count"] == "1" and 0.05 <= point["sum"] < 1
    assert point["bucketCounts"][0] == "1"  # <= 0.1s bucket
    assert len(point["bucketCounts"]) == len(point["explicitBounds"]) + 1


def test_failed_run_is_reported_and_exception_propagates(collector):
    with pytest.raises(ZeroDivisionError):
        with track_run("a"):
            1 / 0
    point = metrics_by_name(collector.received[0]["body"])["agent.runs"]["sum"]["dataPoints"][0]
    assert attrs(point)["status"] == "error"
    assert attrs(point)["error.type"] == "ZeroDivisionError"


def test_decorator_and_current_run(collector):
    @telemetry_hook(agent="faq", model="mock-model", env="test")
    def answer():
        current_run().add_usage(input=10, output=5)
        return "ok"

    assert answer() == "ok"
    point = metrics_by_name(collector.received[0]["body"])["agent.runs"]["sum"]["dataPoints"][0]
    assert attrs(point)["env"] == "test"


def test_current_run_outside_hook_raises():
    with pytest.raises(RuntimeError):
        current_run()


def test_collector_down_never_breaks_agent(monkeypatch):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:1")  # nothing listens
    monkeypatch.setenv("AGENT_TELEMETRY_TIMEOUT", "0.5")
    with track_run("a") as run:
        run.add_usage(input=1)
    assert run.emit() is False  # reported as failure, but no exception


def test_collector_5xx_is_handled(collector):
    collector.status = 503
    with track_run("a") as run:
        pass
    assert run.emit() is False


def test_headers_env_is_forwarded(collector, monkeypatch):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", "dd-api-key=secret, x-team=qa")
    with track_run("a"):
        pass
    headers = {k.lower(): v for k, v in collector.received[0]["headers"].items()}
    assert headers["dd-api-key"] == "secret" and headers["x-team"] == "qa"


def test_disabled_sends_nothing(collector, monkeypatch):
    monkeypatch.setenv("AGENT_TELEMETRY_DISABLED", "1")
    with track_run("a"):
        pass
    assert collector.received == []


@pytest.mark.parametrize("value,expected", [
    ("http://c:4318", "http://c:4318/v1/metrics"),
    ("http://c:4318/", "http://c:4318/v1/metrics"),
    ("http://c:4318/v1/metrics", "http://c:4318/v1/metrics"),
])
def test_endpoint_normalisation(monkeypatch, value, expected):
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_METRICS_ENDPOINT", raising=False)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", value)
    assert endpoint() == expected
