"""Keep the headless `claude` runs inside their work folder (audit finding 10).

A run reads untrusted text (job postings, pasted resumes), so a prompt injection
must not be able to read secrets or personal data. Three guards:

- Read deny rules for the places those live. They use the `//` form, which
  Claude Code reads as an absolute path from the filesystem root (a single `/`
  would mean relative to the project).
- `SETTING_FLAGS` makes `claude` load only the project's settings, so rules
  saved in the user's own settings cannot widen what a run may do.
- `agent_env` removes Jobarr's and the feed's own settings (webhooks, password)
  from the environment the run starts with.

Accepted limit: when a tool output is too long, Claude Code saves it to disk under the
user's home folder and hands the run only the first 2 KB. The run cannot read the saved
file (the Read rules deny the home folder), so the rest of that output is not reachable.
"""
from __future__ import annotations

from typing import Mapping

_SECRET_ROOTS = ("home", "root", "config", "logs", "secrets", "adapters", "proc", "etc", "run")
TAILOR_READ_DENY = tuple(f"Read(//{d}/**)" for d in _SECRET_ROOTS + ("data",))
# The resume worker's Claude works in <repo>/out/resume-drafts/<id>, inside the repo like a
# tailoring run, so it gets the same rules. The name stays so callers do not change.
RESUME_READ_DENY = TAILOR_READ_DENY
SETTING_FLAGS = ("--setting-sources", "project")

_DROPPED_PREFIXES = ("JOBARR_", "JOBHUB_", "JOBWATCH_")


def agent_env(environ: Mapping[str, str]) -> dict:
    """A copy of `environ` without the JOBARR_*, JOBHUB_* and JOBWATCH_* keys. Everything else
    stays, CLAUDE_CODE_OAUTH_TOKEN included: with it set, `claude` signs in with it."""
    return {k: v for k, v in environ.items() if not k.startswith(_DROPPED_PREFIXES)}
