# Security

This page says what protects you, which file does it, and what it does not
cover. Read the "not covered" lines too. Where a line says "not tested", no
test in this repo checks it.

## What a run is

A run is the Claude Code command-line tool working in one folder, on a job
description that came from the internet. Anyone who writes a job post can write
text that tries to steer the run. So treat the job text as untrusted. The rules
below limit what a steered run can do. They are rules for a tool that a language
model uses. They are not a sandbox.

## What a tailoring run can use

`ALLOWED_TOOLS` in `jobarr/worker.py` is the list:

- `Read`, `Write`, `Edit`, `Glob` and `Grep`.
- `Bash(python3 scripts/compile_tex.py:*)` and `Bash(python3 scripts/check.py:*)`.
  The two workflow scripts.
- `Bash(pdfinfo:*)`, `Bash(mkdir:*)` and `Bash(ls:*)`. Each allows that command
  with any arguments.

Not covered:

- The Read denies below cover the Read tool. They are not rules for `Bash(ls:*)`,
  `Bash(pdfinfo:*)` or `Bash(mkdir:*)`. A steered run can call these with a path
  outside its folder. `ls` can list names and `pdfinfo` can read the information
  of a PDF file. Their reach is whatever the container's file permissions allow.
- `jobarr/agent_probe.py` tests the Read tool, and it checks that Grep does not
  return a canary file. It does not try `ls`, `pdfinfo` or `mkdir`.
- The run uses `--permission-mode acceptEdits` (`build_command` in
  `jobarr/worker.py`). The Write and Edit tools can change any file in the
  working folder except the protected list below. Jobarr does not test the limits
  that Claude Code itself puts on edits outside that folder.

## What a tailoring run cannot use or write

`disallowed_tools()` in `jobarr/worker.py` builds the list:

- `WebFetch` and `WebSearch`. The run has no web tools.
- `Bash` with `rm`, `rmdir`, `mv`, `sed` or `touch`.
- Edit and Write on `_PROTECTED`: `./resume/**`, `./prompts/**`, `./.claude/**`,
  `./scripts/**`, `./tests/**`, `./docs/**`, `./jobs/**`, `./.git/**`,
  `AGENTS.md`, `CLAUDE.md`, `README.md`, `.gitignore`, and
  inside `./out/`: `master.tex`, `profile.json`, `letter-template.tex`,
  `footer.png` (plus any names a plug-in lists) and `source-notes.md`.

These stop a run from changing the scripts and instructions that later runs and
the worker use. Not covered: a run can still write other files in the working
folder, including its own `.tex` and notes. It can run `python3
scripts/compile_tex.py`, which compiles a file it wrote. The compile step is
limited as described under "What LaTeX the compile step accepts".

## What a tailoring run cannot read

Three things, all in `jobarr/agent_guard.py`:

- Read denies for `//home`, `//root`, `//config`, `//logs`, `//secrets`,
  `//adapters`, `//proc`, `//etc`, `//run` and `//data`
  (`TAILOR_READ_DENY`, added to that list).
- `--setting-sources project` (`SETTING_FLAGS`). Claude loads only the project's
  settings. Rules you saved in your own Claude settings do not apply to a run.
- A cleaned environment (`agent_env`). The run starts without any `JOBARR_*`, `JOBHUB_*` or
  `JOBWATCH_*` variable, so it has no Jobarr password, no secret key and no
  webhook. `jobarr/worker.py` and `jobarr/resume_worker.py` start Claude with it.

Not covered:

- The denies are paths inside the shipped containers. They hold only in those
  containers. If you run the worker outside them, `/data` and the rest mean
  other folders, and your own files are not protected.
- The Claude login token stays in the run's environment. If you set
  `CLAUDE_CODE_OAUTH_TOKEN`, `agent_env` keeps it, because the run needs it to
  sign in. The Read deny on `//proc` blocks `/proc/self/environ` for the Read
  tool (the probe tries it). Other ways to print the environment are not tested.
  The login files in `/home/claude` are under a denied path for the Read tool.
- The run can read your resume bank and the job text. The work needs them.
- When a tool result is too long, Claude Code saves it under the home folder and
  gives the run the first part only. The run cannot read the rest
  (`jobarr/agent_guard.py`, "Accepted limit").

