#!/usr/bin/env python3
"""Test stand-in for `claude -p` on a resume draft (cwd = the draft folder). FAKE_RESUME_MODE:
edit | noop | limit | sleep (FAKE_SLEEP seconds, then edit) | badsummary | preamble | crash
| import | import_empty | import_examples (an import run: needs source.txt; import_empty proposes
no details; import_examples leaves the template's example entries in). FAKE_ENV_OUT=<file>
records the environment keys."""
import json
import os
import re
import sys
import time

BUZZ_LAST = "\\item Entered crew notes into the county road condition log"
NEW = "\\item Set out traffic control for two culvert replacements on county roads."
mode = os.environ.get("FAKE_RESUME_MODE", "edit")
# FAKE_ENV_OUT=<file>: first record this process's environment keys, one per line, sorted.
if os.environ.get("FAKE_ENV_OUT"):
    with open(os.environ["FAKE_ENV_OUT"], "w") as f:
        f.write("\n".join(sorted(os.environ)) + "\n")
print(json.dumps({"type": "system", "subtype": "init"}), flush=True)


def edit():
    with open("draft.tex", encoding="utf-8") as f:
        text = f.read()
    i = text.index(BUZZ_LAST)
    j = text.index("\n", i) + 1
    with open("draft.tex", "w", encoding="utf-8") as f:
        f.write(text[:j] + NEW + "\n" + text[j:])


def summary(data):
    with open("summary.json", "w", encoding="utf-8") as f:
        f.write(data if isinstance(data, str) else json.dumps(data))


if mode in ("import", "import_empty", "import_examples"):
    if not os.path.exists("source.txt"):
        sys.exit(4)
    with open("draft.tex", encoding="utf-8") as f:
        text = f.read()
    text = text.replace("Replace this bullet with what you did and the result it had.",
                        "Built a status page that reports form delivery failures.")
    if mode != "import_examples":  # a full import replaces every example entry
        for old, new in (("Example Company", "Acme Corp"), ("Example University", "Sample University"),
                         ("Example Project", "Status Page"), ("Example Role", "Developer")):
            text = text.replace(old, new)
        text = re.sub(r"Replace this[^\n}]*", "Built a thing that works.", text)
    with open("draft.tex", "w", encoding="utf-8") as f:
        f.write(text)
    details = ({"full_name": "", "email": "", "phone": "", "links": []} if mode == "import_empty" else
               {"full_name": "Jordan Avery", "email": "jordan.avery@example.com",
                "phone": "555-010-0199", "links": ["https://example.com", "javascript:x"]})
    summary({"title": "Imported a resume", "details": details,
             "skipped": [{"text": "Hobbies: hiking", "reason": "No place for it."}]})
    print(json.dumps({"type": "result", "subtype": "success", "result": "done"}), flush=True)
    sys.exit(0)

skipped = []
if os.path.exists("facts.md"):
    m = re.search(r"\[m(\d+)\]", open("facts.md", encoding="utf-8").read())
    if m:
        skipped = [{"fact_id": int(m.group(1)), "reason": "Not worth a resume line."}]

if mode == "limit":
    print(json.dumps({"type": "result", "is_error": True,
                      "result": "You've hit your limit \u00b7 resets 3pm (America/Los_Angeles)"}), flush=True)
    sys.exit(1)
if mode == "crash":
    sys.stderr.write("fatal: something broke\n")
    sys.exit(3)
if mode == "sleep":
    time.sleep(float(os.environ.get("FAKE_SLEEP", "30")))
if mode in ("edit", "sleep", "badsummary"):
    edit()
if mode == "preamble":
    with open("draft.tex", encoding="utf-8") as f:
        text = f.read()
    with open("draft.tex", "w", encoding="utf-8") as f:
        f.write("\\documentclass{article}\n" + text)
summary("nope" if mode == "badsummary" else
        {"title": "Add a traffic control bullet", "skipped": skipped})
print(json.dumps({"type": "result", "subtype": "success", "result": "done"}), flush=True)
