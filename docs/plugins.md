# Writing a plug-in for Jobarr

A plug-in is a small Python package that teaches Jobarr one thing about one job site. It can bring in a job board's postings, or take jobs from a browser extension, or both. You can write one yourself, or hand this page to an AI coding tool and ask it to do the work. Start with the recipe that fits your task. The reference at the end lists every name.

Jobarr ships five board plug-ins of its own: Greenhouse, Lever, Ashby, Workday and Simplify. They are built in, and they use the same contract as yours. This is plug-in API version 2. Version 1 adapters are not supported.

## Rules for every plug-in

- A plug-in is a folder with an `__init__.py` that sets `PLUGIN`. Version 2 needs three members: `api = 2`, a `key` and a `label`. Everything else is optional. What a plug-in can do depends on the members it has.
- The `key` is lower case: a letter, then letters and digits, 2 to 20 characters long. The keys `runs`, `ping` and `x` are taken. A key that a built-in plug-in uses (such as `greenhouse`) is taken too. A plug-in with a bad or taken key does not load, and Settings shows why.
- Import only the standard library and `jobarr.plugin_api`. The worker container has no Flask and no feed code, and it imports your package too.
- Do not use the network except through `plugin_api.get_json`, `get_text` and `post_json`. They have a timeout and a clear error.
- A plug-in that raises or returns junk never stops Jobarr. The poll goes on with the next source and the error is logged.

## Add a job board

A board plug-in lists the open jobs of a company's job board. Jobarr polls it, stores the jobs and shows them. The worked example is `jobarr/plugins/greenhouse/__init__.py`. Read it first. It is about 80 lines.

A minimal plug-in looks like this:

    from jobarr.plugin_api import Job, get_json

    def detect(url):
        return {"key": "acme", "slug": "acme"} if "jobs.example.com/acme" in url else None

    def fetch(target):
        data = get_json(f"https://jobs.example.com/api/{target['slug']}")
        return [Job("example", target["key"], target["name"], str(j["id"]), j["title"],
                    j.get("place", ""), j["link"], "", "{}") for j in data["jobs"]]

    class ExamplePlugin:
        api = 2
        key = "example"
        label = "Example"
        detect = staticmethod(detect)
        fetch = staticmethod(fetch)

    PLUGIN = ExamplePlugin()

You write these members.

1. `fetch(target)`. It gets the target (see below) and returns a list of `Job`. Fetch every page. If you could get only some of the postings, raise `PartialFetch(jobs, "why")`. Jobarr then stores what you got and does not close the jobs that are missing. Any other error means the fetch failed and nothing changes. Returning something that is not a list of `Job` is also a failed fetch.
2. `detect(url)`. It gets a link. If the link belongs to your board, return a dict with a `key` that names the company, for example `{"key": "stripe", "slug": "stripe"}`. Return `None` for any other link. It must be quick, make no network calls, and not fail on junk. Jobarr uses `detect` only in `jobarr feed check` and when it suggests companies. It does not decide what to poll.
3. `job_text(job, target, *, offline=False)`, optional. Return the full description as plain text. `job` is the stored job with `raw` parsed. With `offline=True` do not use the network. Return `""` when there is none, or `None` when you could not tell. `plugin_api.strip_html` turns HTML into text.
4. `needs_target`, optional. The default is `True`: one target for each company. Set `needs_target = False` for a single feed that lists many companies itself (Simplify does). A feed may also set `default_urls`, a list of addresses.

### How Jobarr polls your board

A board is polled only when it is listed in `companies.yml` (in `JOBARR_CONFIG_DIR`). Writing the plug-in is not enough. A board with a target has one entry for each company. `ats` is your plug-in's `key`. The other fields are yours:

    companies:
      - {name: Acme, ats: example, slug: acme, region: eu}

A feed of its own (`needs_target = False`) is listed under `feeds:` instead, by `key`:

    feeds: [example]

The target that `fetch` gets depends on the kind.

- For a board: the whole entry without `ats`, so `{"key": ..., "name": "Acme", "slug": "acme", "region": "eu"}`. `key` is the entry's `slug`, else its own `key` field, else its `name`.
- For a feed: `{"key": <your key>, "name": <your label>, "urls": [...]}`. `target["urls"]` is your `default_urls`. The `simplify_urls` setting applies to the Simplify plug-in only.

