"""Generates dashboards/agent-qa-runs.json: a dashboard for BATCH runs (QA suites, evals).

Why a second dashboard: increase()/rate() treat the first sample of a new counter as the
baseline, not as growth. A QA suite produces many label sets (scenario x release x role)
that each get one increment per run, so increase() shows 0. Here panels read the
accumulated values instead (totals since the collector started).

    python observability/grafana/build_qa_dashboard.py
"""

import json
import re
from pathlib import Path

DS = {"type": "prometheus", "uid": "prometheus"}
SEL = 'source="agent-vs-agent-qa", variant=~"$variant"'
_id = 0


def panel(title, kind, queries, x, y, w, h, unit="short", instant=True, decimals=None, **extra):
    global _id
    _id += 1
    targets = []
    for i, (expr, legend) in enumerate(queries):
        if instant:
            # last value in the selected time range: survives the collector expiring idle series
            expr = re.sub(r"(agent_\w+)\{([^}]*)\}", r"last_over_time(\1{\2}[$__range])", expr)
        t = {"refId": chr(65 + i), "datasource": DS, "expr": expr, "legendFormat": legend or ""}
        if instant:
            t["instant"] = True
            if kind == "table":
                t["format"] = "table"
        targets.append(t)
    defaults = {"unit": unit, "color": {"mode": "fixed", "fixedColor": "blue"}}
    if decimals is not None:
        defaults["decimals"] = decimals
    defaults.update(extra.pop("defaults", {}))
    p = {
        "id": _id, "type": kind, "title": title, "datasource": DS, "targets": targets,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "fieldConfig": {"defaults": defaults, "overrides": extra.pop("overrides", [])},
        "options": extra.pop("options", {"reduceOptions": {"calcs": ["lastNotNull"]}}),
    }
    p.update(extra)
    return p


def bars(title, expr, legend, x, y, w, h, unit="short", decimals=None):
    return panel(title, "bargauge", [(expr, legend)], x, y, w, h, unit=unit, decimals=decimals,
                 options={"orientation": "horizontal", "displayMode": "gradient",
                          "reduceOptions": {"calcs": ["lastNotNull"]}, "showUnfilled": True},
                 defaults={"color": {"mode": "continuous-BlPu"}})


agent = f'agent_name="travel-agent", {SEL}'
pass_thresholds = {"thresholds": {"mode": "absolute", "steps": [
    {"color": "red", "value": None}, {"color": "orange", "value": 0.8}, {"color": "green", "value": 1}]},
    "color": {"mode": "thresholds"}}

