# Product

## Platform

web

## Users

One person on their own machine. They apply to many jobs and want each application to take less time. They use Jobarr on a desktop, and on a phone when they reach it over a private network. Treat it as single-user. Avoid choices that would make adding users later painful, without building for them now.

## Product Purpose

Jobarr cuts the time each job application takes. It takes a job description, from a job feed or pasted in, and queues a headless Claude run (Prepare). The run tailors the person's resume bank into a one-page resume and a cover letter, as PDFs to preview and download. Success means less time per application without ever fabricating experience.

## Positioning

It is a personal pipeline, not a job board. By itself it stops at the PDFs and a report, and the person applies. An adapter can add a job site and can fill and submit applications on that site. Adapters are optional add-ons. No adapter that submits ships in this repo.

## Operating Context

- Runs in Docker on one machine, as three services: Jobarr (the web app), a `claude-code` worker, and an optional feed poller. The dashboard binds to localhost by default and is never meant for the public internet.
- Typical flow: browse the feed or paste a job description, then Prepare (one job or several). Watch the run go queued, running, then done, skipped or failed. Read the fit rating, the change summary, the honest notes and the confirmation questions. Answer the questions in Jobarr. Answers are saved to Memory and never asked again. Then download the PDFs and apply, or let an adapter do it.
- Several runs can tailor at once. The "Tailor at once" setting is 1 to 4. Hitting the Claude usage limit requeues a run and waits for the reset instead of failing it.
- When an adapter applies for the person, a job it cannot finish is held, with a plain reason and the step where it stopped. It carries on with the rest. The person can open the posting, try again, mark it applied, or remove it. A hold caused by check warnings waits until the person clicks "Looks fine".
- Pages: Login, Home (with a setup checklist), Jobs, Saved, Intake, Runs, Run detail, Tracker, Memory, Profile, Settings.

## Capabilities and Constraints

- React + Vite + TypeScript + Tailwind SPA (`frontend/`), served by a Flask JSON API under `/api/`.
- The frontend makes no external network calls: no CDN and no web fonts (it uses a system font stack).
- Login is required, because a button can start Claude on the machine.
- Writes are limited and safe: job description intake files (and edits to a run's description, with the old text kept), job user status, the Memory answer bank, the profile and resume versions, and the applications table in Jobarr's DB. Every status change is an event that can be undone, and Remove from Tracker has Undo.
- Heuristic badges come from `filters.yml`: skill-match (include patterns) and red-flag (exclude patterns, with the matched phrase shown).
- Plug-ins are Python packages that Jobarr loads at start (`docs/plugins.md`). The job boards are built-in plug-ins, and a user can add more. A plug-in can ship a browser extension. It acts in the person's own logged-in browser, never in a server-side browser. It does not evade bot protection, never acts on a site on a timer when autopilot is off, and never keeps a session alive. It presses Submit once and never retries it.
- A tailoring run reads untrusted job text. Rules limit what a run can read and write outside its work folder (`jobarr/agent_guard.py`); SECURITY.md says what they do not cover.

## Evidence on Hand

Real data only: feed postings, the applications table, and run results (fit rating, reports, PDFs). There are no testimonials or marketing claims, and none should be invented.

## Product Principles

1. Never fabricate. Resume content comes only from the person's own bank, and no number is invented. Honest notes and confirmation questions get prominent display, not a hiding place.
2. Keep the person in control. On its own Jobarr never submits an application. Where an adapter submits, Submit is pressed once and never retried. A held job waits for the person, and, in an adapter's autopilot flow, a low-fit skip stays a skip unless the person says "Tailor anyway".
3. Make every step glanceable on a phone and efficient on a desktop. Neither is the "real" version.
4. Fire and forget: queue work, leave, and come back to clear results.
5. Never lose data. Every write is reversible.
6. Personal data stays in the person's data folder. It never goes into the repo.

## Accessibility & Inclusion

No specific needs. Meet a reasonable WCAG AA baseline: contrast, touch targets usable on a phone, and keyboard support on desktop.