To check the guard on your install, see "Check the agent guard on your install"
in [`deploy/DEPLOY.md`](deploy/DEPLOY.md). It runs `jobarr/agent_probe.py`.

## Resume-import and resume-draft runs

These runs have their own flags, in `agent_argv` in `jobarr/resume_import.py`:

- Allowed: `Read`, `Write` and `Edit` only.
- Denied: `Bash`, `WebFetch`, `WebSearch`, `Glob`, `Grep`, `Task` and
  `NotebookEdit`, and the same Read denies as above (`RESUME_READ_DENY`).
- The same `--setting-sources project` and the same cleaned environment
  (`jobarr/resume_worker.py` starts it with `agent_env`).
- The run works in its own folder under `out/`.

Not covered: there are no Edit or Write denies for these runs. They can change any
file the Write and Edit tools reach in their folder. The text they read is your
pasted resume, which may come from a file you did not write.

## What LaTeX the compile step accepts

A tailored resume is compiled by `workflow/scripts/compile_tex.py`. It takes one
`.tex` file directly inside a folder under `out/` and runs `tectonic --untrusted`
with fixed flags. The tailoring run cannot run `tectonic` itself. Before it
compiles, the script refuses (exit code 2) a file or folder that:

- uses a command in `BANNED` (file and code-building commands such as
  `\include`, `\openin`, `\openout`, `\read`, `\catcode`, `\csname`, `\special`,
  `\verbatiminput`);
- uses a command that is not in `BASE_COMMANDS` or in the folder's own
  `master.tex` and `letter-template.tex` (`allowed_commands`);
- loads a package that is not in `BASE_PACKAGES` or loaded by those two files
  (`allowed_packages`);
- has a path that starts with `/` or `~/`, or contains `../`
  (`tex_problems`);
- sits in a folder that holds a link, a file of a type not in `ALLOWED_SUFFIXES`,
  or a file named `glyphtounicode*` (`folder_problems`).

Not covered: this is a check of the text, not a sandbox. Its own header says
`--untrusted` still reads absolute paths, so the refusal is what stops that. A
way to read a file that the lists miss would get through. A timeout of 180
seconds ends a compile that hangs.

## The web page and the extension key

- The page has one password, `JOBARR_PASSWORD`. With it set, every `/api/` route
  except login, logout and session needs a signed session cookie
  (`jobarr/auth.py`). A wrong password waits one second and fails. There is no
  lockout and no second factor.
- The cookie is `HttpOnly` and `SameSite=Lax`. It has the `Secure` flag only if
  you set `JOBARR_COOKIE_SECURE=1`. The page speaks plain HTTP. On a network you
  do not trust, put it behind a VPN or a TLS proxy of your own.
- Without a password the app is open and starts no runs. The app will not
  start on a non-local address without a password and a secret
  (`jobarr/__main__.py`).
- The extension routes under `/api/ext/` do not use the password. They use the
  extension key, `JOBARR_EXTENSION_KEY`, sent as a bearer token
  (`jobarr/api_extension.py`; the password gate in `jobarr/auth.py` skips this
  prefix). With no key set they answer 503. Anyone who has the key can queue runs,
  so keep it as private as the password.
- The page is for your own machine or a private network. By default it listens on
  `127.0.0.1` (`deploy/compose.yaml`, `JOBARR_PUBLISH`). Do not port-forward it.

## A warning holds a finished run

When the post-run check or an adapter's `review_warnings` finds a problem, the
run still finishes, but the job is held:

- `job_state` in `jobarr/jobstate.py` reports `warnings` while the run has
  warnings and you have not clicked "Looks fine" (`warnings_ok`).
- `jobarr/autopilot.py` turns that into a `held_up` state, "decided here ... so
  autopilot never starts the job". An adapter cannot submit the job until you
  click "Looks fine".
- `review_warnings` is described in `docs/plugins.md`.

Not covered: the hold works only if the adapter reports its warnings. Jobarr
cannot tell a warning an adapter left out. A plug-in is code you install, and it
runs with the permissions of the web app, the worker and the feed, so only install plug-ins you trust.

## Report a problem

Open a private security advisory on this repository (the Security tab, then
"Report a vulnerability"). Please do not open a public issue for a security
problem.
