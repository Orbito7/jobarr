"""The extension API contract: the version, the features, and the JSON shape of each reply
under `/api/ext` (docs/plugins.md, "The extension API contract").

- `API` is the major version, sent as `api` in `GET /api/ext/ping`. It changes only when a
  route is removed or a reply loses or changes a field. An extension that finds another `api`
  stops and asks the user to update.
- `FEATURES` are the parts added after version 1 first shipped, sent as `features` in the ping.
  A feature is never taken away within one `api`. An extension checks for the ones it uses and
  warns, instead of failing later, when Jobarr is older.
- `SHAPES` are the fields each reply always has. Replies may carry more fields; a client must
  ignore fields it does not know.

Stdlib only. Add-on tests may use `problems(name, body)` to check a reply. Run
`python -m jobarr.ext_contract` to print the contract as JSON (for an extension's own tests).
"""

from __future__ import annotations

import json
import sys

API = 1

FEATURES = (
    "autopilot_settings",  # ping.autopilot_settings: submit_when_ready and daily_limit
    "claim",               # POST <source>/queue/<job_id>/claim before Submit
    "progress",            # POST <source>/queue/<job_id>/progress
    "held_questions",      # a held_up report may list the form's open questions
    "answers",             # GET <source>/answers/<job_id>
    "daily_limit",         # queue.limit, and claim answers 409 when the limit is reached
    "next_run_id",         # queue.next.run_id: the ready run to name in the claim
)

# The steps an extension names in POST <source>/queue/<job_id>/progress (`step`), in order.
# Other words are accepted and shown as they are.
PROGRESS_STEPS = ("open", "answers", "fill", "check", "submit")
# Seconds without a progress report after which the screens call an apply "stuck".
STUCK_AFTER_S = 90
# queue.waiting[].state: why a job is listed but not offered as `next` yet.
WAITING_STATES = ("tailoring", "answering", "retry_wait")

STR, INT, BOOL = "str", "int", "bool"
_TYPES = {STR: str, INT: int, BOOL: bool, "dict": dict, "list": list}

# A shape maps each field to a type name, a type name ending in "?" (may be null), a nested
# shape (a dict), a nested shape that may be null ({"?": shape}) or a list of items ([shape]).
STATE = {"state": STR, "run_id": "int?", "open_questions": BOOL, "warnings": BOOL}
ITEM = {"source": STR, "job_id": STR, "posting_id": STR, "company": STR, "ref": "str?",
        "title": STR, "organization": STR}
WAITING = {**ITEM, "state": STR}
NEXT = {**ITEM, "requested_at": STR, "label": STR, "url": STR, "attempts": INT,
        "run_id": "int?"}

SHAPES = {
    "error": {"ok": BOOL, "error": STR},
    "ping": {"ok": BOOL, "api": INT, "features": [STR], "sources": [STR],
             "autopilot_settings": {"submit_when_ready": STR, "daily_limit": INT}},
    "postings": {"ok": BOOL, "job_id": STR, "posting_id": STR, "title": STR,
                 "organization": STR, "sent": BOOL, "state": STATE, "requested_at": "str?"},
    "jobs": {"ok": BOOL, "jobs": "dict"},
    "ready": {"ok": BOOL, "jobs": [{"job_id": STR, "posting_id": STR, "title": STR,
                                    "organization": STR, "state": STATE}]},
    "answers": {"ok": BOOL, "answers": [{"question": STR, "answer": STR}]},
    "queue": {"ok": BOOL, "next": {"?": NEXT}, "waiting": [WAITING], "needs_answers": [ITEM],
              "held_up": [ITEM], "stopped": [ITEM],
              "limit": {"applied_24h": INT, "max": INT, "reached": BOOL}},
    "claim": {"ok": BOOL, "source": STR, "job_id": STR, "run_id": INT},
    "progress": {"ok": BOOL},
    "report": {"ok": BOOL, "job_id": STR, "posting_id": STR, "status": "str?"},
}

# What the extension sends.
REQUESTS = {
    "claim": {"run_id": INT, "requested_at": STR},
    "progress": {"step": STR, "detail": STR},
    "report": {"result": STR, "requested_at": "str?", "error": "str?", "step": "str?",
               "final": "bool?", "questions": "list?"},
}
REPORT_RESULTS = ("applied", "failed", "cancelled", "held_up")


def _check(shape, value, path: str, out: list) -> None:
    if isinstance(shape, list):
        if not isinstance(value, list):
            out.append(f"{path}: expected a list")
            return
        for i, v in enumerate(value):
            _check(shape[0], v, f"{path}[{i}]", out)
    elif isinstance(shape, dict) and set(shape) == {"?"}:
        if value is not None:
            _check(shape["?"], value, path, out)
    elif isinstance(shape, dict):
        if not isinstance(value, dict):
            out.append(f"{path}: expected an object")
            return
        for k, sub in shape.items():
            if k not in value:
                out.append(f"{path}.{k}: missing")
            else:
                _check(sub, value[k], f"{path}.{k}", out)
    else:
        name = shape.rstrip("?")
        if value is None:
            if not shape.endswith("?"):
                out.append(f"{path}: is null")
            return
        want = _TYPES[name]
        if not isinstance(value, want) or (want is int and isinstance(value, bool)):
            out.append(f"{path}: expected {name}")


def problems(name: str, body) -> list[str]:
    """What a reply named `name` (a key of SHAPES) lacks: [] when it keeps the contract."""
    out: list = []
    _check(SHAPES[name], body, name, out)
    return out


def as_json() -> dict:
    return {"api": API, "features": list(FEATURES), "replies": SHAPES, "requests": REQUESTS,
            "report_results": list(REPORT_RESULTS), "progress_steps": list(PROGRESS_STEPS),
            "stuck_after_s": STUCK_AFTER_S, "waiting_states": list(WAITING_STATES)}


if __name__ == "__main__":
    json.dump(as_json(), sys.stdout, indent=2)
    sys.stdout.write("\n")
