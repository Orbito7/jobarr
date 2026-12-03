"""Server fallback for the master resume, run in the claude-code container (it has tectonic):

    python3 -m jobarr.resume load <file> [--source import|dev] [--note TEXT]
    python3 -m jobarr.resume mark-blocks [--no-footer]

Loads a whole .tex file as the new live version (no splice, no allowlist; still compiled and
checked). Used for the migration import and as the emergency path. `mark-blocks` is the one-time
migration that wraps the live version's header and footer in the resume marker lines (`% jobhub:header` and `% jobhub:footer`). Stdlib only."""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

from . import plugins, profile, resume_gate, resume_store, runs
from .resume_tex import TexError, has_blocks, mark_blocks, normalize
from .resume_worker import filled, footer_png


class _ArgError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # no SystemExit: main returns 2
        raise _ArgError(message)


def main(argv: list, *, runner=resume_gate.default_runner, cfg=None) -> int:
    p = _Parser(prog="python3 -m jobarr.resume")
    sub = p.add_subparsers(dest="cmd")
    load = sub.add_parser("load")
    load.add_argument("file")
    load.add_argument("--source", choices=("import", "dev"), default="dev")
    load.add_argument("--note", default="")
    mark = sub.add_parser("mark-blocks")
    mark.add_argument("--no-footer", action="store_true")
    try:
        args = p.parse_args(argv)
        if args.cmd not in ("load", "mark-blocks"):
            raise _ArgError("missing command")
    except _ArgError as e:
        print(f"usage: python3 -m jobarr.resume load <file> [--source import|dev] [--note TEXT]"
              f" | mark-blocks [--no-footer]\n{e}", file=sys.stderr)
        return 2
    if cfg is None:
        from .config import load_config
        cfg = load_config()

    if args.cmd == "mark-blocks":
        return _mark_blocks(cfg, args.no_footer, runner)

    content = normalize(Path(args.file).read_text(encoding="utf-8"))
    plugins.load(cfg)  # stage aliases if the imported master uses an older footer name
    root = resume_store.resume_dir(cfg)
    staging = root / "versions" / ".incoming"
    conn = runs.connect(cfg.runs.runs_db)
    try:
        current = resume_store.live(conn)
        res = resume_gate.run_gate(
            content, base_content=current["content"] if current else content, unlocked=True,
            footer_png=footer_png(cfg), out_dir=staging, runner=runner,
            repo_path=cfg.repo_path)
        if not res["ok"]:
            for problem in res["problems"]:
                print(problem)
            return 1
        try:
            vid = resume_store.add_version(conn, content, source=args.source, note=args.note,
                                           expected_live=current["id"] if current else None)
        except resume_store.Conflict as e:
            print(e)
            return 1
        dest = resume_store.artifact_dir(root, "versions", vid)
        if dest.exists():
            shutil.rmtree(dest)
        staging.rename(dest)
        print(f"loaded v{vid} ({res['pages']} pages)")
        return 0
    finally:
        conn.close()
        shutil.rmtree(staging, ignore_errors=True)


def _mark_blocks(cfg, no_footer: bool, runner) -> int:
    root = resume_store.resume_dir(cfg)
    staging = root / "versions" / ".incoming"
    conn = runs.connect(cfg.runs.runs_db)
    try:
        current = resume_store.live(conn)
        if current is None:
            print("No master resume yet. Load one first.")
            return 1
        if has_blocks(current["content"]):
            print(f"already marked (v{current['id']})")
            return 0
        if not profile.is_complete(profile.get(conn)):
            print("Fill in the Profile first.")
            return 1
        png = footer_png(cfg)
        if png is None and not no_footer:
            print("Upload the footer image on the Profile page first, or run again with --no-footer.")
            return 1
        try:
            marked = mark_blocks(current["content"])
        except TexError as e:
            print(e)
            return 1
        # The live version is unmarked and the new one is marked, so the preambles differ:
        # gate it unlocked (as `load` does), against the live text.
        res = resume_gate.run_gate(
            filled(conn, cfg, marked, footer=png is not None and not no_footer),
            base_content=current["content"], unlocked=True,
            footer_png=None if no_footer else png,
            out_dir=staging, runner=runner, repo_path=cfg.repo_path)
        if not res["ok"]:
            for problem in res["problems"]:
                print(problem)
            return 1
        try:
            vid = resume_store.add_version(conn, marked, source="blocks",
                                           note="Marked the header and footer blocks",
                                           expected_live=current["id"])
        except resume_store.Conflict as e:
            print(e)
            return 1
        dest = resume_store.artifact_dir(root, "versions", vid)
        if dest.exists():
            shutil.rmtree(dest)
        staging.rename(dest)
        print(f"marked v{vid} ({res['pages']} pages)")
        return 0
    finally:
        conn.close()
        shutil.rmtree(staging, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