### What core does with the jobs

For a board, core sets `ats` to your `key` and `company` to the target's `key`. It drops a job whose `job_id` is empty. Of two jobs with the same `job_id` it keeps the first.

For a feed, core sets `ats` but not `company`. You must set `company` yourself on every job, because one feed holds many companies. A job with an empty `company` or an empty `job_id` is dropped. Duplicates are removed for each `(company, job_id)`. A feed that returns no jobs counts as a failed fetch.

`Job` has nine fields, all required.

| Field | What goes in it |
|---|---|
| `ats` | Your plug-in's `key` (core sets it) |
| `company` | A board: the target's `key` (core sets it). A feed: you set it |
| `company_name` | The name to show |
| `job_id` | The board's own id for the job, as text. Stable between polls |
| `title` | The job title |
| `location` | The location as the board writes it, or `""` |
| `url` | The link to the posting |
| `posted_at` | A date as `YYYY-MM-DD`, or `""` |
| `raw` | The board's own record, as a JSON string. `job_text` reads it later |

Put the plug-in's folder in the plug-in folder, add the `companies.yml` entry, then restart (see "Turning plug-ins on and off"). To try the plug-in first, from a checkout of Jobarr:

    jobarr feed check <plugin> <link>

For example `jobarr feed check greenhouse https://job-boards.greenhouse.io/stripe`. It runs `detect` on the link, then `fetch`, and prints the number of jobs and five titles. For a plug-in with `needs_target = False`, leave the link out. The command finds a plug-in of your own through the app config, so `adapters_dir` must point at the folder that holds your plug-in's folder. Set `JOBARR_CONFIG` to a config file that says so. Without a usable config only the built-in plug-ins load, and the command answers "unknown plug-in". Write a test that feeds a saved sample response to your parsing function, as the built-in plug-ins' tests do. Tests never call the real site.

## Add a site with an extension

A plug-in can take jobs from a browser extension that you run in your own logged-in browser. Jobarr owns the queue, the tailoring and the extension API (`/api/ext`). The plug-in says only what is about its site. The example is `examples/adapter-demo/demo/__init__.py`, a complete plug-in in 40 lines.

- `ingest(payload)`. Turn what the extension sent into a job: a dict with `job_id`, `company`, `organization`, `title`, `url`, `description`, an optional `location`, and an `extra` dict that the plug-in keeps for itself. A job id must be unique within the plug-in's `key`. Raise `PluginError(message, status)` for a bad payload. The message is shown to the user. Having `ingest` is what makes the plug-in an extension source: its routes are `/api/ext/<key>/...`.
- `describe(job)`. Read a stored job (with `raw` parsed and `extra` set) and return `{"ref": ..., "deadline": ...}`, both optional. `ref` is a short reference such as a posting number. `deadline` is an ISO date. It runs whenever rows are listed, so keep it quick and make it work on jobs stored earlier.
- `autopilot = True`, if the extension applies for you. Sending a job then also asks for an apply.
- `migrate(conn)`, if the plug-in needs tables of its own in Jobarr's database. It runs inside a transaction that Jobarr opens, so do not open or commit one. If it raises, the plug-in does not load.
- `hints`, a dict of short texts for the screens. See the reference.
- `web.blueprint(core)`, in a `web` submodule, for routes of its own under `/api/ext/<key>/x/`. Only the web app imports it.

### Apply on a built-in board with `extends`

A built-in board such as Greenhouse already finds jobs but has no `ingest`, so it cannot take jobs from the extension or apply to them. A plug-in can add that without replacing the board. Set `extends` to one built-in key, or to a tuple or list of them: `extends = ("greenhouse", "lever", "ashby")`. The plug-in is the companion of each key it names. It still needs its own `api`, `label` and a `key` that no other plug-in has, and it can never use a built-in's `key`.

