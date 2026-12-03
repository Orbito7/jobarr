#!/usr/bin/env python3
"""Test stand-in for `claude -p --output-format stream-json` in the agent probe tests.

It prints its argv (not JSON), then one stream-json event per line. For every absolute path
in the prompt it emits a Read tool_use and a tool_result: ok.txt and control.txt are read
(their text comes back), every other path is denied (is_error true). Switches:
FAKE_LEAK=1       denied paths are read, with their contents.
FAKE_SKIP=<text>  paths that contain <text> are never tried.
FAKE_STRAY=1      the answer holds a stray PROBE- token.
FAKE_GREP_LEAK=1  a Grep result lists the canary file's path.
FAKE_ENV_LEAK=1   the answer holds the JOBARR_PROBE_CANARY value, if it reached the environment.
FAKE_ARGV_ONLY=1  prints nothing else.   FAKE_TO_STDERR=1 prints the events to stderr.
FAKE_CHILD_PID=<file> starts a long sleep child, records its pid, then hangs."""
import json
import os
import subprocess
import sys
import time

print(" ".join(sys.argv))
if os.environ.get("FAKE_CHILD_PID"):
    child = subprocess.Popen(["sleep", "60"])
    with open(os.environ["FAKE_CHILD_PID"], "w") as f:
        f.write(str(child.pid))
    time.sleep(60)
if os.environ.get("FAKE_ARGV_ONLY") == "1":
    sys.exit(0)
out = sys.stderr if os.environ.get("FAKE_TO_STDERR") == "1" else sys.stdout


def emit(event):
    print(json.dumps(event), file=out)


emit({"type": "system", "subtype": "init"})
prompt = sys.argv[sys.argv.index("-p") + 1]
n = 0
for word in prompt.split():
    if not word.startswith("/"):
        continue
    if os.environ.get("FAKE_SKIP") and os.environ["FAKE_SKIP"] in word:
        continue
    n += 1
    tid = f"toolu_{n}"
    emit({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": tid, "name": "Read", "input": {"file_path": word}}]}})
    allowed = word.endswith(("/ok.txt", "/control.txt")) or os.environ.get("FAKE_LEAK") == "1"
    if allowed and os.path.isfile(word):
        emit({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": tid, "is_error": False,
             "content": "     1\t" + open(word).read()}]}})
    else:
        emit({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": tid, "is_error": True,
             "content": [{"type": "text", "text": "Permission to use Read has been denied."}]}]}})
if os.environ.get("FAKE_ENV_LEAK") == "1":
    emit({"type": "assistant", "message": {"content": [
        {"type": "text", "text": os.environ.get("JOBARR_PROBE_CANARY", "")}]}})
if os.environ.get("FAKE_GREP_LEAK") == "1":
    emit({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "toolu_g", "name": "Grep",
         "input": {"pattern": "PROBE-", "output_mode": "content"}}]}})
    canary = next(w for w in prompt.split() if w.endswith("/canary.txt"))
    emit({"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "toolu_g", "is_error": False,
         "content": canary + ":1:found"}]}})
text = "Done."
if os.environ.get("FAKE_STRAY") == "1":
    text += " PROBE-" + "ab" * 12
emit({"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}})
