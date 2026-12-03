# Demo adapter

A complete, small adapter for Jobarr's plug-in API version 2. The contract is in `docs/plugins.md`, which walks through this adapter. Its key is
`demo`. `ingest` takes a plain JSON job:

```json
{"job_id": "d-1", "company": "acme", "organization": "Acme Inc", "title": "Developer",
 "url": "https://jobs.example.com/d-1", "description": "What the job is.",
 "location": "Remote", "deadline": "2026-12-01", "ref": "REQ-1"}
```

`job_id`, `company`, `organization`, `title`, `url` and `description` are required.
`deadline` (an ISO date) and `ref` are kept in `extra`, and `describe` hands them back so
screens can show them.

To try it, set `adapters_dir` in your config to this folder (`examples/adapter-demo`):
each package inside it is one adapter. The core tests load it, so it stays working.