- Each named built-in then counts as an extension source (and as an apply source when the companion has `autopilot = True`). Its jobs keep `ats = "greenhouse"` and so on, and its routes are `/api/ext/greenhouse/...`, not `/api/ext/<companion key>/...`.
- Jobarr calls the companion's `ingest`, and passes `source=<built-in key>` when `ingest` accepts a `source` keyword (`ingest(payload, source=None)`). It also reads the companion's `describe`, `hints`, `prompt_notes`, `review_warnings`, `requires_footer` and other optional members when the built-in has none of its own. The built-in's own member always wins.
- The built-in is on only while the companion is on too. Turning either off stops the queue from giving out those jobs.
- A built-in takes one companion. If `extends` names a key that is not a loaded built-in, or one that already has a companion, that plug-in's error is shown in Settings and the target is skipped. A bad `extends` (not a key, or an empty list) stops the plug-in from loading.
- The queue (`GET /api/ext/<source>/queue`) gives each job's `url`, so the extension knows which page to open.

The web app asks for an apply with `POST /api/autopilot/<source>/<job_id>/request`, behind the login. It needs an apply source that is on and a stored job that is not marked applied. It answers `{ok, source, job_id, posting_id, requested_at}`: the Run page's "Apply with autopilot" button and the Jobs row menu use it.

### Abilities that touch applying, and their rules

These make a plug-in more than a source. Each one has a safety rule.

- `prompt_notes(job)`. Extra instructions for this job's tailoring run, written to a file the run cannot edit. The run trusts that file. So text that came from the site must be quoted and framed as data, never written as an instruction.
- `review_warnings(job)`. A list of warnings for a finished run, such as instructions inside the posting that a person must read. Any warning holds the job. Autopilot does not start it until the user clicks "Looks fine".
- `requires_footer`. `True` if applications from this source must carry the resume footer. Jobarr fails closed. If the plug-in is set in the config but did not load, its jobs still need the footer.
- `footer_aliases`. Other file names for the footer image, such as `("badge.png",)`, for older resumes that name it that way. Use plain file names ending in `.png`. Jobarr stages the image under each alias when a run uses a master without marker blocks, and protects the aliases from edits.
- `clean_title(title)`. Strip site noise from a title before a file name is made.

These rules hold for every plug-in that applies, and Jobarr enforces them. You cannot turn them off.

- Submit is pressed once for each job and never retried.
- A job autopilot cannot finish, or whose check found warnings, is held and waits for the user.
- The plug-in's folder is never readable by the AI agent that tailors resumes.
- A plug-in is code that you install. It runs with the worker's permissions. Install only code you trust.

The extension talks to Jobarr with a bearer key (`JOBARR_EXTENSION_KEY`) that Jobarr checks before your code runs. Your routes do not check it. Core owns the queue routes below.

| Route | What it does |
|---|---|
| `GET /api/ext/ping` | `{ok, api: 1, sources: [keys], autopilot_settings: {submit_when_ready: "visible"\|"hidden", daily_limit}}` |
| `POST /api/ext/<source>/postings` | `ingest` turns the payload into a job. Core saves it, queues tailoring and asks for an apply |
| `GET /api/ext/<source>/jobs?ids=` | States for a list of ids |
| `GET /api/ext/<source>/ready` | Recent jobs that have runs |
| `GET /api/ext/<source>/answers/<job_id>` | The free-text application answers Claude wrote for the job's newest finished run: `{"ok": true, "answers": [{"question", "answer"}]}`, answered ones only, `[]` when none |
| `GET /api/ext/<source>/queue` | The queue: next, waiting, needs answers, held up, stopped, and `limit: {applied_24h, max, reached}` (`next` is null while `reached`) |
| `POST /api/ext/<source>/queue/<job_id>` | A result report: `applied`, `failed`, `cancelled`, `held_up` or `handed_off`. A `held_up` report may add `"questions"`: up to 30 `{"question": str (max 500), "type": "text" \| "textarea" \| "select" \| "radio" \| "checkbox" \| "file" \| "other", "options": [str] (optional, max 50 of max 200 chars)}` the live form still needs. They show on the run page for the user to answer; each report replaces the list, and `applied` clears it. A malformed list is a 400 |
| `POST /api/ext/<source>/queue/<job_id>/claim` | Atomically claim a pending ready job before pressing Submit (moves it to `held_up` / `submit-unconfirmed`). 409 when the daily limit is reached |
| `POST /api/ext/<source>/queue/<job_id>/progress` | Live progress while the extension applies: `{"step": str (max 40), "detail": str (max 200)}`. Accepted only while the job is pending or claimed (409 otherwise; 404 for an unknown job, 400 for bad input). Replaces the last report, no event row. Runs and the run page show it; no update for 90 s reads as stuck. Cleared when the job is applied, held up, failed or cancelled |
| `POST /api/ext/<source>/queue/<job_id>/requeue` | Put a stopped job back in the queue |
| `POST /api/ext/<source>/queue/<job_id>/ignore` | Mark the job Ignored, or clear it |
| `GET /api/ext/runs/<id>/review` | Open questions and warnings of a finished run |
| `POST /api/ext/runs/<id>/answers` | Answer the open questions |
| `POST /api/ext/runs/<id>/warnings-ok` | Accept the warnings |
| `GET /api/ext/runs/<id>/files/<resume|cover>` | The PDF, only for the job's current run |
| `/api/ext/<source>/x/...` | The plug-in's own routes |

