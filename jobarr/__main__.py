"""Entrypoint: `python -m jobarr` (the old `python -m jobhub` works too).

Binds to 127.0.0.1:5050 by default. Override for deployment (e.g. Docker needs
0.0.0.0) via JOBARR_BIND / JOBARR_PORT. On any bind other than loopback the app
refuses to start unless both JOBARR_PASSWORD and JOBARR_SECRET are set (the old
JOBHUB_ names count).
"""

from __future__ import annotations

import ipaddress
import sys

from . import env
from .app import create_app
from .config import load_config

LOOPBACK = ("127.0.0.1", "::1", "localhost")


def is_loopback(host: str) -> bool:
    """Whether `host` only takes connections from this machine: `localhost`, `[::1]` or `::1`,
    and any 127.x.y.z."""
    host = host.strip()
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    if host in LOOPBACK:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def main() -> None:
    host = env.get("BIND", "127.0.0.1")
    if not is_loopback(host) and not (env.get("PASSWORD") and env.get("SECRET")):
        print(f"Jobarr listens on {host} but JOBARR_PASSWORD or JOBARR_SECRET is not set. "
              "Set both in the stack .env.", file=sys.stderr)
        sys.exit(2)
    cfg = load_config()
    app = create_app(cfg)
    port = int(env.get("PORT", "5050"))
    # debug off by default; this is a local tool, not exposed.
    app.run(host=host, port=port, debug=env.get("DEBUG") == "1")


if __name__ == "__main__":
    main()
