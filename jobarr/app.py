"""Flask app.

The UI is a React/Vite SPA served from ``frontend/dist``. All data flows through
the JSON API in :mod:`jobarr.api` (mounted at ``/api``). This module wires the
two together and preserves ``JOBHUB_BIND`` / ``JOBHUB_PORT`` behavior via
``__main__``.

In development you run the Vite dev server (which proxies ``/api`` here); in
production/Docker you ``npm run build`` once and Flask serves the static bundle
alone, with the dev server off.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from flask import Flask, jsonify, send_from_directory

from . import auth, db, env, plugins
from .api import create_api
from .api_autopilot import create_autopilot_api
from .api_extension import create_extension_api
from .api_applications import create_applications_api
from .api_memory import create_memory_api
from .api_resume import create_resume_api
from .api_settings import create_settings_api
from .api_profile import create_profile_api
from .api_plugins import create_plugins_api
from .api_runs import create_runs_api
from .api_setup import create_setup_api
from .config import REPO_ROOT, Config, load_config


def _dist_dir() -> Path:
    """Where the built SPA lives. Overridable for Docker via JOBHUB_DIST."""
    override = env.get("DIST")
    if override:
        return Path(override)
    return REPO_ROOT / "frontend" / "dist"


_UNBUILT_HTML = """<!doctype html><html><head><meta charset="utf-8">
<title>Jobarr</title><style>
body{background:#0b0c0e;color:#e7e7ea;font:15px/1.6 ui-sans-serif,system-ui,sans-serif;
max-width:44rem;margin:12vh auto;padding:0 1.5rem}
code{background:#17181c;border:1px solid #26272c;border-radius:6px;padding:.15em .45em;
font:13px ui-monospace,SFMono-Regular,Menlo,monospace}
h1{font-size:1.35rem;letter-spacing:-.02em}a{color:#5b9bd5}
.k{color:#8a8a92}</style></head><body>
<h1>Jobarr: frontend not built</h1>
<p class="k">The API is running, but <code>frontend/dist</code> was not found.</p>
<p><strong>Development:</strong> run the Vite dev server, which proxies
<code>/api</code> to this Flask process:</p>
<p><code>cd frontend &amp;&amp; npm install &amp;&amp; npm run dev</code></p>
<p><strong>Production / Docker:</strong> build once, then Flask serves the bundle
by itself (dev server off):</p>
<p><code>cd frontend &amp;&amp; npm install &amp;&amp; npm run build</code></p>
<p class="k">See the README for the full workflow.</p>
</body></html>"""


def create_app(cfg: Optional[Config] = None) -> Flask:
    cfg = cfg or load_config()
    app = Flask(__name__)
    app.config["JOBHUB"] = cfg

    # Additive user_status migration runs once at startup (idempotent).
    db.migrate(cfg.db_path)
    # Plug-ins: loaded and migrated once; the registry is also plugins.current()
    app.config["ADAPTERS"] = plugins.start(cfg)

    auth.init_auth(app)
    app.register_blueprint(create_api(cfg))
    app.register_blueprint(create_runs_api(cfg))
    app.register_blueprint(create_extension_api(cfg, app.config["ADAPTERS"]))
    app.register_blueprint(create_autopilot_api(cfg))
    app.register_blueprint(create_plugins_api(cfg))
    app.register_blueprint(create_memory_api(cfg))
    app.register_blueprint(create_resume_api(cfg))
    app.register_blueprint(create_settings_api(cfg))
    app.register_blueprint(create_profile_api(cfg))
    app.register_blueprint(create_setup_api(cfg))
    app.register_blueprint(create_applications_api(cfg))

    dist = _dist_dir()

    # --------------------------------------------------------- SPA serving
    @app.get("/")
    @app.get("/<path:path>")
    def spa(path: str = ""):
        # /api/* is owned by the blueprint; anything else that slips through
        # here is a genuinely unknown API path, not an SPA route.
        if path.startswith("api/") or path == "api":
            return jsonify({"ok": False, "error": "not found"}), 404

        index = dist / "index.html"
        if not index.is_file():
            return _UNBUILT_HTML, 200

        # Serve a real static asset if it exists; otherwise fall back to the SPA
        # shell so client-side routes (/tracker, /intake) resolve on refresh.
        if path:
            candidate = (dist / path).resolve()
            try:
                candidate.relative_to(dist.resolve())
            except ValueError:
                # Path traversal attempt — refuse and serve the shell.
                candidate = index
            if candidate.is_file():
                return send_from_directory(dist, path)
        return send_from_directory(dist, "index.html")

    return app