A source that has no plug-in turned on answers 503, never 404. The extension sends a report again after a 503, so an "applied" report is not lost.

To try the demo, set `adapters_dir` to `examples/adapter-demo`, restart, and post a job:

    curl -X POST http://localhost:5050/api/ext/demo/postings \
      -H "Authorization: Bearer $JOBARR_EXTENSION_KEY" -H "Content-Type: application/json" \
      -d '{"job_id":"d-1","company":"acme","organization":"Acme Inc","title":"Developer","url":"https://jobs.example.com/d-1","description":"What the job is."}'

## Turning plug-ins on and off

Put a plug-in's folder in the plug-in folder. On a Docker install this is `data/adapters` in the repo, or the folder that `JOBARR_PLUGINS_SRC` names in `.env`. It is mounted read-only at `/adapters` in the web app, the worker and the feed. The config key `adapters_dir` (default `/adapters`) points at it. Restart Jobarr. Each container logs one line at start, such as `plugins: greenhouse (Greenhouse), demo (Demo)`, and one line for each plug-in that did not load.

Settings lists every plug-in with a switch. A plug-in with no row in the switch table is on. Turning one off writes a row, and every part of Jobarr honours it: the poller skips it, and the queue gives out none of its jobs. Jobs already stored stay. A report of "applied" for one of its jobs is still accepted, and files and answers still work, so nothing is lost. The built-in plug-ins can be turned off, not removed.

Remove is for plug-ins you added. It turns the plug-in off and tells you which folder to delete. Jobarr never deletes code itself. Remove is refused while the plug-in has queued runs or jobs waiting for autopilot.

A plug-in that did not load has its reason in Settings, and Home shows a To do line for it. A plug-in does not load when it cannot be imported, has no `PLUGIN`, asks for another `api`, has a bad or taken `key`, has no `label`, or its `migrate` fails (`Migration failed: ...`). A plug-in that is set in the config but is not there is reported too. "Set in the config" means an entry under `adapters:`, or a top-level section with `enabled: true` whose name is not one of Jobarr's own sections: `workflow`, `jobhunt`, `tracker`, `jobs_page`, `adapters`, `jobarr` and `feed`.

<!-- old-names -->

The old section names `jobhub` and `jobwatch` are also Jobarr's own, so an install from before the rename is not reported as missing a plug-in.

<!-- /old-names -->

A plug-in's settings are the map `adapters.<key>` in the config. When there is none, Jobarr falls back to a top-level section named after the key. A plug-in reads them with `plugin_api.settings(key)`, which returns `{}` when there are none.

## Reference

Members of `PLUGIN`.

