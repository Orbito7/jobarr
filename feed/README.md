# Jobarr feed

The Jobarr feed is a local job/internship posting monitor. Polls public ATS APIs (Greenhouse, Lever,
Ashby) plus the SimplifyJobs GitHub feed, stores **everything** it finds in a
SQLite file, and applies user-defined filters only when you ask to see jobs or
send notifications.

The database is append/update-only — jobs are never deleted. When a posting
disappears from an ATS, it flips to `status='closed'`. Filters live in
`config/filters.yml` and never touch storage, so you can loosen them a month
from now and immediately see jobs collected weeks ago.

## Install

Requires Python 3.9 or newer (the Docker images use 3.12).

```bash
git clone https://github.com/Orbito7/jobarr.git
cd jobarr
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
```

The feed itself needs only `pyyaml` (the rest of Jobarr also needs `flask`). It uses the standard library for HTTP.
This installs the `jobarr` command. `jobarr feed <command>` and `python -m jobarr.feed <command>` do the same thing. Run them from the repo root, because the default config paths are relative to the checkout.

## Configure

Three files under `config/`:

- **`companies.yml`** — the registry of ATS boards to poll. Most entries are a
  `{slug, name, ats}` triple where `ats` is one of `greenhouse`, `lever`,
  `ashby`. **Workday** boards use a different shape (see below). There's also a
  top-level `feeds:` list — put `simplify` there to poll the SimplifyJobs GitHub
  listing alongside companies.

  A bare `jobarr feed poll` from a checkout reads `feed/config/companies.yml`
  (`DEFAULT_COMPANIES` in `jobarr/feed/__main__.py`). That file is a short example
  list. For a longer list, keep your own file outside the checkout and pass
  it with `--companies /path/to/companies.yml` (the deploy loop does this:
  `deploy/poll-loop.sh`).
- **`filters.yml`** — what you want to *see*. All keys are optional; empty
  file means show everything. Titles/locations/companies each support
  `include_*` and `exclude_*` lists; each entry is treated as a
  case-insensitive regex, falling back to plain substring match if it can't
  compile.
- **`settings.yml`** — DB path, request timeout, SimplifyJobs URL list, and
  the Discord webhook. The webhook can also be set via `JOBARR_FEED_WEBHOOK`
  environment variable, which overrides the file. (The old name `JOBWATCH_WEBHOOK` still works.)

Add a new company by dropping a row into `companies.yml`. Before you do,
verify the slug returns 200 using `check`:

```bash
jobarr feed check greenhouse https://boards.greenhouse.io/anthropic
jobarr feed check ashby https://jobs.ashbyhq.com/ramp
jobarr feed check lever https://jobs.lever.co/palantir
```

### Workday boards

Workday-backed career sites (NVIDIA, big banks, EA, etc.) can't be identified by
a single slug. Each one needs three values — `tenant`, `wd`, and `site` — so
its `companies.yml` entry looks like:

```yaml
  - name: NVIDIA
    ats: workday
    tenant: nvidia
    wd: wd5
    site: NVIDIAExternalCareerSite
    search_text: ""        # optional; e.g. "intern" to shrink huge boards server-side
```

**Finding tenant / wd / site (~30 seconds):**

1. Open the company's public careers page in your browser.
2. Open DevTools → **Network** tab, then reload / run a search.
3. Filter the request list for `jobs`.
4. Click the POST request whose URL looks like
   `https://{tenant}.wd{N}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs`.
5. Read the three values straight out of that URL:
   - `tenant` — the first hostname label (e.g. `nvidia`)
   - `wd` — the `wdN` label (e.g. `wd5`)
   - `site` — the path segment after the second `{tenant}` (e.g. `NVIDIAExternalCareerSite`)

Verify a candidate before trusting it. `check` takes a link to any page of the
board and finds the tenant, `wd` and site in it:

```bash
jobarr feed check workday https://nvidia.wd5.myworkdayjobs.com/en-US/NVIDIAExternalCareerSite
```

If a board returns a 4xx even after the automatic Referer retry, one of the
three values is wrong — recheck them in DevTools rather than guessing.

**`search_text` vs `filters.yml`.** `search_text` narrows what is *fetched and
stored* (server-side, before it ever hits your DB); `filters.yml` narrows what
is *shown*. For huge boards (banks have thousands of postings) set
`search_text: intern` or `new grad` so you never store the full firehose you didn't
want anyway. Small boards can leave it empty. The two are independent and both
apply — a job must pass the server-side search to be stored, then pass
`filters.yml` to be displayed.

## Usage

```bash
jobarr feed poll              # fetch all sources, upsert, notify
jobarr feed list               # filtered active jobs (default filter file)
jobarr feed list --all         # unfiltered — every active job
jobarr feed list --filters config/filters-ai.yml   # alternate view
jobarr feed new --days 2       # filtered jobs first-seen in the last N days
jobarr feed companies          # registry + per-company totals
jobarr feed check <plugin> <link>     # one-off fetch: count + 5 sample titles (simplify needs no link)
jobarr feed discover           # find new boards referenced by stored jobs (see below)
jobarr feed export             # emit filtered active jobs as JSON (see below)
jobarr feed export --all --out jobs.json   # everything (incl. closed) to a file
jobarr feed stats              # totals: active / closed / unnotified / by company
jobarr feed poll --seed       # poll, then mark every unannounced job as announced; posts nothing
```

Use `poll --seed` once after you change a feed URL or first point the feed at a webhook.
It stops the next normal `poll` from sending an alert for every job already in the database.

### discover

The SimplifyJobs feed (and other sources) carry apply links that point straight
at *other* companies' Greenhouse/Lever/Ashby boards. `discover` mines that:

