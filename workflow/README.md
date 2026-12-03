# Jobarr workflow: application pipeline

Job application automation run by a headless Claude Code. Prompts and rules live in the repo.

## One-time setup

The Docker image already has tectonic (LaTeX compiler) and poppler. Skip step 1 if you run Jobarr in Docker.

1. **Outside Docker only**, install tectonic and poppler:
   ```
   brew install tectonic poppler        # Mac
   ```
2. Load your master resume into Jobarr once (in the claude-code container: `python3 -m jobarr.resume load <file> --source import`); after that, edit it on Jobarr's Profile › Resume page.

## Per-application workflow

Applications run from Jobarr: pick a job and queue a run. The worker starts a headless
`/apply-auto` with the job's description, and `/apply-revise` when you send answers or a change request.

Output lands in `out/<slug>/`: `<ShortName>Resume<Name>.pdf`, `<ShortName>CoverLetter<Name>.md/.pdf`, and the JD for reference (the steps are in `prompts/workflow.md`). The tracker lives in Jobarr (its Tracker and Home pages): every headless run saves its row there, and you update the status as you hear back (prepared → applied → OA → interview → offer/rejected).

## Updating the master resume

The master lives in Jobarr, not in this repo: open Jobarr's **Profile › Resume**, press
**Edit**, and either ask Claude in plain words (or paste notes) or edit the text by hand. Nothing
goes live until you review the draft and press **Approve**; **Undo last change** goes back a
step. It is a bank: add every role and bullet you might want, length doesn't matter (see
`prompts/tailor.md`). Each run gets the live version as `<out folder>/master.tex`, and Jobarr
pushes every version to a private backup repo.

Skills you have but don't want as a resume line go in Jobarr's Memory page instead.
Every run gets Memory as `<out folder>/memory.md`, and answers you give in Jobarr
are added to it automatically.

## Checking output

`python3 scripts/check.py <out folder>` checks a tailored folder and prints JSON: page count,
footer image (as the run's `profile.json` says), Technical Skills lines that wrap, layout lines that differ from the run's `master.tex`
or the run's `letter-template.tex`, and lint (em dashes, banned cover-letter phrases, numbers not in
the master, memory or the JD). It needs poppler (`pdfinfo`, `pdfimages`, `pdftotext`). Every run
uses it in place of reading the PDFs. Tests: `pytest -q tests/test_check.py`.
