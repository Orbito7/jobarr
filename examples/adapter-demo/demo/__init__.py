"""A complete small adapter (plug-in API version 2): jobs arrive as plain JSON.
Standard library plus jobarr.plugin_api only, so the worker can import it."""

from jobarr.plugin_api import PluginError

_REQUIRED = ("job_id", "company", "organization", "title", "url", "description")


class DemoPlugin:
    api = 2
    key = "demo"
    label = "Demo"
    autopilot = True

    def ingest(self, payload):
        if not isinstance(payload, dict):
            raise PluginError("Send the job as a JSON object.")
        for name in _REQUIRED:
            if not str(payload.get(name) or "").strip():
                raise PluginError(f"The job needs a {name}.")
        extra = {k: str(payload[k]).strip() for k in ("deadline", "ref")
                 if str(payload.get(k) or "").strip()}
        return {
            "job_id": str(payload["job_id"]).strip(),
            "company": str(payload["company"]).strip(),
            "organization": str(payload["organization"]).strip(),
            "title": str(payload["title"]).strip(),
            "url": str(payload["url"]).strip(),
            "description": str(payload["description"]),
            "location": str(payload.get("location") or "").strip(),
            "extra": extra,
        }

    def describe(self, job):
        extra = (job or {}).get("extra") or {}
        return {k: extra[k] for k in ("ref", "deadline") if extra.get(k)}


PLUGIN = DemoPlugin()
