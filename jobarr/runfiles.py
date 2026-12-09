"""The files a tailoring run is given in its out folder: profile.json, the filled cover-letter
template, the master snapshot and (when on) the footer image. Stdlib only: the worker imports it."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Optional

from . import plugins, profile
from .resume_tex import FOOTER_FILE, fill, has_blocks

TEMPLATE_REL = Path("prompts") / "letter-template.tex"


AVAILABILITY_FACTS = ("start_date", "notice_period", "school_start", "grad_date")


def profile_json(p: dict, footer: bool) -> str:
    data = {k: p.get(k, [] if k == "links" else "") for k in profile.FIELDS}
    data["footer"] = bool(footer)
    # Facts the application answers may use for availability questions; only the ones set.
    facts = {k: p[k] for k in AVAILABILITY_FACTS if isinstance(p.get(k), str) and p[k].strip()}
    if facts:
        data["availability"] = facts
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def letter_template(template_tex: str, p: dict) -> str:
    esc = profile.tex_escape
    email = esc(p["email"])
    phone = (p.get("phone") or "").strip()
    contact = email + (rf" \textbar{{}} {esc(phone)}" if phone else "")
    signoff = esc(p.get("signoff") or "")
    out = template_tex
    if signoff:
        out = out.replace("CANDIDATE SIGNOFF", signoff)
    else:
        # drop the `\\` that ends the line before it, and the line itself
        out = re.sub(r"[ \t]*\\\\[ \t]*\n[ \t]*CANDIDATE SIGNOFF[ \t]*(?=\n)", "", out)
        out = out.replace("CANDIDATE SIGNOFF", "")
    out = out.replace("CANDIDATE NAME", esc(p["full_name"]))
    out = out.replace("CANDIDATE CONTACT", contact)
    return out


def _remove(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass


NOTES_FILE = "source-notes.md"


def stage(cfg, out_dir: Path, *, p: dict, footer: bool, master_tex: Optional[str],
          notes: Optional[str] = None) -> None:
    """Write the run's files into `out_dir`. Called before the run and again before the
    post-run check, so a run that rewrote them can't change what is checked. `notes`: the
    job's adapter's prompt notes, written as source-notes.md (a stale copy is removed when
    there are none)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    if notes and notes.strip():
        (out_dir / NOTES_FILE).write_text(notes.strip() + "\n", encoding="utf-8")
    else:
        _remove(out_dir / NOTES_FILE)
    (out_dir / "profile.json").write_text(profile_json(p, footer), encoding="utf-8")
    template = Path(cfg.repo_path) / TEMPLATE_REL
    if template.is_file():
        (out_dir / "letter-template.tex").write_text(
            letter_template(template.read_text(encoding="utf-8"), p), encoding="utf-8")
    blocks = master_tex is not None and has_blocks(master_tex)
    if master_tex is not None:
        text = fill(master_tex, profile.render_header(p), footer) if blocks else master_tex
        (out_dir / "master.tex").write_text(text, encoding="utf-8")
    image = profile.footer_path(cfg)
    # An unmarked master may name the image by a plug-in's older name (footer_aliases).
    aliases = plugins.footer_aliases()
    if footer and image.is_file():
        shutil.copyfile(image, out_dir / FOOTER_FILE)
        for name in aliases:
            if master_tex is not None and not blocks:
                shutil.copyfile(image, out_dir / name)
            elif master_tex is not None:
                _remove(out_dir / name)
    else:
        _remove(out_dir / FOOTER_FILE)
        for name in aliases:
            _remove(out_dir / name)
