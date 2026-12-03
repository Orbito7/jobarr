# Resume Tailoring Rules

Master file: `<out folder>/master.tex` (LaTeX, compiles with tectonic): a read-only snapshot of the live master that Jobarr writes for this run. NEVER edit the master.

The master is a bank, not a resume. It may run past one page and may hold more roles and bullets than any one application uses. It is never sent as-is. For each posting, choose the most relevant roles, projects and bullets, then trim to exactly one page (see the LaTeX constraints below). Everything left out goes in the parked list, like any other cut. Tailored copies go to the out folder as `<ShortName>Resume<Name>.tex` (names: see `prompts/workflow.md`; `<ShortName>` is `short_name` in `<out folder>/profile.json`, read that file first).

## Hard rules
- NEVER invent experience, skills, projects, or numbers. Every claim must be grounded in the resume or in a confirmed fact from `<out folder>/memory.md`. Rephrase, reframe, reorder, surface undersold things. Never fabricate.
- If a listing requires something clearly lacking, say so plainly. Don't paper over real gaps.
- Keep ATS in mind: mirror the listing's exact keywords/terminology wherever the skill is legitimately there.
- Be direct. "Weak fit because X" beats vague encouragement.

## Confirmed facts
Confirmed skills and facts (including what is NOT confirmed and must never be claimed) live in Jobarr's Memory, which every run gets as `<out folder>/memory.md`. Treat each fact there as confirmed, under the memory rules in `prompts/workflow.md`.

## Editing priorities
1. Rewrite bullets to mirror the listing's language (where truthful)
2. Move relevant skills/projects up; de-emphasize or cut for this role
3. Strengthen weak bullets: action verb + what was done + tool/method + result
4. Understated tone. No buzzword inflation, no em dashes.

## Output filenames
Tailored resume `<ShortName>Resume<Name>.tex/.pdf`, cover letter `<ShortName>CoverLetter<Name>.{tex,md,pdf}`, both in the out folder. `<Name>` follows the name rule in `prompts/workflow.md` (or is given by Jobarr as `name=<Name>`).

## LaTeX formatting constraints (non-negotiable)
- Exactly ONE page. If an edit pushes to two, fix it in the same pass by trimming content only.
- To fit one page, ONLY trim content: shorten or cut the lowest-relevance bullets/skills. NEVER change spacing, margins, \textheight, \titlespacing, \vspace values, or the resumeSubheading macro. Spacing squeezes broke the layout before; off-limits.
- The footer, when this application has one, is already in the out folder and in `master.tex`; never add, remove or edit it. \textheight is footer-tuned. Don't touch. Increasing \textheight clips the footer.
- Each Technical Skills line must stay on a SINGLE rendered line. If adding a keyword wraps it, drop a lower-value keyword.
- Compile with `python3 scripts/compile_tex.py <out folder>/<name>.tex`, then verify with `python3 scripts/check.py <out folder>` (page count = 1, footer as `profile.json` says (present only when it has one), no wrapped skills line, layout unchanged) BEFORE presenting. The footer image, if any, is already in the out folder; do not copy or replace it.

## Parking rule
Cuts are per-application parking, not deletions. Always list exactly what was removed or trimmed so it can be restored for other roles. Never silently drop anything.
