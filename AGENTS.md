# Agent instructions for Jobarr

Jobarr is a single-user web app and pipeline that cuts the time each job
application takes. Read `PRODUCT.md` for the product and its principles, and
`README.md` for how it is run.

## Check your work

    scripts/verify.sh

It runs every suite: Jobarr pytest (which includes the feed's tests), the
frontend typecheck and build, the `workflow/` tests, and the public-files word
check. It also runs the tests of any add-on present in
`adapters/`. It must end with `verify: all green`.

`.venv/bin/python scripts/check_public.py` checks the tree for personal and
private words. It must print `public check: clean`. Set `JOBARR_CREDIT_NAME` for the
credit lines. For a pre-push hook add `--check-commits <range>` (see the script's
docstring).

## Map

- `jobarr/`: Flask JSON API and domain code.
  - `api.py`, `api_runs.py`, `api_extension.py`, `api_memory.py`, `api_resume.py`,
    `api_applications.py`, `api_settings.py`, `api_profile.py`, `api_setup.py`,
    `api_autopilot.py`, `api_plugins.py`: routes. Most have a small `_err` helper for error replies.
  - `runs.py`, `applications.py`, `memory.py`, `settings.py`, `profile.py`,
    `resume_store.py`, `autopilot.py`: tables in `jobarr.db`.
  - `jd.py`, `jd_fetch.py`, `run_jd.py`: a job's description. `jd.py` picks the text (pasted,
    cached, plug-in); `jd_fetch.py` fetches a feed job's link (board plug-in, JSON-LD, page text)
    and rejects another company's posting; `run_jd.py` reads and replaces a run's inbox text
    (the old file is kept as `.prev`).
  - `jobstate.py`: the state of one job, worked out from its run and autopilot rows.
  - `db.py`: jobs live in the feed's database (`jobs.db`), a second file.
  - `worker.py`, `resume_worker.py`: the headless worker. It runs `claude -p`
    inside `workflow/`.
  - `agent_guard.py`: the read-deny rules and settings flags that keep a Claude
    run inside its work folder, and the environment it starts with.
  - `agent_probe.py`: proves the guard works against the real `claude`. It runs
    inside the claude-code container, costs two short runs, and is never part of
    the tests.
  - `plugins/<board>/`: the five built-in job boards (greenhouse, lever, ashby, workday,
    simplify). Each has `detect`, `fetch` and `job_text`. Core (`feed/poller.py`, `jd.py`,
    `feed/discover.py`) goes through them.
  - `cli.py`: the `jobarr` command (`jobarr feed ...`).
  - `plugins/__init__.py`, `plugin_api.py`: load plug-ins (extra job sources) and the
    only Jobarr names they may use.
- `examples/adapter-demo/`: a complete small adapter. The core tests load it.
  `examples/extension-demo/` is a browser extension skeleton for it, and
  `examples/companion-demo/` a companion (`extends`) add-on.
- `jobarr/ext_contract.py`: the extension API contract (version, features, reply shapes);
  `tests/test_ext_contract.py` drives it through the demo.
- `docs/plugins.md`: the plug-in guide (job boards, extension sites, the reference).
- `frontend/`: React, Vite, TypeScript, Tailwind. No test runner; the check is
  `npm run build`.
- `tests/`: pytest.
- `deploy/`: compose file, Dockerfiles, `QUICKSTART.md`, example config.
- `scripts/`: `setup.sh`, `dev.sh`, `verify.sh`, `check_public.py`,
  `secrets_scan.py`, `seed_local_runs.py`.
- `workflow/`: prompts, commands, `scripts/check.py`, `scripts/compile_tex.py`;
  a run's working directory.
- `jobarr/feed/`: the poller, a sub-package of `jobarr`. `feed/` holds its
  config, docs and requirements.

<!-- old-names -->

The folders `jobhub/` and `jobwatch/` are tiny alias packages. They keep the
old imports and `python -m` commands working. Do not add code to them.

<!-- /old-names -->

## Hard rules

- Never run the worker in tests or by hand in development
  (`python -m jobarr.worker`; the old `python -m jobhub.worker` runs it too).
  It spends Claude usage and, with an adapter that submits, can submit real
  applications.
- Never fabricate resume content or numbers.
- Every write must be reversible (archive, don't delete; keep an event for Undo).
- Personal data stays out of the repo. Put it in `data/`, which git ignores.
- Never ask for or print `.env` values.
- Where an adapter submits an application, it presses Submit once per job and
  never retries it. It never acts on a site on a timer when autopilot is off,
  and never keeps a session alive. Do not weaken these.

## Conventions

- Python: stdlib plus Flask and PyYAML only. SQLite writes that check then
  act run inside `BEGIN IMMEDIATE`.
- Commits: conventional style, e.g. `fix(api): ...`, `feat(frontend): ...`.
  Branches: `fix/...`, `feat/...`. Do not push unless asked.
- An adapter imports only the standard library and `jobarr.plugin_api`.
