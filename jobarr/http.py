"""Small HTTP helpers on the standard library (no `requests`: the worker image has no pip).

A status other than 2xx raises HttpError, which keeps the status. A network error, a timeout
or a body that is not JSON raises a plain RuntimeError that names what was being fetched."""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request
from typing import Optional

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36 jobarr/0.2"
)

DEFAULT_TIMEOUT = 20

__all__ = ["get_json", "get_text", "post_json", "HttpError", "USER_AGENT", "DEFAULT_TIMEOUT"]


class HttpError(RuntimeError):
    """The server answered with a status this call does not accept."""

    def __init__(self, status: int, context: str):
        super().__init__(f"HTTP {status} fetching {context}")
        self.status = status


def _request(req: urllib.request.Request, timeout, context: str, only_200: bool,
             max_bytes: Optional[int] = None) -> tuple[int, bytes, str]:
    label = context or req.full_url
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = resp.status
            body = resp.read() if max_bytes is None else resp.read(max_bytes + 1)
            charset = resp.headers.get_content_charset() or "utf-8"
    except urllib.error.HTTPError as e:
        e.close()
        raise HttpError(e.code, label) from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"{label}: {e.reason}") from None
    except (OSError, http.client.HTTPException, ValueError) as e:
        raise RuntimeError(f"{label}: {e}") from None
    if max_bytes is not None and len(body) > max_bytes:
        raise RuntimeError(f"{label}: the answer is larger than {max_bytes} bytes")
    if (status != 200) if only_200 else not (200 <= status < 300):
        raise HttpError(status, label)
    return status, body, charset


def _headers(extra: Optional[dict]) -> dict:
    return {"User-Agent": USER_AGENT, **(extra or {})}


def _decode(body: bytes, charset: str) -> str:
    try:
        return body.decode(charset, errors="replace")
    except LookupError:
        return body.decode("utf-8", errors="replace")


def _loads(text: str, label: str):
    try:
        return json.loads(text)
    except ValueError:
        raise RuntimeError(f"{label}: the answer was not JSON") from None


def get_text(url: str, *, timeout: float = DEFAULT_TIMEOUT, context: str = "",
             headers: Optional[dict] = None, max_bytes: Optional[int] = None) -> str:
    """GET `url` as text. With `max_bytes`, a longer answer raises RuntimeError."""
    req = urllib.request.Request(url, headers=_headers(headers))
    _status, body, charset = _request(req, timeout, context, only_200=True, max_bytes=max_bytes)
    return _decode(body, charset)


def get_json(url: str, *, timeout: float = DEFAULT_TIMEOUT, context: str = "",
             headers: Optional[dict] = None) -> object:
    text = get_text(url, timeout=timeout, context=context,
                    headers={"Accept": "application/json", **(headers or {})})
    return _loads(text, context or url)


def post_json(url: str, payload, *, timeout: float = DEFAULT_TIMEOUT, context: str = "",
              headers: Optional[dict] = None) -> object:
    """POST `payload` as JSON. Any 2xx is fine. Returns the parsed JSON answer, or None when
    the body is empty (a Discord webhook answers 204 with no body)."""
    hdrs = _headers({"Content-Type": "application/json", "Accept": "application/json",
                     **(headers or {})})
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=hdrs,
                                 method="POST")
    _status, body, charset = _request(req, timeout, context, only_200=False)
    text = _decode(body, charset).strip()
    return _loads(text, context or url) if text else None
