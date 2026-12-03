"""Summaries of claude stream-json lines for the phone's live log."""

from __future__ import annotations

import json

from jobarr import runlog


def _assistant(*blocks) -> str:
    return json.dumps({"type": "assistant", "message": {"content": list(blocks)}})


def test_assistant_text_first_200_chars():
    text = "x" * 300
    assert runlog.summarize(_assistant({"type": "text", "text": text})) == "x" * 200


def test_tool_use_bash_first_80_chars_of_command():
    cmd = "latexmk -pdf " + "a" * 200
    line = _assistant({"type": "tool_use", "name": "Bash", "input": {"command": cmd}})
    assert runlog.summarize(line) == "→ Bash " + cmd[:80]


def test_tool_use_file_tools_show_basename():
    for tool in ("Read", "Write", "Edit"):
        line = _assistant({
            "type": "tool_use", "name": tool,
            "input": {"file_path": "/repo/out/acme-swe/resume.tex"},
        })
        assert runlog.summarize(line) == f"→ {tool} resume.tex"


def test_tool_use_other_tool_name_only():
    line = _assistant({"type": "tool_use", "name": "Glob", "input": {"pattern": "*"}})
    assert runlog.summarize(line) == "→ Glob"


def test_result_event():
    line = json.dumps({"type": "result", "subtype": "success", "result": "ok"})
    assert runlog.summarize(line) == "finished (success)"


def test_other_events_and_bad_json_are_none():
    assert runlog.summarize(json.dumps({"type": "system", "subtype": "init"})) is None
    assert runlog.summarize(json.dumps({"type": "user", "message": {}})) is None
    assert runlog.summarize("{not json") is None
    assert runlog.summarize("[1, 2]") is None
    assert runlog.summarize("") is None


def test_read_log_after(tmp_path):
    p = tmp_path / "1.jsonl"
    lines = [
        json.dumps({"type": "system", "subtype": "init"}),
        _assistant({"type": "text", "text": "Reading the JD"}),
        _assistant({"type": "tool_use", "name": "Read", "input": {"file_path": "/a/b.txt"}}),
        json.dumps({"type": "result", "subtype": "success"}),
    ]
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    out, nxt = runlog.read_log(str(p), 0)
    assert out == ["Reading the JD", "→ Read b.txt", "finished (success)"]
    assert nxt == 4
    out, nxt = runlog.read_log(str(p), 2)
    assert out == ["→ Read b.txt", "finished (success)"]
    assert nxt == 4
    assert runlog.read_log(str(p), 4) == ([], 4)


def test_read_log_ignores_partial_last_line(tmp_path):
    p = tmp_path / "1.jsonl"
    p.write_text(_assistant({"type": "text", "text": "hi"}) + "\n{\"type\": \"ass", encoding="utf-8")
    assert runlog.read_log(str(p), 0) == (["hi"], 1)


def test_read_log_missing_file(tmp_path):
    assert runlog.read_log(str(tmp_path / "nope.jsonl"), 3) == ([], 3)
