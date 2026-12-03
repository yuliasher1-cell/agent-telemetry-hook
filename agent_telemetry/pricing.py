"""Cost estimate per run.

Prices are USD per 1M tokens and are EXAMPLE values: check your provider's
current price list and override them with AGENT_TELEMETRY_PRICING=/path/to.json
(same shape as pricing.example.json). Unknown models cost 0 and are labelled so.
"""
from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path

_DEFAULT_FILE = Path(__file__).with_name("pricing.example.json")


@lru_cache(maxsize=1)
def _table() -> dict[str, dict[str, float]]:
    path = Path(os.environ.get("AGENT_TELEMETRY_PRICING", _DEFAULT_FILE))
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def _lookup(model: str) -> dict[str, float] | None:
    table = _table()
    if model in table:
        return table[model]
    # longest prefix match: "claude-sonnet-4-5-20250929" -> "claude-sonnet-4-5"
    matches = [k for k in table if model.startswith(k)]
    return table[max(matches, key=len)] if matches else None


def estimate_cost(model: str, tokens: dict[str, int]) -> float | None:
    """tokens keys: input, output, cache_read, cache_write. None if the model is unknown."""
    price = _lookup(model or "")
    if price is None:
        return None
    return sum(tokens.get(kind, 0) * price.get(kind, 0.0) for kind in tokens) / 1_000_000