1. Scans the `url` and `raw` of every stored job for greenhouse / lever / ashby
   board URL patterns and extracts the board slugs.
2. Drops any slug already in `companies.yml` (case-insensitive).
3. Verifies each remaining slug with a live fetch (reusing the normal fetchers,
   0.5s apart — it checks every candidate, however many there are).
4. Writes `config/discovered.yml` and prints a summary.

Nothing is added to `companies.yml` automatically. `discovered.yml` contains
ready-to-paste entries for every slug that verified — each annotated with how
many jobs its board currently has — plus the failed candidates left commented
out (their slug may be wrong or the board is gone). Review it and paste the
rows you want:

```yaml
companies:
  # greenhouse
  - {slug: andurilindustries, name: Andurilindustries, ats: greenhouse}   # 214 jobs, verified 2026-07-06

# --- failed verification (slug may be wrong or the board is gone) ---
#   lever
#   - {slug: cirrus, name: Cirrus, ats: lever}   # HTTP 404 fetching lever/cirrus
```

Run it after a poll or two, once the feed has populated enough jobs to mine.

### export

`export` writes one JSON packet per job (all stored columns plus a
`description` field) to stdout, or to a file with `--out`. By default it applies
`filters.yml` and only active jobs; `--all` ignores filters and includes closed
jobs.

Workday listings don't include full descriptions, so `export` fetches them
lazily: the first time a Workday job is exported, its description is fetched,
HTML-stripped to plain text, included in the packet, and cached back into the
stored `raw` JSON so subsequent exports are free. (`poll` never fetches descriptions. The tailoring step also fetches Workday
text on its own, through `jobarr/jd.py`.)

The list output is `first_seen  company  title  location  url` with a summary
at the bottom (`Showing X of Y active jobs`).

### Keeping multiple views

Nothing about `filters.yml` is destructive, so you can save multiple views
side by side — e.g. `config/filters-ai.yml`, `config/filters-infra.yml` — and
switch between them with `--filters`.

## Running on a schedule

### macOS — cron

Every 30 minutes:

```
crontab -e
```

Add:

```
*/30 * * * * cd /Users/you/jobarr && /usr/bin/python3 -m jobarr.feed poll >> poll.log 2>&1
```

If you installed dependencies in a virtualenv, point cron at the venv's
python:

```
*/30 * * * * cd /Users/you/jobarr && /Users/you/jobarr/.venv/bin/jobarr feed poll >> poll.log 2>&1
```

### macOS — launchd

`~/Library/LaunchAgents/com.you.jobarr.plist`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.you.jobarr</string>
  <key>ProgramArguments</key>
  <array>
    <string>/Users/you/jobarr/.venv/bin/python</string>
    <string>-m</string>
    <string>jobarr.feed</string>
    <string>poll</string>
  </array>
  <key>WorkingDirectory</key><string>/Users/you/jobarr</string>
  <key>StartInterval</key><integer>1800</integer>
  <key>StandardOutPath</key><string>/Users/you/jobarr/poll.log</string>
  <key>StandardErrorPath</key><string>/Users/you/jobarr/poll.log</string>
</dict>
</plist>
```

Then `launchctl load ~/Library/LaunchAgents/com.you.jobarr.plist`.

### Windows — Task Scheduler

```
schtasks /Create /SC MINUTE /MO 30 /TN "Jobarr Feed Poll" ^
  /TR "\"C:\path\to\python.exe\" -m jobarr.feed poll" ^
  /SD 01/01/2026 /RL LIMITED
```

Alternatively, from the Task Scheduler UI:
- **Action:** Start a program
- **Program/script:** `python.exe` (or the venv's python)
- **Arguments:** `-m jobarr.feed poll`
- **Start in:** `C:\path\to\jobarr`
- **Trigger:** Daily, repeat every 30 minutes for a duration of 1 day.

## Notifications

The Discord webhook is a secret, so it lives in the `JOBARR_FEED_WEBHOOK`
environment variable, **not** in `settings.yml` (which is committed). Copy the
template and fill in your URL:

```bash
cp .env.example .env          # .env is git-ignored
# edit .env, then load it into your shell before polling:
set -a; source .env; set +a
jobarr feed poll
```

`JOBARR_FEED_WEBHOOK` always overrides `discord_webhook:` in `settings.yml`, so you
can leave that field empty. For cron, set the variable in the job line:

```
*/30 * * * * cd /Users/you/jobarr && JOBARR_FEED_WEBHOOK="https://discord.com/api/webhooks/…" .venv/bin/jobarr feed poll >> poll.log 2>&1
```

On each `poll`, jobs matching current filters that haven't been notified yet get
one embed each; there's a 25-per-cycle cap so a filter change doesn't flood the
channel. Unmatched jobs stay `notified=0` — loosen filters later and they'll
still send.

Leaving the webhook unset is fine; notifications are skipped and nothing
crashes.

## Development

```bash
pip install pytest
pytest
```

Tests are pure: no network. Fetcher parsing is tested against fixtures in
`tests/fixtures/`. If you add a new ATS, drop a real JSON response into
`tests/fixtures/`, add a plug-in folder under `jobarr/plugins/` (or an add-on; see
`docs/plugins.md`) exposing `fetch(target: dict) -> list[Job]`, and write a parse test.

## Design guardrails (things the code refuses to do)

- Never deletes rows.
- Never applies `filters.yml` during ingest.
- Never marks a company's jobs closed on a cycle where its fetch errored (so
  a flaky network can't cascade into a mass close).
- All SQL lives in `db.py`; no other module touches SQLite.
- No dependencies beyond `pyyaml`.
