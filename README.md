<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/banner-light.svg" />
    <img alt="Jobarr. Self-hosted job application pipeline. Tailors resumes from your own bank." src="docs/assets/banner-dark.svg" width="100%" />
  </picture>
</p>

<p align="center">
  <a href="#set-up">Quick Start</a> ·
  <a href="#how-it-works">How It Works</a> ·
  <a href="#the-job-feed">Job Feed</a> ·
  <a href="#plug-ins">Plug-ins</a> ·
  <a href="#security">Security</a>
</p>

<p align="center">
  <a href="LICENSE"><img alt="License: AGPL-3.0" src="https://img.shields.io/badge/License-AGPL--3.0-blue?style=flat" /></a>
  <a href="#set-up"><img alt="Docker Compose" src="https://img.shields.io/badge/Docker-Compose-2496ED?style=flat&logo=docker&logoColor=white" /></a>
  <a href="https://ko-fi.com/orbito7"><img alt="Support on Ko-fi" src="https://img.shields.io/badge/Support_on_Ko--fi-FF5E5B?style=flat&logo=ko-fi&logoColor=white" /></a>
</p>

# Jobarr

Jobarr helps you apply to jobs faster without making things up. You paste a job
description. Claude reads it, picks the right parts of your resume bank, and
writes a one-page resume and a cover letter as PDFs. You read a short report
and decide. A tracker records what you did. It runs on your own machine in
Docker, and your data stays in one folder.

It will not do two things. It never invents experience or numbers. On its own it
never submits an application. Only a plug-in that you install can do that (see
"Plug-ins").

## See it

<p align="center">
  <img alt="A Jobarr run report: fit rating, honest notes, questions to confirm, and resume and cover letter PDF links." src="docs/assets/screenshot-run-detail.png" width="100%" />
</p>

<table>
  <tr>
    <td width="64%">
      <img alt="The Jobs page with the optional feed on: new postings with skill-match and red-flag badges." src="docs/assets/screenshot-jobs-feed.png" />
    </td>
    <td width="36%">
      <img alt="Jobarr on a phone, with the mobile navigation bar visible." src="docs/assets/screenshot-mobile.png" />
    </td>
  </tr>
</table>

<sub>Screenshots use sample data from `scripts/seed_local_runs.py`.</sub>

## What you need

- Docker with Compose v2 (check with `docker compose version`).
- git.
- A Claude subscription with Claude Code.
- Linux, macOS, or Windows with WSL2.

## Set up

The full guide is [`deploy/QUICKSTART.md`](deploy/QUICKSTART.md). The steps are:

1. Install the tools above. On Windows, work inside WSL2, in its own Linux
   folders and not under `/mnt/c`.
2. Clone the repo and enter it: `git clone https://github.com/Orbito7/jobarr`, then `cd jobarr`.
3. Run `scripts/setup.sh`. It asks for a password and writes `.env` and the
   `data/` folders.
4. Start it: `docker compose -f deploy/compose.yaml --env-file .env up -d --build --remove-orphans`.
5. Sign in to Claude once:
   `docker compose -f deploy/compose.yaml --env-file .env exec claude-code claude`.
   Type `/login`, follow the prompts, then type `/exit`.
6. Open http://localhost:5050, log in, and follow the "Get set up" card on Home.
   It has three steps: Sign in to Claude, Add your resume and details, then
   Try it on a job.

## How it works

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/how-it-works-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/how-it-works-light.svg" />
    <img alt="How Jobarr works. 01 Find or paste, then 02 Prepare (guarded claude-code worker), then 03 Review &amp; PDFs, then 04 Track &amp; Memory. Only the claude-code worker sends job text and resume content out of your machine, to Claude through your login." src="docs/assets/how-it-works-dark.svg" width="100%" />
  </picture>
</p>

1. You paste a job description (Intake page), or pick a job from the feed.
2. You press Prepare. A headless Claude run reads the description and your resume
   bank. It builds a one-page resume and a cover letter. A check script
   tests the result (page count and similar rules).
3. You review the report: the fit rating, what changed, honest notes, and any
   questions. When an adapter applies for you (autopilot), a job that is a poor fit is
   skipped unless you say "Tailor anyway".
4. The Tracker records the application. Every status change is kept as an event,
   so you can undo it.
