"""Generic RSS/Atom fetcher (lab/research blogs, newsletters, cloud, Reddit)."""
from __future__ import annotations

import calendar
import re
from datetime import datetime, timezone

import feedparser

from ..normalize import strip_html, truncate_words
from . import Ctx, make_item


REDDIT_BOILERPLATE = re.compile(r"submitted by\s+/u/\S+\s*\[link\]\s*\[comments\]", re.I)


def entry_time(entry) -> datetime | None:
    for key in ("published_parsed", "updated_parsed"):
        t = entry.get(key)
        if t:
            return datetime.fromtimestamp(calendar.timegm(t), tz=timezone.utc)
    return None


def keyword_match(text: str, keywords: list[str]) -> bool:
    low = text.lower()
    return any(k.lower() in low for k in keywords)


def parse(src: dict, ctx: Ctx, content: bytes) -> tuple[list, int]:
    feed = feedparser.parse(content)
    if feed.bozo and not feed.entries:
        raise ValueError(f"unparseable feed: {feed.get('bozo_exception')}")
    prefilter = ctx.settings.keywords.get(src["prefilter"], []) if src.get("prefilter") else None
    items = []
    for e in feed.entries:
        url = e.get("link")
        title = strip_html(e.get("title", ""))
        if not url or not title:
            continue
        published = entry_time(e) or ctx.now
        if published < ctx.since:
            continue
        summary = truncate_words(REDDIT_BOILERPLATE.sub("", strip_html(e.get("summary", ""))).strip(), 200)
        if prefilter is not None and not keyword_match(f"{title} {summary}", prefilter):
            continue
        items.append(make_item(src, ctx, title=title, url=url, summary=summary, published=published))
    return items, len(feed.entries)


def fetch(src: dict, ctx: Ctx) -> tuple[list, int]:
    r = ctx.client.get(src["url"])
    r.raise_for_status()
    return parse(src, ctx, r.content)
