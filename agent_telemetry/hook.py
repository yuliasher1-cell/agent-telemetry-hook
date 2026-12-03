"""The post-execution hook: collect usage while an agent runs, ship it when it ends.

    from agent_telemetry import track_run, telemetry_hook, current_run

    with track_run("travel-agent", model="gemini-2.5-flash") as run:
        reply = llm.generate(...)
        run.add_usage(input=reply.usage.input, output=reply.usage.output)
        run.add_tool_call("search_flights")

    @telemetry_hook(agent="travel-agent", model="gemini-2.5-flash")
    def answer(question):
        ...
        current_run().add_usage(input=812, output=240)

Metrics (OTLP name -> Prometheus name after the collector):
    agent.runs           -> agent_runs_total            {agent_name, model, status}
    agent.tokens         -> agent_tokens_total          {..., type=input|output|cache_read|cache_write}
    agent.cost_usd       -> agent_cost_usd_total
    agent.tool_calls     -> agent_tool_calls_total      {..., tool, status}
    agent.llm_calls      -> agent_llm_calls_total
    agent.run.duration   -> agent_run_duration_seconds  (histogram)
"""
from __future__ import annotations

import contextvars
import functools
import os
import platform
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator
from contextlib import contextmanager

from . import otlp
from .pricing import estimate_cost

TOKEN_TYPES = ("input", "output", "cache_read", "cache_write")

_current: contextvars.ContextVar["RunStats | None"] = contextvars.ContextVar("agent_run", default=None)


@dataclass
class RunStats:
    agent: str
    model: str = "unknown"
    source: str = "python"
    start_ns: int = field(default_factory=otlp.now_ns)
    end_ns: int | None = None
    status: str = "success"
    error_type: str | None = None
    tokens: Counter = field(default_factory=Counter)
    tool_calls: Counter = field(default_factory=Counter)
    tool_errors: Counter = field(default_factory=Counter)
    llm_calls: int = 0
    cost_usd: float | None = None  # set explicitly if the provider reports it
    extra_attrs: dict[str, Any] = field(default_factory=dict)

    # --- recording API used by the agent ---------------------------------
    def add_usage(self, input: int = 0, output: int = 0, cache_read: int = 0,
                  cache_write: int = 0, llm_calls: int = 1) -> None:
        for kind, n in zip(TOKEN_TYPES, (input, output, cache_read, cache_write)):
            self.tokens[kind] += int(n or 0)
        self.llm_calls += llm_calls

    def add_tool_call(self, name: str, ok: bool = True) -> None:
        self.tool_calls[name] += 1
        if not ok:
            self.tool_errors[name] += 1

    def fail(self, error: BaseException | str) -> None:
        self.status = "error"
        self.error_type = error if isinstance(error, str) else type(error).__name__

    # --- derived values ---------------------------------------------------
    @property
    def duration_s(self) -> float:
        end = self.end_ns or otlp.now_ns()
        return max(0.0, (end - self.start_ns) / 1e9)

    def total_cost(self) -> float | None:
        if self.cost_usd is not None:
            return self.cost_usd
        return estimate_cost(self.model, dict(self.tokens))

    def summary(self) -> dict[str, Any]:
        return {
            "agent": self.agent, "model": self.model, "status": self.status,
            "duration_s": round(self.duration_s, 3), "tokens": dict(self.tokens),
            "llm_calls": self.llm_calls, "tool_calls": dict(self.tool_calls),
            "cost_usd": self.total_cost(),
        }

    # --- export -----------------------------------------------------------
    def to_batch(self) -> otlp.MetricBatch:
        end = self.end_ns or otlp.now_ns()
        resource = {
            "service.name": os.environ.get("OTEL_SERVICE_NAME", "agent-telemetry-hook"),
            "host.name": platform.node() or None,
        }
        base = {"agent.name": self.agent, "model": self.model, "source": self.source, **self.extra_attrs}
        batch = otlp.MetricBatch(resource=resource, start_ns=self.start_ns, end_ns=end)

        run_attrs = {**base, "status": self.status, "error.type": self.error_type}
        batch.counter("agent.runs", 1, run_attrs)
        batch.histogram("agent.run.duration", self.duration_s, {**base, "status": self.status}, unit="s")
        batch.counter("agent.llm_calls", self.llm_calls, base)
        for kind in TOKEN_TYPES:
            batch.counter("agent.tokens", self.tokens.get(kind, 0), {**base, "type": kind})
        cost = self.total_cost()
        if cost:
            batch.counter("agent.cost_usd", float(cost), base)
        for tool, n in self.tool_calls.items():
            errors = self.tool_errors.get(tool, 0)
            batch.counter("agent.tool_calls", n - errors, {**base, "tool": tool, "status": "success"})
            batch.counter("agent.tool_calls", errors, {**base, "tool": tool, "status": "error"})
        return batch

    def emit(self) -> bool:
        if self.end_ns is None:
            self.end_ns = otlp.now_ns()
        ok = otlp.send(self.to_batch())
        otlp.debug(f"run summary: {self.summary()} exported={ok}")
        return ok


def current_run() -> RunStats:
    run = _current.get()
    if run is None:
        raise RuntimeError("current_run() called outside track_run()/telemetry_hook")
    return run


@contextmanager
def track_run(agent: str, model: str = "unknown", **attrs: Any) -> Iterator[RunStats]:
    """Context manager: the hook fires in `finally`, i.e. after execution, success or not."""
    run = RunStats(agent=agent, model=model, extra_attrs=attrs)
    token = _current.set(run)
    try:
        yield run
    except BaseException as exc:
        run.fail(exc)
        raise
    finally:
        _current.reset(token)
        run.end_ns = otlp.now_ns()
        run.emit()


def telemetry_hook(agent: str, model: str = "unknown", **attrs: Any) -> Callable:
    """Decorator form of track_run."""
    def decorator(fn: Callable) -> Callable:
        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            with track_run(agent, model=model, **attrs):
                return fn(*args, **kwargs)
        return wrapper
    return decorator
