# Demo adapter

A complete, small adapter for Jobarr's plug-in API version 2. The contract is in
`docs/plugins.md`, which walks through this adapter. Its key is `demo`. The core tests load it,
so it stays working, and `tests/test_ext_contract.py` drives the whole extension flow through it.

| File | What it shows |
|---|---|
| `demo/__init__.py` | `ingest`, `describe`, `hints`, `apply_url`, `prompt_notes`, `review_warnings`, `setup_issues`, `autopilot` |
| `demo/web.py` | Routes of its own at `/api/ext/demo/x/`: `GET hello`, and `POST remember`, which keeps the user's own answer in Memory |
| `demo/compose.demo.yml` | A compose override that mounts the adapter in the Docker stack |

`ingest` takes a plain JSON job:

```json
{"job_id": "d-1", "company": "acme", "organization": "Acme Inc", "title": "Developer",
 "url": "https://jobs.example.com/d-1", "description": "What the job is.",
 "location": "Remote", "deadline": "2026-12-01", "ref": "REQ-1"}
```

`job_id`, `company`, `organization`, `title`, `url` and `description` are required. `url` must
be an http(s) link. These optional fields are kept in `extra`:

- `deadline` (an ISO date) and `ref`: `describe` hands them back so screens can show them.
- `apply_url`: the page autopilot opens instead of `url` (`apply_url`).
- `instruction`: a note the posting gives applicants. It reaches the tailoring run quoted as
  data (`prompt_notes`), and it holds the finished job until the user clicks "Looks fine"
  (`review_warnings`).

To try it, set `adapters_dir` in your config to this folder (`examples/adapter-demo`): each
package inside it is one adapter. With Docker, add `demo/compose.demo.yml` as a second `-f`.
The browser extension that drives it is `examples/extension-demo`. A companion add-on, which
applies on a built-in board instead of bringing its own jobs, is in `examples/companion-demo`.
