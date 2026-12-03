"""The worker image installs a pinned Claude CLI (see deploy/DEPLOY.md, "Bumping the
Claude CLI"): an unpinned install takes whatever is newest on every rebuild."""

from __future__ import annotations

import re
from pathlib import Path

DOCKERFILE = (Path(__file__).resolve().parents[1] / "deploy" / "Dockerfile.claude").read_text(
    encoding="utf-8")


def test_claude_cli_version_is_pinned():
    assert re.search(r"^ARG CLAUDE_CODE_VERSION=\d+\.\d+\.\d+$", DOCKERFILE, re.M)
    assert "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}" in DOCKERFILE


def test_no_unpinned_claude_cli_install():
    for line in DOCKERFILE.splitlines():
        if "@anthropic-ai/claude-code" in line:
            assert "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}" in line, line
