"""Config loaders (companies.yml, settings.yml)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from ..paths import resolve_db


@dataclass
class Company:
    ats: str
    name: str
    slug: str = ""              # greenhouse / lever / ashby
    tenant: str = ""            # workday
    wd: str = ""                # workday, e.g. "wd5"
    site: str = ""              # workday
    search_text: str = ""       # workday, optional server-side narrowing
    extra: dict = field(default_factory=dict)  # any other fields (an add-on's own board)

    @property
    def key(self) -> str:
        """Internal company key used in the DB primary key."""
        if self.ats == "workday":
            return self.tenant
        return self.slug or str(self.extra.get("key") or self.name)

    def as_dict(self) -> dict:
        """The target handed to the board plug-in: its key and name, then its fields."""
        fields = {"slug": self.slug, "tenant": self.tenant, "wd": self.wd,
                  "site": self.site, "search_text": self.search_text}
        return {"key": self.key, "name": self.name,
                **{k: v for k, v in fields.items() if v}, **self.extra}


def find_target(path: str | os.PathLike, ats: str, company_key: str) -> dict | None:
    """The target of the companies.yml entry for (ats, company key), or None."""
    try:
        registry = load_companies(path)
    except Exception:  # noqa: BLE001 - a bad file means no target, not a crash
        return None
    for c in registry.companies:
        if c.ats == ats and c.key == company_key:
            return c.as_dict()
    return None


@dataclass
class CompanyRegistry:
    companies: list[Company] = field(default_factory=list)
    feeds: list[str] = field(default_factory=list)


@dataclass
class Settings:
    db_path: str = "jobs.db"
    discord_webhook: str = ""
    request_timeout: int = 20
    simplify_urls: list[str] = field(default_factory=list)


def _load_yaml(path: str | os.PathLike) -> dict:
    p = Path(path)
    if not p.exists():
        return {}
    with open(p) as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a YAML mapping at top level")
    return data


def load_companies(path: str | os.PathLike) -> CompanyRegistry:
    data = _load_yaml(path)
    companies: list[Company] = []
    for entry in data.get("companies") or []:
        if not isinstance(entry, dict):
            raise ValueError(f"companies entry must be a mapping: {entry!r}")
        for key in ("name", "ats"):
            if key not in entry:
                raise ValueError(f"companies entry missing '{key}': {entry!r}")
        ats = str(entry["ats"]).lower()
        name = str(entry["name"])
        if ats == "workday":
            for key in ("tenant", "wd", "site"):
                if not entry.get(key):
                    raise ValueError(
                        f"workday entry {name!r} missing '{key}'. "
                        f"Workday entries need tenant, wd, and site."
                    )
            companies.append(
                Company(
                    ats=ats,
                    name=name,
                    tenant=str(entry["tenant"]),
                    wd=str(entry["wd"]),
                    site=str(entry["site"]),
                    search_text=str(entry.get("search_text") or ""),
                )
            )
        elif ats in ("greenhouse", "lever", "ashby"):
            if "slug" not in entry:
                raise ValueError(f"companies entry missing 'slug': {entry!r}")
            companies.append(Company(ats=ats, name=name, slug=str(entry["slug"])))
        else:
            # Another board's entry (an add-on's, or one whose add-on is missing): kept as
            # it is. The poller gives it a failed result if no plug-in handles it.
            extra = {k: v for k, v in entry.items() if k not in ("ats", "name")}
            companies.append(Company(ats=ats, name=name, slug=str(entry.get("slug") or ""),
                                     extra={k: v for k, v in extra.items() if k != "slug"}))
    feeds: list[str] = []
    for feed in data.get("feeds") or []:
        feeds.append(str(feed).lower())
    return CompanyRegistry(companies=companies, feeds=feeds)


def load_settings(path: str | os.PathLike) -> Settings:
    data = _load_yaml(path)
    return Settings(
        db_path=resolve_db(str(data.get("db_path") or "jobs.db"), ("jobwatch.db",)),
        discord_webhook=str(data.get("discord_webhook") or ""),
        request_timeout=int(data.get("request_timeout") or 20),
        simplify_urls=[str(u) for u in (data.get("simplify_urls") or [])],
    )
