"""HTML to plain text. Standard library only, so the worker and plug-ins can use it."""

from __future__ import annotations

from html.parser import HTMLParser

__all__ = ["strip_html"]


class _TextExtractor(HTMLParser):
    """Collect visible text from an HTML fragment, dropping tags."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []

    def handle_data(self, data: str) -> None:
        if data:
            self._parts.append(data)

    def text(self) -> str:
        joined = "".join(self._parts)
        # Collapse runs of blank lines / trailing whitespace for readability.
        lines = [ln.strip() for ln in joined.splitlines()]
        out: list[str] = []
        for ln in lines:
            if ln or (out and out[-1]):
                out.append(ln)
        return "\n".join(out).strip()


def strip_html(html: str) -> str:
    """The visible text of an HTML fragment."""
    if not html:
        return ""
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    return parser.text()
