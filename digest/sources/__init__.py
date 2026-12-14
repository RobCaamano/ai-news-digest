"""Source fetchers. Each returns list[Item]; errors are caught per source and reported to health."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import httpx

from ..config import Settings
from ..models import Item
from ..normalize import url_hash

log = logging.getLogger(__name__)


@dataclass
class Ctx:
    settings: Settings
    client: httpx.Client
    since: datetime
    now: datetime
    releases: dict[str, str]  # mutated by the github fetcher (baselines); State owns persistence
    llm: Any = None
    sitemaps: dict[str, list[str]] = field(default_factory=dict)  # mutated by the sitemap fetcher; State persists


def make_item(src: dict, ctx: Ctx, *, title: str, url: str, summary: str, published: datetime,
              signal: float | None = None, extra: dict | None = None) -> Item:
    ref = ctx.settings.signal_ref.get(src["name"])
    norm = (signal / ref) if (signal is not None and ref) else 0.0
    return Item(
        id=url_hash(url), source=src["name"], kind=src["kind"], title=title.strip(), url=url,
        summary=summary, published=published, signal=signal if ref else None,
        signal_norm=norm, extra=extra or {},
    )


def fetch_all(ctx: Ctx) -> tuple[list[Item], dict[str, tuple[int, str | None]]]:
    from . import feeds, github_releases, hf, hn, search, sitemap

    handlers = {
        None: feeds.fetch,
        "hf_papers": hf.fetch_papers,
        "hf_trending": hf.fetch_trending,
        "hf_orgs": hf.fetch_orgs,
        "hn": hn.fetch,
        "github": github_releases.fetch,
        "search": search.fetch,
        "sitemap": sitemap.fetch,
    }
    items: list[Item] = []
    results: dict[str, tuple[int, str | None]] = {}
    for src in ctx.settings.sources:
        if not src.get("enabled", True):
            continue
        if src.get("handler") == "search" and not ctx.settings.search_enabled:
            continue
        try:
            # Handlers return (items in window, raw entries seen). Health uses the raw count, so a
            # sparse-but-alive feed with nothing new in the window is not reported as silent.
            got, raw = handlers[src.get("handler")](src, ctx)
            got = got[: src.get("max_items", 50)]
            items.extend(got)
            results[src["name"]] = (raw, None)
        except Exception as e:  # one bad source must not break the run
            log.warning("source %s failed: %s", src["name"], e)
            results[src["name"]] = (0, f"{type(e).__name__}: {str(e)[:200]}")
        log.info("source %s: %s", src["name"], results[src["name"]])
    return items, results
