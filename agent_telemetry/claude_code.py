"""Claude Code `Stop` / `SubagentStop` hook.

Claude Code runs this command after every agent turn and passes JSON on stdin:
    {"session_id": "...", "transcript_path": "~/.claude/projects/.../<id>.jsonl",
     "hook_event_name": "Stop", "cwd": "...", ...}

The transcript is a JSONL log of the whole session, so the hook remembers how far
it has read (per session, in a small state file) and reports only the new turn:
tokens per type, LLM calls, tool calls (+ failed ones), model and wall-clock duration.

Register it in .claude/settings.json (see examples/claude-settings.json):
    {"hooks": {"Stop": [{"hooks": [{"type": "command",
        "command": "python3 -m agent_telemetry.claude_code"}]}]}}

The hook always exits 0 and prints nothing to stdout, so it can never block or
alter the agent.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from . import otlp
from .hook import RunStats


def _state_dir() -> Path:
    base = os.environ.get("AGENT_TELEMETRY_STATE_DIR") or Path.home() / ".cache" / "agent-telemetry"
    path = Path(base)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _ts_ns(value: str | None) -> int | None:
    if not value:
        return None
    try:
        return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() * 1e9)
    except ValueError:
        return None


def parse_turn(lines: Iterable[str], agent: str = "claude-code") -> RunStats | None:
    """Build RunStats from new transcript lines. None if the chunk has no assistant output."""
    run = RunStats(agent=agent, source="claude-code")
    usage_by_msg: dict[str, dict[str, Any]] = {}
    tool_names: dict[str, str] = {}
    models: list[str] = []
    first_ts = last_ts = None

    for raw in lines:
        raw = raw.strip()
        if not raw:
            continue
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        ts = _ts_ns(entry.get("timestamp"))
        if ts:
            first_ts = first_ts or ts
            last_ts = ts
        msg = entry.get("message") or {}
        content = msg.get("content") if isinstance(msg.get("content"), list) else []

        if entry.get("type") == "assistant":
            # One API response can be split over several lines that repeat the same
            # usage, so key by message id and keep the last copy.
            msg_id = msg.get("id") or entry.get("uuid")
            if msg.get("usage"):
                usage_by_msg[msg_id] = msg["usage"]
            if msg.get("model") and msg["model"] != "<synthetic>":
                models.append(msg["model"])
            for block in content:
                if block.get("type") == "tool_use":
                    tool_names[block.get("id", "")] = block.get("name", "unknown")
                    run.add_tool_call(block.get("name", "unknown"))

        elif entry.get("type") == "user":
            for block in content:
                if block.get("type") == "tool_result" and block.get("is_error"):
                    name = tool_names.get(block.get("tool_use_id", ""), "unknown")
                    run.tool_errors[name] += 1

    if not usage_by_msg and not run.tool_calls:
        return None

    for usage in usage_by_msg.values():
        run.add_usage(
            input=usage.get("input_tokens", 0),
            output=usage.get("output_tokens", 0),
            cache_read=usage.get("cache_read_input_tokens", 0),
            cache_write=usage.get("cache_creation_input_tokens", 0),
        )
    if models:
        run.model = max(set(models), key=models.count)
    if first_ts and last_ts:
        run.start_ns, run.end_ns = first_ts, max(last_ts, first_ts)
    else:
        run.end_ns = otlp.now_ns()
    return run


def read_new_lines(transcript: Path, session_id: str) -> list[str]:
    state = _state_dir() / f"{session_id}.offset"
    try:
        offset = int(state.read_text())
    except (OSError, ValueError):
        offset = 0
    size = transcript.stat().st_size
    if offset > size:  # transcript rewritten (e.g. /clear) - start over
        offset = 0
    with transcript.open("rb") as fh:
        fh.seek(offset)
        data = fh.read()
    # only consume complete lines; a partially written last line is read next time
    cut = data.rfind(b"\n") + 1
    state.write_text(str(offset + cut))
    return data[:cut].decode("utf-8", errors="replace").splitlines()


def main(stdin: str | None = None) -> int:
    try:
        payload = json.loads(stdin if stdin is not None else sys.stdin.read() or "{}")
        transcript = Path(os.path.expanduser(payload.get("transcript_path", "")))
        session = payload.get("session_id") or transcript.stem
        if not transcript.is_file():
            otlp.debug(f"no transcript at {transcript}")
            return 0
        agent = "claude-code-subagent" if payload.get("hook_event_name") == "SubagentStop" else "claude-code"
        run = parse_turn(read_new_lines(transcript, session), agent=agent)
        if run is None:
            otlp.debug("nothing new in transcript")
            return 0
        run.extra_attrs["project"] = Path(payload.get("cwd") or ".").name
        run.emit()
    except Exception as exc:  # a telemetry hook must never break the agent
        otlp.debug(f"hook error: {exc!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