| Member | Needed | What it is |
|---|---|---|
| `api` | yes | `2` |
| `key` | yes | The source key stored on its jobs (rules above) |
| `label` | yes | The name shown on screens |
| `detect(url)` | board | Recognise a link, then return a dict with a `key`, or `None` |
| `fetch(target)` | board | Return the board's open jobs as `list[Job]`, or raise `PartialFetch` |
| `job_text(job, target, *, offline=False)` | no | The job's full description as plain text |
| `needs_target` | no | `False` for a feed of its own. Default `True` |
| `default_urls` | no | The feed addresses of a plug-in with `needs_target = False` |
| `uses_filters` | no | `True` if `filters.yml` applies to its jobs. Default: `True` for a board, else `False` |
| `ingest(payload)` | extension | Turn the extension's payload into a job dict, and raise `PluginError` |
| `describe(job)` | no | `{"ref", "deadline"}` for screens |
| `autopilot` | no | `True` if it auto-applies. Default `False` |
| `extends` | no | A built-in key, or a tuple or list of them, that this plug-in is the apply companion of |
| `apply_url(job)` | no | Return the application URL for autopilot's `next` item without changing the stored posting link |
| `setup_issues(cfg)` | no | Return what still needs setting up, as `[{"message", "link", "action"}]`. Settings, Plug-ins shows each as a warning with a link, like `{"link": "/profile", "action": "Open Profile"}` |
| `migrate(conn)` | no | Create its own tables. No transaction of its own |
| `clean_title(title)` | no | Strip noise from a title |
| `prompt_notes(job)` | no | Extra tailoring instructions, quoted as data |
| `review_warnings(job)` | no | Warnings that hold the job |
| `requires_footer` | no | `True` if applications must carry the footer |
| `footer_aliases` | no | Other file names for the footer image, for older resumes |
| `hints` | no | Short texts for the screens: `ref_label`, `needs_answers`, `after_apply`, `resend` |
| `web.blueprint(core)` | no | A Flask blueprint at `/api/ext/<key>/x`. `core` is `jobarr.plugin_api` |

What `setup_issues` does. Jobarr calls it each time Settings loads the plug-in list (`GET /api/plugins`), with the install's `cfg`. Each item has a `message` (what is missing), a `link` (a Jobarr page such as `/profile`) and an `action` (the link text). Return `[]` when all is ready. An error, or anything that is not a list of such items, is ignored. Read the Profile with `plugin_api.profile(cfg)`.

What `apply_url` does. Jobs and Run detail open it, in place of the stored link, behind "Open apply page".

What `hints` does. `ref_label` is the copy action on Jobs and Run detail ("Copy <ref_label>"). `needs_answers` shows under "Needs you" on Runs. `after_apply` replaces the line on Run detail that says to check both PDFs. `resend` is the toast after stopping autopilot for a job. Each shows only for jobs that the plug-in owns.

Names that `jobarr.plugin_api` gives a plug-in. This is the whole list. Anything else in Jobarr may change without notice. A function that needs the install's configuration takes `cfg` first.

| Name | What it is |
|---|---|
| `Job` | The job type that `fetch` returns (fields above) |
| `PartialFetch` | Raise `PartialFetch(jobs, message)` from `fetch` when the list is incomplete |
| `get_json` | HTTP GET that returns parsed JSON. Raises `HttpError` |
| `get_text` | HTTP GET that returns text. Raises `HttpError` |
| `post_json` | HTTP POST of JSON. Raises `HttpError` |
| `HttpError` | The error that the three functions above raise |
| `strip_html(text)` | Plain text from HTML |
| `PluginError` | The error to raise from `ingest` |
| `config()` | The loaded configuration |
| `settings(key)` | The plug-in's own settings |
| `get_job(cfg, source, job_id)` | The stored job with `raw` parsed and `extra` set, or `None` when unknown |
| `job_state(cfg, key)` | `{state, run_id, open_questions, warnings}` for `(source, company, job_id)` |
| `run_pdfs(cfg, run)` | The `(resume, cover)` paths of a finished run, else `None` |
| `get_run(cfg, run_id)` | A run, or `None` |
| `current_run(cfg, run)` | Whether the run is its job's current run, so its files may be served |
| `profile(cfg)` | The saved Profile, read only, or `None` |
| `doc_prefix(cfg)` | The Profile's short name, or `""` |
| `set_job_status(cfg, ats, company, job_id, value, via)` | Set a job's status, and returns the old one |
| `connect(cfg)` | A connection to Jobarr's database, for the plug-in's own tables |
| `import_autopilot_rows(conn, source, rows)` | Bring queue rows in from an older table of your own |
| `remember_answer(cfg, question, answer, source="answer:dock")` | Keep the user's own answer to an application question as a memory fact (topic `answers`). Sensitive questions are skipped. Returns `"added"`, `"updated"`, `"same"` or `"skipped"` |

A plug-in that wants a file name prefix of its own sets `doc_prefix` in its settings. Core's download names use it first, then the Profile's short name.
