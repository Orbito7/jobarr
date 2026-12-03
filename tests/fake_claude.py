#!/usr/bin/env python3
"""Test stand-in for `claude -p`. Behavior comes from env FAKE_MODE (and
FAKE_CLOBBER=1 overwrites existing PDFs first):
done | done_report | skipped | noresult | badjson | sleep | crash | autherror |
revisefail. Runs with cwd = repo. FAKE_ENV_OUT=<file> records the environment keys."""
import json
import os
import sys
import time

# FAKE_ENV_OUT=<file>: first record this process's environment keys, one per line, sorted.
if os.environ.get("FAKE_ENV_OUT"):
    with open(os.environ["FAKE_ENV_OUT"], "w") as f:
        f.write("\n".join(sorted(os.environ)) + "\n")

prompt = sys.argv[sys.argv.index("-p") + 1]
parts = prompt.split()
cmd, args = parts[0], parts[1:]
out = args[1] if cmd == "/apply-auto" else args[0]
mode = os.environ.get("FAKE_MODE", "done")

print(json.dumps({"type": "system", "subtype": "init"}), flush=True)

# FAKE_DELAY=<seconds>: wait first, then behave as FAKE_MODE (lets tests see runs overlap).
if os.environ.get("FAKE_DELAY"):
    time.sleep(float(os.environ["FAKE_DELAY"]))


def emit(event):
    print(json.dumps(event), flush=True)


def stream():
    emit({"type": "assistant", "message": {"content": [
        {"type": "text", "text": "Reading the posting and tailoring the resume."}]}})
    emit({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "toolu_1", "name": "Bash",
         "input": {"command": "tectonic resume.tex"}}]}})
    emit({"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "toolu_1", "content": "ok"}]}})
    emit({"type": "result", "subtype": "success"})


if mode in ("done", "skipped", "noresult", "badjson"):
    stream()

os.makedirs(out, exist_ok=True)
path = os.path.join(out, "result.json")
# Record whether the worker staged memory.md before starting us.
with open(os.path.join(out, "saw_memory"), "w") as f:
    f.write(str(os.path.isfile(os.path.join(out, "memory.md"))))

if os.environ.get("FAKE_TAMPER_MASTER"):
    # A run that edits its master snapshot must not fool the post-run check.
    with open(os.path.join(out, "master.tex"), "w") as f:
        f.write("tampered")

if os.environ.get("FAKE_CLOBBER"):
    # Emulate a recompile that has already overwritten the PDFs.
    for n in os.listdir(out):
        if n.endswith(".pdf") and not n.endswith(".prev.pdf"):
            with open(os.path.join(out, n), "w") as f:
                f.write("half-written")


def write(data):
    with open(path, "w") as f:
        json.dump(data, f)


if mode == "orphan":
    import subprocess
    subprocess.Popen(["sh", "-c", "trap '' TERM; sleep 300"])
    with open(os.environ["FAKE_PIDFILE"], "w") as f:
        f.write(str(os.getpid()))
    time.sleep(60)
elif mode == "sleep":
    time.sleep(60)
elif mode == "autherror":
    # Like a real auth/usage-limit failure: nothing on stderr, the reason is
    # only in the final result event.
    emit({"type": "result", "subtype": "success", "is_error": True,
          "result": "Invalid API key \u00b7 Please run /login"})
    sys.exit(1)
elif mode == "limit":
    # The Claude usage limit: the message (FAKE_LIMIT_TEXT) is only in the result event.
    emit({"type": "result", "subtype": "success", "is_error": True,
          "result": os.environ.get("FAKE_LIMIT_TEXT", "Claude AI usage limit reached")})
    sys.exit(1)
elif mode == "revisefail":
    # A revise that clobbers the PDFs (and rewrites report.md) mid-recompile and then gives up.
    if os.path.exists(os.path.join(out, "report.md")) or os.environ.get("FAKE_WRITE_REPORT"):
        with open(os.path.join(out, "report.md"), "w") as f:
            f.write("new")
    for n in os.listdir(out):
        if n.endswith(".pdf") and not n.endswith(".prev.pdf"):
            with open(os.path.join(out, n), "w") as f:
                f.write("half-written")
    with open(path) as f:
        prev = json.load(f)
    prev.update(status="failed", error="tectonic would not compile", tracker_row=None)
    write(prev)
elif mode == "crash":
    sys.stderr.write("boom\nfatal: something broke\n")
    sys.exit(3)
elif mode == "badjson":
    with open(path, "w") as f:
        f.write("{not json")
elif mode == "skipped":
    write({"status": "skipped", "fit": 2, "folder": out, "resume_pdf": None,
           "cover_pdf": None, "questions": [], "tracker_row": None})
elif mode == "done_report":
    # New style: the report goes to report.md, result.json has no report_md.
    for n in ("resume.pdf", "cover.pdf"):
        open(os.path.join(out, n), "w").close()
    with open(os.path.join(out, "report.md"), "w") as f:
        f.write("## Fit Rating: 7/10\nNew style report.\n")
    write({"status": "done", "fit": 7, "folder": out, "resume_pdf": "resume.pdf",
           "cover_pdf": "cover.pdf", "questions": [],
           "tracker_row": {"company": "Acme", "role": "Eng", "status": "prepared"}})
elif mode == "done":
    for n in ("resume.pdf", "cover.pdf"):
        open(os.path.join(out, n), "w").close()
    write({"status": "done", "fit": 7, "folder": out, "resume_pdf": "resume.pdf",
           "cover_pdf": "cover.pdf",
           "questions": [] if cmd == "/apply-revise" else [
               "Have you used Docker in production?", "Any Kubernetes experience?"],
           "tracker_row": None if cmd == "/apply-revise" else
           {"company": "Acme", "role": "Eng", "status": "prepared"},
           "memory_updates": json.loads(os.environ.get("FAKE_MEMORY_UPDATES") or "[]"),
           **({"report_md": "## old style report"} if os.environ.get("FAKE_REPORT_IN_RESULT") else {})})
