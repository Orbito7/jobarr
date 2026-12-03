"""Validation for the `result.json` written by jobHunt's headless
`/apply-auto` and `/apply-revise` commands. Stdlib only so the worker can
import it."""

from __future__ import annotations

import json
import os

from .memory import clean_updates

STATUSES = ("done", "skipped", "failed")
KINDS = ("apply", "revise")


class ResultError(Exception):
    """result.json is missing or breaks the contract. The message is shown
    to the user as-is."""


def _check_pdf_name(field: str, value: object) -> None:
    if (
        not isinstance(value, str)
        or not value
        or "/" in value
        or "\\" in value
        or ".." in value
        or not value.endswith(".pdf")
        or value.endswith(".prev.pdf")  # the worker's revise backups
    ):
        raise ResultError(f"{field} must be a plain .pdf filename, got {value!r}")


def validate_result(data: object, *, kind: str, out_folder: str) -> dict:
    """Return `data` (with `questions` defaulted to []) or raise ResultError."""
    if kind not in KINDS:
        raise ValueError(f"unknown result kind {kind!r}")
    if not isinstance(data, dict):
        raise ResultError("result.json must be a JSON object")

    status = data.get("status")
    if status not in STATUSES:
        raise ResultError(f"status must be one of {', '.join(STATUSES)}, got {status!r}")

    fit = data.get("fit")
    if not (status == "failed" and fit is None):
        if not isinstance(fit, int) or isinstance(fit, bool) or not 0 <= fit <= 10:
            raise ResultError(f"fit must be an integer 0-10, got {fit!r}")

    folder = data.get("folder")
    if not isinstance(folder, str) or folder.rstrip("/") != out_folder.rstrip("/"):
        raise ResultError(f"folder is {folder!r}, expected {out_folder!r}")

    for field in ("resume_pdf", "cover_pdf"):
        value = data.get(field)
        if status == "done" or value is not None:
            _check_pdf_name(field, value)

    questions = data.get("questions")
    if questions is None:
        questions = []
    if not isinstance(questions, list) or not all(isinstance(q, str) for q in questions):
        raise ResultError("questions must be a list of strings")
    data["questions"] = questions

    tracker_row = data.get("tracker_row")
    if kind == "apply" and status == "done":
        if not isinstance(tracker_row, dict):
            raise ResultError("tracker_row is required for a done apply result")
        for key in ("company", "role"):
            value = tracker_row.get(key)
            if not isinstance(value, str) or not value.strip():
                raise ResultError(f"tracker_row.{key} must be a non-empty string")
    elif tracker_row is not None:
        raise ResultError(f"tracker_row must be null for a {status} {kind} result")

    if status == "failed":
        error = data.get("error")
        if not isinstance(error, str) or not error.strip():
            raise ResultError("failed result needs an error message")

    # Never fails a run: malformed memory updates are just dropped.
    data["memory_updates"] = (clean_updates(data.get("memory_updates"))
                              if kind == "revise" and status == "done" else [])
    return data


def read_result(repo_path: str, out_folder: str, *, kind: str) -> dict:
    """Read `<repo_path>/<out_folder>/result.json` and validate it."""
    path = os.path.join(repo_path, out_folder, "result.json")
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except FileNotFoundError:
        raise ResultError("no result.json written") from None
    except UnicodeDecodeError:
        raise ResultError("result.json is not valid JSON") from None
    except OSError as e:
        raise ResultError(f"could not read result.json: {e.strerror or e}") from None
    try:
        data = json.loads(text)
    except ValueError:
        raise ResultError("result.json is not valid JSON") from None
    return validate_result(data, kind=kind, out_folder=out_folder)
