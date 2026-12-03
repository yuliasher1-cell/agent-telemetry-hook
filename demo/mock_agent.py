"""Offline mock agent: generates realistic-looking runs so the dashboard has data.

    python -m demo.mock_agent --runs 50 --delay 0.5

No API keys needed. Every run goes through the same hook a real agent would use.
"""
from __future__ import annotations

import argparse
import random
import time

from agent_telemetry import current_run, telemetry_hook, track_run

TOOLS = ["search_flights", "search_hotels", "get_weather", "book", "currency_convert"]
AGENTS = {"travel-agent": "gemini-2.5-flash", "support-agent": "claude-haiku", "planner-agent": "claude-sonnet"}


class ToolError(RuntimeError):
    pass


def fake_llm_step(rng: random.Random) -> None:
    run = current_run()
    run.add_usage(
        input=rng.randint(400, 6000),
        output=rng.randint(50, 1200),
        cache_read=rng.choice([0, 0, rng.randint(1000, 20000)]),
    )
    if rng.random() < 0.7:
        tool = rng.choice(TOOLS)
        ok = rng.random() > 0.08
        run.add_tool_call(tool, ok=ok)
    time.sleep(rng.uniform(0.01, 0.05))


def one_run(agent: str, model: str, rng: random.Random) -> None:
    with track_run(agent, model=model, env="demo"):
        for _ in range(rng.randint(1, 6)):
            fake_llm_step(rng)
        if rng.random() < 0.05:
            raise ToolError("booking backend timeout")


@telemetry_hook(agent="faq-agent", model="mock-model", env="demo")
def faq_answer(rng: random.Random) -> str:
    current_run().add_usage(input=rng.randint(200, 800), output=rng.randint(20, 200))
    return "42"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=30)
    parser.add_argument("--delay", type=float, default=0.3, help="seconds between runs")
    parser.add_argument("--seed", type=int, default=None)
    args = parser.parse_args()
    rng = random.Random(args.seed)

    errors = 0
    for i in range(args.runs):
        agent, model = rng.choice(list(AGENTS.items()))
        try:
            one_run(agent, model, rng)
        except ToolError:
            errors += 1
        faq_answer(rng)
        print(f"run {i + 1}/{args.runs} ({agent})", end="\r")
        time.sleep(args.delay)
    print(f"\ndone: {args.runs} runs, {errors} failed on purpose")


if __name__ == "__main__":
    main()