5. Memory keeps your answers to repeated questions, so you are asked once.

You download the PDFs and apply yourself.

## The job feed

The feed is optional and off by default. It polls company job boards on a timer
and lists new postings on the Jobs page. To turn it on, add `--profile feed` to
the start command:

    docker compose -f deploy/compose.yaml --env-file .env --profile feed up -d --build --remove-orphans

Setup copied example files into `data/config/`. Edit `filters.yml` (which jobs
show up) and `companies.yml` (which companies to watch). It polls every 30
minutes unless you set `POLL_INTERVAL` in `.env`.

## Your data

Everything you create is in `data/` inside the repo, and it is not in git: the
databases, your config, the resumes and letters, the Claude login and the logs.
Back up `data/` and `.env`.

What leaves your machine:

- The Claude runs. Job text and your resume content go to Claude through your login.
- With the feed on, requests to the job boards it polls.
- Any webhook you set (`JOBARR_FEED_WEBHOOK` or `JOBARR_PRIVATE_WEBHOOK` in `.env`).
- The resume backup remote, after you set one up (`resume_backup_remote` under
  `jobarr:` in your config, plus a deploy key in `data/secrets/`).

## What it costs

It uses your Claude subscription. There is no other fee. Each Prepare is one or
more Claude runs, and they count against your plan. The Settings page has "Tailor
at once", which sets how many runs go at the same time (1 to 4). A lower number
uses your plan more slowly. When Claude says you hit the usage limit, the worker
waits for the reset and tries again.

## Plug-ins

A plug-in adds a job site. It is a Python package that brings in jobs from that
site. The five job boards that Jobarr reads (Greenhouse, Lever, Ashby, Workday and
Simplify) are built-in plug-ins. You can add more: put the folder in `data/adapters`
(or the folder `JOBARR_PLUGINS_SRC` names) and restart. A plug-in can also fill and
submit applications on its site, for example through a browser extension that it ships.

If a plug-in submits, these rules apply. Submit is pressed once for each job and
is never retried. A job that autopilot cannot finish, or whose check found
warnings, is held and waits for you. A warning hold waits until you click
"Looks fine". No plug-in that submits ships in this repo.

The guide is [`docs/plugins.md`](docs/plugins.md). It is written so that you can hand
it to an AI coding tool. Working examples: an add-on in `examples/adapter-demo/`, a
companion in `examples/companion-demo/` and a browser extension in `examples/extension-demo/`.

## Updating

    git pull
    docker compose -f deploy/compose.yaml --env-file .env up -d --build --remove-orphans

Add `--profile feed` if you use the feed. Your `data/` folder is not touched.
To run it on a home server, or to roll back, see [`deploy/DEPLOY.md`](deploy/DEPLOY.md).

## Security

This runs an AI agent on job descriptions from the internet, on your machine,
with your Claude login. A hostile posting could try to steer it.

- A run cannot edit the workflow files, prompts, scripts or your resume, and it
  has no web tools.
- Its read rules deny the home folder, `/data`, `/config`, `/logs`, `/secrets`
  and other system paths (`jobarr/agent_guard.py`). Its environment drops
  Jobarr's own settings, such as the password.
- It can read your resume bank and the job text, because the work needs them.
- The dashboard binds to `127.0.0.1` by default. Never forward its port on a router.

See [`SECURITY.md`](SECURITY.md) for the details and what is not covered.

## Installs from before the rename

<!-- old-names -->

Jobarr was called jobhub, and its feed was called jobwatch. An install from
before the rename keeps working with its old names. The `JOBHUB_` and
`JOBWATCH_` settings, the `jobhub:` and `jobwatch:` config sections, the
`jobhub.db` and `jobwatch.db` files and the `python -m jobhub` command are
still read. New installs should use the new names. `deploy/DEPLOY.md` has the
one-time steps for moving to the new service and image names.

<!-- /old-names -->

## Support

If Jobarr saved you time or helped you land an offer, you can support it on Ko-fi:

[![Support on Ko-fi](https://img.shields.io/badge/Support_on_Ko--fi-FF5E5B?style=flat&logo=ko-fi&logoColor=white)](https://ko-fi.com/orbito7)

## Licence

AGPL-3.0. See `LICENSE`.

Made by Abhinav Badesha.