panels = [
    panel("Scenarios run", "stat", [(f"sum(agent_runs_total{{{agent}}})", "")], 0, 0, 4, 4),
    panel("QA pass rate", "stat",
          [(f'sum(agent_runs_total{{{agent}, qa_passed="true"}}) / sum(agent_runs_total{{{agent}}})', "")],
          4, 0, 4, 4, unit="percentunit", defaults=pass_thresholds, options={
              "colorMode": "background", "reduceOptions": {"calcs": ["lastNotNull"]}}),
    panel("Tokens (all roles)", "stat", [(f"sum(agent_tokens_total{{{SEL}}})", "")], 8, 0, 4, 4),
    panel("Cost (all roles)", "stat", [(f"sum(agent_cost_usd_total{{{SEL}}})", "")], 12, 0, 4, 4,
          unit="currencyUSD", decimals=4),
    panel("LLM calls", "stat", [(f"sum(agent_llm_calls_total{{{SEL}}})", "")], 16, 0, 4, 4),
    panel("Tool calls that returned an error", "stat",
          [(f'sum(agent_tool_calls_total{{{SEL}, status="error"}}) or vector(0)', "")], 20, 0, 4, 4),

    bars("Cost by role", f"sum by (agent_name) (agent_cost_usd_total{{{SEL}}})", "{{agent_name}}",
         0, 4, 8, 7, unit="currencyUSD", decimals=4),
    bars("Tokens by role", f"sum by (agent_name) (agent_tokens_total{{{SEL}}})", "{{agent_name}}",
         8, 4, 8, 7),
    panel("QA pass rate by release", "bargauge",
          [(f'sum by (variant) (agent_runs_total{{{agent}, qa_passed="true"}}) '
            f"/ sum by (variant) (agent_runs_total{{{agent}}})", "{{variant}}")],
          16, 4, 8, 7, unit="percentunit", defaults=pass_thresholds,
          options={"orientation": "horizontal", "displayMode": "basic",
                   "reduceOptions": {"calcs": ["lastNotNull"]}, "showUnfilled": True}),

    bars("Agent tokens per scenario", f"sum by (scenario) (agent_tokens_total{{{agent}}})", "{{scenario}}",
         0, 11, 8, 9),
    bars("Average time per run, by role",
         f"sum by (agent_name) (agent_run_duration_seconds_sum{{{SEL}}}) "
         f"/ sum by (agent_name) (agent_run_duration_seconds_count{{{SEL}}})", "{{agent_name}}",
         8, 11, 8, 9, unit="s", decimals=2),
    bars("Agent tool calls by tool", f"sum by (tool) (agent_tool_calls_total{{{agent}}})", "{{tool}}",
         16, 11, 8, 9),

    panel("Per scenario and release", "table", [
        (f'sum by (scenario, variant) (agent_runs_total{{{agent}, qa_passed="true"}}) '
         f"/ sum by (scenario, variant) (agent_runs_total{{{agent}}})", ""),
        (f"sum by (scenario, variant) (agent_tokens_total{{{SEL}}})", ""),
        (f"sum by (scenario, variant) (agent_cost_usd_total{{{SEL}}})", ""),
        (f"sum by (scenario, variant) (agent_tool_calls_total{{{agent}}})", ""),
    ], 0, 20, 16, 10,
        transformations=[{"id": "merge"}, {"id": "organize", "options": {
            "excludeByName": {"Time": True},
            "renameByName": {"scenario": "Scenario", "variant": "Release", "Value #A": "QA pass rate",
                             "Value #B": "Tokens (all roles)", "Value #C": "Cost USD",
                             "Value #D": "Agent tool calls"}}}],
        defaults={"color": {"mode": "thresholds"}},
        overrides=[
            {"matcher": {"id": "byName", "options": "QA pass rate"}, "properties": [
                {"id": "unit", "value": "percentunit"},
                {"id": "custom.cellOptions", "value": {"type": "color-background"}},
                {"id": "thresholds", "value": pass_thresholds["thresholds"]}]},
            {"matcher": {"id": "byName", "options": "Cost USD"}, "properties": [
                {"id": "unit", "value": "currencyUSD"}, {"id": "decimals", "value": 5}]},
        ],
        options={"sortBy": [{"displayName": "Scenario"}]}),

    panel("Cumulative cost by release", "timeseries",
          [(f"sum by (variant) (agent_cost_usd_total{{{SEL}}})", "{{variant}}")],
          16, 20, 8, 10, unit="currencyUSD", instant=False, decimals=4,
          defaults={"color": {"mode": "palette-classic"}, "custom": {"lineInterpolation": "stepAfter"}}),
]

dashboard = {
    "uid": "agent-qa-runs",
    "title": "Agent QA runs (agent-vs-agent-qa)",
    "description": "Latest totals in the selected time range. For batch runs where increase() would show 0.",
    "tags": ["agents", "qa", "llm", "opentelemetry"],
    "timezone": "browser",
    "schemaVersion": 39,
    "refresh": "10s",
    "time": {"from": "now-3h", "to": "now"},
    "templating": {"list": [
        {"name": "variant", "label": "Release", "type": "query", "datasource": DS,
         "query": {"query": 'label_values(agent_runs_total{source="agent-vs-agent-qa"}, variant)',
                   "refId": "variant"},
         "includeAll": True, "multi": True, "allValue": ".*", "current": {"text": "All", "value": "$__all"}},
    ]},
    "panels": panels,
}

out = Path(__file__).parent / "dashboards" / "agent-qa-runs.json"
out.write_text(json.dumps(dashboard, indent=2) + "\n")
print(f"wrote {out}")
