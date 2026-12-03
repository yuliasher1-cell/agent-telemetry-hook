"""Generates dashboards/agent-usage.json. Edit here, then: python observability/grafana/build_dashboard.py"""
import json
from pathlib import Path

DS = {"type": "prometheus", "uid": "prometheus"}
F = '{agent_name=~"$agent", model=~"$model"}'
_id = 0


def panel(title, kind, exprs, x, y, w, h, unit="short", legend="{{agent_name}}", **opts):
    global _id
    _id += 1
    targets = [{"refId": chr(65 + i), "datasource": DS, "expr": e,
                "legendFormat": lg if lg is not None else legend}
               for i, (e, lg) in enumerate(exprs)]
    p = {"id": _id, "type": kind, "title": title, "datasource": DS, "targets": targets,
         "gridPos": {"x": x, "y": y, "w": w, "h": h},
         "fieldConfig": {"defaults": {"unit": unit, **opts.pop("defaults", {})}, "overrides": []},
         "options": opts.pop("options", {})}
    p.update(opts)
    return p


def q(expr, legend=None):
    return (expr, legend)


panels = [
    panel("Runs", "stat", [q(f"sum(increase(agent_runs_total{F}[$__range]))", "runs")], 0, 0, 4, 4),
    panel("Error rate", "stat",
          [q(f'sum(increase(agent_runs_total{{status="error", agent_name=~"$agent", model=~"$model"}}[$__range]))'
             f" / sum(increase(agent_runs_total{F}[$__range]))", "errors")],
          4, 0, 4, 4, unit="percentunit",
          defaults={"thresholds": {"mode": "absolute", "steps": [
              {"color": "green", "value": None}, {"color": "orange", "value": 0.05}, {"color": "red", "value": 0.15}]}},
          options={"colorMode": "background"}),
    panel("Tokens", "stat", [q(f"sum(increase(agent_tokens_total{F}[$__range]))", "tokens")], 8, 0, 4, 4),
    panel("Estimated cost", "stat", [q(f"sum(increase(agent_cost_usd_total{F}[$__range]))", "USD")],
          12, 0, 4, 4, unit="currencyUSD", defaults={"decimals": 2}),
    panel("p95 run duration", "stat",
          [q(f"histogram_quantile(0.95, sum by (le) (rate(agent_run_duration_seconds_bucket{F}[$__range])))", "p95")],
          16, 0, 4, 4, unit="s"),
    panel("Tool calls", "stat", [q(f"sum(increase(agent_tool_calls_total{F}[$__range]))", "calls")], 20, 0, 4, 4),

    panel("Tokens / min by type", "timeseries",
          [q(f"sum by (type) (rate(agent_tokens_total{F}[$__rate_interval])) * 60", "{{type}}")],
          0, 4, 12, 8, defaults={"custom": {"stacking": {"mode": "normal"}, "fillOpacity": 30}}),
    panel("Cost per hour by model", "timeseries",
          [q(f"sum by (model) (rate(agent_cost_usd_total{F}[$__rate_interval])) * 3600", "{{model}}")],
          12, 4, 12, 8, unit="currencyUSD"),
    panel("Runs / min by agent & status", "timeseries",
          [q(f"sum by (agent_name, status) (rate(agent_runs_total{F}[$__rate_interval])) * 60",
             "{{agent_name}} · {{status}}")], 0, 12, 12, 8),
    panel("Run duration p50 / p95", "timeseries",
          [q(f"histogram_quantile(0.5, sum by (le, agent_name) (rate(agent_run_duration_seconds_bucket{F}[$__rate_interval])))",
             "p50 {{agent_name}}"),
           q(f"histogram_quantile(0.95, sum by (le, agent_name) (rate(agent_run_duration_seconds_bucket{F}[$__rate_interval])))",
             "p95 {{agent_name}}")], 12, 12, 12, 8, unit="s"),
    panel("Tool calls by tool", "bargauge",
          [q(f"sum by (tool) (increase(agent_tool_calls_total{F}[$__range]))", "{{tool}}")],
          0, 20, 12, 8, options={"orientation": "horizontal", "displayMode": "gradient"}),
    panel("Cost & tokens per agent", "table",
          [q(f"sum by (agent_name, model) (increase(agent_cost_usd_total{F}[$__range]))", None),
           q(f"sum by (agent_name, model) (increase(agent_tokens_total{F}[$__range]))", None),
           q(f"sum by (agent_name, model) (increase(agent_runs_total{F}[$__range]))", None)],
          12, 20, 12, 8,
          transformations=[{"id": "merge"}, {"id": "organize", "options": {
              "excludeByName": {"Time": True},
              "renameByName": {"Value #A": "Cost (USD)", "Value #B": "Tokens", "Value #C": "Runs"}}}],
          defaults={"decimals": 2}),
]
NEUTRAL = {"color": {"mode": "fixed", "fixedColor": "blue"}}
for p in panels:
    if p["type"] == "stat" and p["title"] in ("Runs", "Tokens", "Tool calls"):
        p["fieldConfig"]["defaults"].update(NEUTRAL)
    if p["type"] == "table":
        for t in p["targets"]:
            t.update({"format": "table", "instant": True})

dashboard = {
    "uid": "agent-usage",
    "title": "Agent usage & statistics",
    "tags": ["agents", "llm", "opentelemetry"],
    "timezone": "browser",
    "schemaVersion": 39,
    "refresh": "10s",
    "time": {"from": "now-1h", "to": "now"},
    "templating": {"list": [
        {"name": "agent", "label": "Agent", "type": "query", "datasource": DS,
         "query": {"query": "label_values(agent_runs_total, agent_name)", "refId": "agent"},
         "includeAll": True, "multi": True, "allValue": ".*", "current": {"text": "All", "value": "$__all"}},
        {"name": "model", "label": "Model", "type": "query", "datasource": DS,
         "query": {"query": 'label_values(agent_runs_total{agent_name=~"$agent"}, model)', "refId": "model"},
         "includeAll": True, "multi": True, "allValue": ".*", "current": {"text": "All", "value": "$__all"}},
    ]},
    "panels": panels,
}

out = Path(__file__).parent / "dashboards" / "agent-usage.json"
out.parent.mkdir(exist_ok=True)
out.write_text(json.dumps(dashboard, indent=2) + "\n")
print(f"wrote {out}")
