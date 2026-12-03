"""The words people read say Jobarr. Old names appear only as fallbacks."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

FILES = [
    "README.md", "AGENTS.md", "PRODUCT.md", "SECURITY.md",
    "deploy/QUICKSTART.md", "deploy/DEPLOY.md", "docs/plugins.md",
    "frontend/index.html",
    "deploy/.env.example",
]

# A line may name an old variable, command, file, YAML section or image.
ALLOWED = (
    "JOBHUB_", "jobhub.db", "jobwatch.db", "python -m jobhub",
    "python -m jobwatch", "jobhub:", "jobapps-jobhub",
)
OPEN, CLOSE = "<!-- old-names -->", "<!-- /old-names -->"


def _hits(path: str) -> list[str]:
    out = []
    inside = False
    for n, line in enumerate((ROOT / path).read_text().splitlines(), 1):
        s = line.strip()
        if path.endswith(".md"):
            if s == OPEN:
                inside = True
                continue
            if s == CLOSE:
                inside = False
                continue
            if inside:
                continue
        if re.search("jobhub", line, re.I) and not any(a in line for a in ALLOWED):
            out.append(f"{path}:{n}: {line.strip()}")
    return out


def test_no_visible_jobhub():
    hits = [h for f in FILES for h in _hits(f)]
    assert not hits, "old name in visible text:\n" + "\n".join(hits)
