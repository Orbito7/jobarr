#!/usr/bin/env python3
"""Test stand-in for the memory tidy's `claude -p` (prompt on stdin).
FAKE_TIDY=ok|limit|crash|badjson; FAKE_TIDY_JSON=<the proposal>; FAKE_TIDY_PROMPT_OUT=<file>."""
import json
import os
import sys

prompt = sys.stdin.read()
if os.environ.get("FAKE_TIDY_PROMPT_OUT"):
    with open(os.environ["FAKE_TIDY_PROMPT_OUT"], "w") as f:
        f.write(prompt)
mode = os.environ.get("FAKE_TIDY", "ok")
if mode == "crash":
    sys.stderr.write("boom\n")
    sys.exit(3)
if mode == "limit":
    print(json.dumps({"type": "result", "is_error": True,
                      "result": "You've hit your limit · resets 3pm (UTC)"}))
    sys.exit(1)
text = "not json at all" if mode == "badjson" else \
    "```json\n" + os.environ.get("FAKE_TIDY_JSON", "{}") + "\n```"
print(json.dumps({"type": "result", "is_error": False, "result": text}))
