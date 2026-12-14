"""Hacker News via Algolia: stories in the window with points >= min_points, AI-keyword filtered locally."""
from __future__ import annotations

import re
from datetime import datetime, timezone

from . import Ctx, make_item

HN_ITEM = "https://news.ycombinator.com/item?id={id}"


def ai_pattern(keywords: list[str]) -> re.Pattern:
    return re.compile(r"\b(?:" + "|".join(keywords) + r")\b", re.I)


def fetch(src: dict, ctx: Ctx) -> tuple[list, int]:
    params = {
        "tags": "story",
        "numericFilters": f"points>={src.get('min_points', 80)},created_at_i>{int(ctx.since.timestamp())}",
        "hitsPerPage": 200,
    }
    r = ctx.client.get(src["url"], params=params)  # httpx URL-encodes the filter
    r.raise_for_status()
    hits = r.json()["hits"]
    pat = ai_pattern(ctx.settings.keywords["ai"])
    items = []
    for h in hits:
        title = h.get("title") or ""
        if not pat.search(title):
            continue
        hn_url = HN_ITEM.format(id=h["objectID"])
        items.append(make_item(
            src, ctx,
            title=title,
            url=h.get("url") or hn_url,
            summary=f"Hacker News: {h.get('points', 0)} points, {h.get('num_comments', 0)} comments.",
            published=datetime.fromtimestamp(h["created_at_i"], tz=timezone.utc),
            signal=float(h.get("points", 0)),
            extra={"hn_id": h["objectID"], "hn_url": hn_url, "meta_summary": True},
        ))
    items.sort(key=lambda i: -(i.signal or 0))
    return items, len(hits)


def refresh_points(ctx: Ctx, hn_id: str) -> float | None:
    """Current points for a held story (used when re-triaging developing items)."""
    try:
        r = ctx.client.get(f"https://hn.algolia.com/api/v1/items/{hn_id}")
        r.raise_for_status()
        return float(r.json().get("points") or 0)
    except Exception:
        return None
