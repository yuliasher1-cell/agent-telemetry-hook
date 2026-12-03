import json

from agent_telemetry import claude_code
from tests.conftest import attrs, metrics_by_name


def _assistant(msg_id, usage, ts, tools=(), model="claude-sonnet-4-5"):
    content = [{"type": "text", "text": "..."}] + [
        {"type": "tool_use", "id": tid, "name": name, "input": {}} for tid, name in tools]
    return {"type": "assistant", "timestamp": ts,
            "message": {"id": msg_id, "model": model, "usage": usage, "content": content}}


def _tool_result(tid, is_error=False, ts="2026-12-03T10:00:05Z"):
    return {"type": "user", "timestamp": ts,
            "message": {"content": [{"type": "tool_result", "tool_use_id": tid, "is_error": is_error}]}}


def _write(path, entries, mode="a"):
    with path.open(mode) as fh:
        for e in entries:
            fh.write(json.dumps(e) + "\n")


U1 = {"input_tokens": 10, "output_tokens": 300, "cache_read_input_tokens": 20000, "cache_creation_input_tokens": 1500}
U2 = {"input_tokens": 5, "output_tokens": 120, "cache_read_input_tokens": 21000, "cache_creation_input_tokens": 0}


def _turn1():
    return [
        {"type": "user", "timestamp": "2026-12-03T10:00:00Z", "message": {"content": "fix the test"}},
        # same API message split across two lines -> usage must be counted once
        _assistant("msg_1", U1, "2026-12-03T10:00:03Z", tools=[("t1", "Bash")]),
        _assistant("msg_1", U1, "2026-12-03T10:00:03Z", tools=[("t2", "Read")]),
        _tool_result("t1", is_error=True),
        _tool_result("t2"),
        _assistant("msg_2", U2, "2026-12-03T10:00:30Z"),
    ]


def _run_hook(transcript, event="Stop"):
    stdin = json.dumps({"session_id": "s1", "transcript_path": str(transcript),
                        "hook_event_name": event, "cwd": "/home/me/my-repo"})
    assert claude_code.main(stdin) == 0


def test_stop_hook_reports_one_turn(collector, tmp_path):
    transcript = tmp_path / "s1.jsonl"
    _write(transcript, _turn1(), mode="w")
    _run_hook(transcript)

    assert len(collector.received) == 1
    m = metrics_by_name(collector.received[0]["body"])
    run_point = m["agent.runs"]["sum"]["dataPoints"][0]
    assert attrs(run_point) == {"agent.name": "claude-code", "model": "claude-sonnet-4-5",
                                "source": "claude-code", "project": "my-repo", "status": "success"}
    tokens = {attrs(p)["type"]: int(p["asInt"]) for p in m["agent.tokens"]["sum"]["dataPoints"]}
    assert tokens == {"input": 15, "output": 420, "cache_read": 41000, "cache_write": 1500}
    tools = {(attrs(p)["tool"], attrs(p)["status"]): int(p["asInt"]) for p in m["agent.tool_calls"]["sum"]["dataPoints"]}
    assert tools == {("Bash", "error"): 1, ("Read", "success"): 1}
    assert m["agent.run.duration"]["histogram"]["dataPoints"][0]["sum"] == 30.0
    assert "agent.cost_usd" in m  # claude-sonnet prefix is in the example pricing table


def test_second_stop_reports_only_the_new_turn(collector, tmp_path):
    transcript = tmp_path / "s1.jsonl"
    _write(transcript, _turn1(), mode="w")
    _run_hook(transcript)
    _write(transcript, [
        {"type": "user", "timestamp": "2026-12-03T10:05:00Z", "message": {"content": "thanks"}},
        _assistant("msg_3", {"input_tokens": 3, "output_tokens": 7}, "2026-12-03T10:05:02Z"),
    ])
    _run_hook(transcript)

    assert len(collector.received) == 2
    tokens = {attrs(p)["type"]: int(p["asInt"])
              for p in metrics_by_name(collector.received[1]["body"])["agent.tokens"]["sum"]["dataPoints"]}
    assert tokens == {"input": 3, "output": 7}


def test_no_new_lines_sends_nothing(collector, tmp_path):
    transcript = tmp_path / "s1.jsonl"
    _write(transcript, _turn1(), mode="w")
    _run_hook(transcript)
    _run_hook(transcript)
    assert len(collector.received) == 1


def test_partial_last_line_is_left_for_next_time(collector, tmp_path):
    transcript = tmp_path / "s1.jsonl"
    _write(transcript, _turn1(), mode="w")
    with transcript.open("a") as fh:
        fh.write('{"type": "assistant", "timest')  # still being written
    _run_hook(transcript)
    tokens = {attrs(p)["type"]: int(p["asInt"])
              for p in metrics_by_name(collector.received[0]["body"])["agent.tokens"]["sum"]["dataPoints"]}
    assert tokens["output"] == 420


def test_subagent_stop_gets_its_own_agent_name(collector, tmp_path):
    transcript = tmp_path / "s1.jsonl"
    _write(transcript, _turn1(), mode="w")
    _run_hook(transcript, event="SubagentStop")
    point = metrics_by_name(collector.received[0]["body"])["agent.runs"]["sum"]["dataPoints"][0]
    assert attrs(point)["agent.name"] == "claude-code-subagent"


def test_garbage_input_never_fails(collector, tmp_path):
    assert claude_code.main("not json") == 0
    assert claude_code.main(json.dumps({"transcript_path": str(tmp_path / "missing.jsonl")})) == 0
    bad = tmp_path / "bad.jsonl"
    bad.write_text("{broken\n\n[]\n")
    assert claude_code.main(json.dumps({"session_id": "x", "transcript_path": str(bad)})) == 0
    assert collector.received == []
