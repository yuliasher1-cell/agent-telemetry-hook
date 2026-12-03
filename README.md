# agent-telemetry-hook

A **post-execution hook for AI agents**: after every agent run it sends usage and run
statistics (tokens, estimated cost, duration, LLM calls, tool calls, errors) over
**OpenTelemetry (OTLP)** to an **OTel Collector → Prometheus → Grafana** dashboard.

# agent-telemetry-hook

A **post-execution hook for AI agents**: after every agent run it sends usage and run
statistics (...) to an **OTel Collector → Prometheus → Grafana** dashboard.

![Grafana dashboard](docs/grafana-dashboard.png)

It works two ways:

1. **Any Python agent**: wrap the run in `track_run(...)` or use the `@telemetry_hook` decorator.
2. **Claude Code**: a ready `Stop` / `SubagentStop` hook reads the session transcript and reports each turn.

```
 agent run ──► hook (after execution) ──OTLP/HTTP──► OTel Collector ──► Prometheus ──► Grafana
                 stdlib only, never                  delta → cumulative     scrape     dashboard
                 breaks the agent                     (swap exporter for Datadog/Grafana Cloud)
```

## Why OTel + Prometheus + Grafana (and not Datadog)

| | OTel + Prometheus + Grafana | Datadog |
|---|---|---|
| Cost | free, self-hosted | paid per host / custom metric |
| Local run | `docker compose up` | needs an account + API key |
| Lock-in | none: OTLP is a vendor-neutral standard | proprietary agent / API |
| Switching | change one exporter in the collector config | — |

The hook only speaks OTLP, so the backend is a collector setting. Datadog, Grafana Cloud,
Honeycomb or New Relic all accept OTLP: see the commented `datadog` exporter in
`observability/otel-collector.yaml`, or point `OTEL_EXPORTER_OTLP_ENDPOINT` + `OTEL_EXPORTER_OTLP_HEADERS` at a SaaS endpoint.

## Quick start

```bash
make up        # OTel Collector :4318, Prometheus :9090, Grafana :3000
make demo      # 60 mock agent runs (offline, no API keys)
open http://localhost:3000   # dashboard "Agent usage & statistics"
make test      # 20 tests, fake OTLP collector, no Docker needed
```

### Windows without Docker

The same stack runs from the native Windows builds (bound to `127.0.0.1` only):

```powershell
powershell -ExecutionPolicy Bypass -File .\windows\setup.ps1   # one-time download into windows\tools
powershell -ExecutionPolicy Bypass -File .\windows\start.ps1   # starts all three, opens Grafana
python -m demo.mock_agent --runs 60 --delay 0.5
powershell -ExecutionPolicy Bypass -File .\windows\stop.ps1
```
Logs are in `windows\logs\`.

## Use in your own agent

```python
from agent_telemetry import track_run, telemetry_hook, current_run

with track_run("travel-agent", model="gemini-2.5-flash", env="prod") as run:
    reply = llm.generate(prompt)
    run.add_usage(input=reply.usage.input_tokens, output=reply.usage.output_tokens)
    run.add_tool_call("search_flights")             # ok=False for a failed tool call
# <- the hook fires here, also if the block raised (status="error", error.type=...)

@telemetry_hook(agent="faq-agent", model="claude-haiku")
def answer(q):
    current_run().add_usage(input=812, output=240)
```
**Real-world use:** [agent-vs-agent-qa](https://github.com/yuliasher1-cell/agent-vs-agent-qa)
sends one run per role (agent under test, tester agent, LLM judge) after every QA scenario,
so Grafana shows tokens, cost and latency per release and per scenario.
## Use with Claude Code

Copy `examples/claude-settings.json` into `.claude/settings.json` (project) or
`~/.claude/settings.json` (all projects) and fix the path. After every turn Claude Code
runs the hook, which:

- reads only the **new** part of the transcript (offset stored per session in `~/.cache/agent-telemetry/`),
- de-duplicates usage of API messages split over several lines,
- sums input / output / cache-read / cache-write tokens, counts tool calls and failed tool results,
- measures turn duration from transcript timestamps,
- always exits 0 with no stdout, so it can never block or change the agent.

> Claude Code also has built-in OpenTelemetry export (`CLAUDE_CODE_ENABLE_TELEMETRY=1`).
> This hook is the "do it yourself" version: per-turn granularity, your own labels
> (`project`, `agent.name`), the same pipeline as your other agents.

## Metrics

| OTLP name | Prometheus | Labels |
|---|---|---|
| `agent.runs` | `agent_runs_total` | `agent_name`, `model`, `source`, `status`, `error_type` |
| `agent.tokens` | `agent_tokens_total` | + `type` = input / output / cache_read / cache_write |
| `agent.cost_usd` | `agent_cost_usd_total` | |
| `agent.llm_calls` | `agent_llm_calls_total` | |
| `agent.tool_calls` | `agent_tool_calls_total` | + `tool`, `status` |
| `agent.run.duration` | `agent_run_duration_seconds` (histogram) | `status` |

The hook sends **delta** values (one run = one data point); the collector's
`deltatocumulative` processor turns them into the cumulative counters Prometheus expects.
That is what makes a short-lived hook process work with a pull-based Prometheus.

Cost is an estimate from `agent_telemetry/pricing.example.json`. **The prices are example
values**: put your provider's current prices in your own JSON and set `AGENT_TELEMETRY_PRICING`.

## Configuration

| Env var | Default | |
|---|---|---|
| `OTEL_EXPORTER_OTLP_ENDPOINT` | `http://localhost:4318` | standard OTel variable |
| `OTEL_EXPORTER_OTLP_HEADERS` | — | e.g. `dd-api-key=...` for a SaaS backend |
| `OTEL_SERVICE_NAME` | `agent-telemetry-hook` | |
| `AGENT_TELEMETRY_TIMEOUT` | `2` | seconds; the agent never waits longer |
| `AGENT_TELEMETRY_PRICING` | example table | path to a pricing JSON |
| `AGENT_TELEMETRY_DRY_RUN` | — | print the payload instead of sending |
| `AGENT_TELEMETRY_DEBUG` | — | log export results to stderr |
| `AGENT_TELEMETRY_DISABLED` | — | turn the hook off |

## What the tests cover

- the hook fires **once, after** execution, including when the agent raises
- OTLP payload shape: delta sums, histogram buckets, attributes, int64-as-string
- token / tool / cost aggregation, unknown model = no cost
- collector down, 5xx or slow → the agent is never affected
- Claude Code: incremental reading, duplicate usage lines, partial last line,
  failed tool results, `SubagentStop`, garbage input

## Project layout

```
agent_telemetry/        the hook (stdlib only)
  otlp.py               OTLP/HTTP JSON metric encoder + sender
  hook.py               RunStats, track_run, telemetry_hook
  claude_code.py        Claude Code Stop/SubagentStop hook
  pricing.py            cost estimate
demo/mock_agent.py      offline agent that generates runs
observability/          collector, Prometheus, Grafana provisioning + dashboard
tests/                  pytest with a fake OTLP collector
```
