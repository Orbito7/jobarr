"""A companion add-on (plug-in API version 2): it lets the extension send jobs from a built-in
board (here Greenhouse) and apply to them, without replacing the board. Jobarr keeps polling
the board; the jobs keep `ats = "greenhouse"`, and the extension's routes are
/api/ext/greenhouse/..., not /api/ext/democompanion/...

Standard library plus jobarr.plugin_api only."""

from urllib.parse import urlparse

from jobarr.plugin_api import PluginError

_REQUIRED = ("job_id", "company", "organization", "title", "url", "description")
# The hosts each extended board's postings live on: a posting from elsewhere is refused.
_HOSTS = {"greenhouse": ("greenhouse.io",)}


class DemoCompanion:
    api = 2
    key = "democompanion"  # its own key; never a built-in's
    label = "Demo companion"
    extends = ("greenhouse",)  # one built-in key, or a tuple of them
    autopilot = True

    def ingest(self, payload, source=None):
        """`source` is the built-in key the extension posted to (/api/ext/<source>/postings)."""
        if not isinstance(payload, dict):
            raise PluginError("Send the job as a JSON object.")
        for name in _REQUIRED:
            if not str(payload.get(name) or "").strip():
                raise PluginError(f"The job needs a {name}.")
        host = (urlparse(str(payload["url"])).hostname or "").lower()
        if not any(host == h or host.endswith("." + h) for h in _HOSTS.get(source or "", ())):
            raise PluginError(f"This is not a {source} posting.")
        # The job id must be the board's own id, so the job is the one the board poll stores.
        return {k: str(payload[k]).strip() for k in _REQUIRED if k != "description"} | {
            "description": str(payload["description"]),
            "location": str(payload.get("location") or "").strip(),
            "extra": {},
        }


PLUGIN = DemoCompanion()
