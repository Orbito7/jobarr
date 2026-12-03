# Agent Instructions (Claude Code, Codex, any CLI agent)

This repo automates job applications. The master resume lives in Jobarr (Profile › Resume); each run reads a read-only snapshot at `<out folder>/master.tex` (never edit it). The steps every application follows are in `prompts/workflow.md`; resume rules are in `prompts/tailor.md`, cover letter rules in `prompts/cover.md`.

Applications run headless through `.claude/commands/apply-auto.md` (agent-agnostic despite the location), which runs the steps in `prompts/workflow.md`: read the JD, rate the fit, tailor the resume, compile with `python3 scripts/compile_tex.py`, write the cover letter, check the output with `python3 scripts/check.py <out folder>`, and report.

Style constraints that always apply: no fabricated experience, understated tone, no em dashes, one-page tailored resume (the master is a bank and may run longer), LaTeX must compile clean.
