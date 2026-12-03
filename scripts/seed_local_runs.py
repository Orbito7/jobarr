"""Seed mock runs into a LOCAL runs DB so the Runs pages can be previewed.

    JOBARR_CONFIG=config.local.yml .venv/bin/python scripts/seed_local_runs.py
    JOBARR_CONFIG=config.local.yml .venv/bin/python scripts/seed_local_runs.py --clear

An adapter may ship its own seed script for jobs from its source (it reuses the
done run's out folder seeded here).

Writes only to the configured runs_db and runs_dir. Mock rows are marked with
inbox_relpath "mock/..." so --clear removes exactly them. The done run points
at an existing out/ folder (read-only) so its PDF buttons work. Refuses
to run unless JOBARR_CONFIG names a *local* config.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jobarr import runs  # noqa: E402
from jobarr.config import load_config  # noqa: E402

REPORT = """## Fit Rating: 8/10
Strong match on backend services and data pipelines; light on streaming.
- Python and SQL line up with the data platform team
- No production Kafka

**Chosen name:** Hooli / SWE

## Change summary
| Current line | Revised line |
|---|---|
| Built CI pipelines | Rebuilt GitHub Actions CI, cutting build time |
| Wrote nightly data jobs | Built Python ETL jobs loading a Postgres warehouse |

## Quick Wins
- Moved backend bullets to the top
- Rewrote the summary for data focus

## Honest notes
- No production **Kubernetes** experience claimed; coursework only
- The posting asks for Go; the resume does not mention it

## Parked items
- Hackathon project left out for space

## Confirmation questions
1. Warehouse migration lead?
2. 40% figure?
"""


def _log(path: Path, lines: list[str], finished: bool) -> None:
    events = [{"type": "assistant", "message": {"content": [{"type": "text", "text": t}]}} for t in lines]
    if finished:
        events.append({"type": "result", "subtype": "success"})
    path.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")


def main() -> int:
    cfg_name = os.environ.get("JOBARR_CONFIG") or os.environ.get("JOBHUB_CONFIG", "")
    if "local" not in Path(cfg_name).name:
        print("Refusing: set JOBARR_CONFIG to your local config (e.g. config.local.yml).")
        return 1
    cfg = load_config(cfg_name)
    runs_dir = Path(cfg.runs.runs_dir)
    runs_dir.mkdir(parents=True, exist_ok=True)
    conn = runs.connect(cfg.runs.runs_db)

    old = [r["id"] for r in conn.execute("SELECT id FROM runs WHERE inbox_relpath LIKE 'mock/%'")]
    for rid in old:
        for suffix in (".result.json", ".jsonl", ".stderr"):
            (runs_dir / f"{rid}{suffix}").unlink(missing_ok=True)
    conn.execute("DELETE FROM runs WHERE inbox_relpath LIKE 'mock/%'")
    if "--clear" in sys.argv:
        print(f"Removed {len(old)} mock run(s).")
        return 0

    # Link the done run to a real local feed job, so Jobs shows "Open run".
    job = None
    try:
        import sqlite3

        jw = sqlite3.connect(cfg.db_path)
        job = jw.execute(
            "SELECT ats, company, job_id FROM jobs WHERE status='active' ORDER BY first_seen DESC LIMIT 1"
        ).fetchone()
    except Exception:
        pass

    now = datetime.now(timezone.utc)
    ts = lambda mins: (now - timedelta(minutes=mins)).isoformat(timespec="seconds")  # noqa: E731
    rows = [
        # status, company, title, out_folder, fit, error, age_min, job
        ("done", "Hooli", "Software Engineer Intern", "out/hooli-swe", 8, None, 90, job),
        ("running", "Pied Piper", "Gameplay Programmer Intern", "out/mock-piedpiper", None, None, 3, None),
        ("queued", "Globex", "Junior Firmware Engineer", "out/mock-globex", None, None, 1, None),
        ("skipped", "Initech", "Application Support Analyst", "out/mock-initech", 3, None, 300, None),
        ("failed", "Umbrella", "Digital Logistics Intern", "out/mock-umbrella", None,
         "tectonic exited 1: undefined control sequence in JordanResumeUmbrellaDLI.tex", 600, None),
    ]
    ids = {}
    for status, company, title, out, fit, error, age, j in rows:
        cur = conn.execute(
            "INSERT INTO runs (batch_id, kind, inbox_relpath, out_folder, company, title,"
            " job_ats, job_company, job_id, status, fit, error, created_at, started_at, finished_at)"
            " VALUES (NULL,'apply',?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (f"mock/{company.lower()}.txt", out, company, title,
             j[0] if j else None, j[1] if j else None, j[2] if j else None,
             status, fit, error, ts(age),
             ts(age - 1) if status != "queued" else None,
             ts(age - 15) if status in ("done", "skipped", "failed") else None),
        )
        ids[status] = cur.lastrowid

    results = {
        "done": {
            "status": "done", "fit": 8, "verdict": "strong match",
            "folder": "out/hooli-swe",
            "resume_pdf": "JordanResumeHooliSWE.pdf",
            "cover_pdf": "JordanCoverLetterHooliSWE.pdf",
            "report_md": REPORT,
            "questions": [
                "Did you lead the warehouse migration, or contribute to it?",
                "Is the 40% build-time reduction from the CI rework accurate?",
            ],
            "tracker_row": {"company": "Hooli", "role": "Software Engineer Intern",
                            "posting_id_or_url": "https://hooli.net/careers"},
        },
        "skipped": {
            "status": "skipped", "fit": 3, "verdict": "probably not worth the time",
            "folder": "out/mock-initech", "resume_pdf": None, "cover_pdf": None,
            "report_md": "## Fit Rating: 3/10\nMostly helpdesk and ticket triage; little engineering.\n"
                         "- No overlap with cloud or backend work\n- Fixed on-site shifts",
            "questions": [], "tracker_row": None,
        },
        "failed": {
            "status": "failed", "fit": None, "verdict": None,
            "folder": "out/mock-umbrella", "resume_pdf": None, "cover_pdf": None,
            "questions": [], "tracker_row": None,
            "error": "tectonic exited 1: undefined control sequence in JordanResumeUmbrellaDLI.tex",
        },
    }
    for status, data in results.items():
        (runs_dir / f"{ids[status]}.result.json").write_text(json.dumps(data), encoding="utf-8")

    _log(runs_dir / f"{ids['done']}.jsonl",
         ["Reading the job description", "Fit rating: 8/10", "Tailoring resume", "Compiled both PDFs"], True)
    _log(runs_dir / f"{ids['running']}.jsonl",
         ["Reading the job description", "Fit rating: 7/10, continuing", "Tailoring resume"], False)
    _log(runs_dir / f"{ids['failed']}.jsonl",
         ["Reading the job description", "Compiling resume", "tectonic failed, see stderr"], True)

    print(f"Seeded {len(rows)} mock runs: " + ", ".join(f"{k} #{v}" for k, v in ids.items()))
    if job is None:
        print("(No local feed job found, so the done run isn't linked to a Jobs row.)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
