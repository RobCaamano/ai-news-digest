"""Hugging Face: Daily Papers, trending models, new models from watched orgs."""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from ..normalize import truncate_words
from . import Ctx, make_item

TRENDING_MAX_AGE_DAYS = 14


def _dt(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _excluded(model_id: str, ctx: Ctx) -> bool:
    return any(re.search(p, model_id, re.I) for p in ctx.settings.keywords.get("hf_model_exclude", []))


def fetch_papers(src: dict, ctx: Ctx) -> tuple[list, int]:
    r = ctx.client.get(src["url"])
    r.raise_for_status()
    data = r.json()
    items = []
    for row in data:
        p = row["paper"]
        when = _dt(p.get("submittedOnDailyAt") or row.get("publishedAt") or p["publishedAt"])
        if when < ctx.since:
            continue
        items.append(make_item(
            src, ctx,
            title=p.get("title") or row.get("title", ""),
            url=f"https://arxiv.org/abs/{p['id']}",
            summary=truncate_words(p.get("summary", "").replace("\n", " "), 250),
            published=when,
            signal=float(p.get("upvotes", 0)),
            extra={"arxiv_id": p["id"], "hf_url": f"https://huggingface.co/papers/{p['id']}"},
        ))
    items.sort(key=lambda i: -(i.signal or 0))
    return items, len(data)


def _model_item(src: dict, ctx: Ctx, m: dict, label: str):
    mid = m["id"]
    return make_item(
        src, ctx,
        title=f"{mid} on Hugging Face",
        url=f"https://huggingface.co/{mid}",
        summary=f"{label} model {mid}, task {m.get('pipeline_tag') or 'unknown'}; "
                f"{m.get('likes', 0)} likes, {m.get('downloads', 0)} downloads.",
        published=_dt(m["createdAt"]),
        signal=float(m.get("likes", 0)),
        extra={"model_id": mid, "meta_summary": True},
    )


def fetch_trending(src: dict, ctx: Ctx) -> tuple[list, int]:
    r = ctx.client.get(src["url"])
    r.raise_for_status()
    data = r.json()
    cutoff = ctx.now - timedelta(days=TRENDING_MAX_AGE_DAYS)
    items = [
        _model_item(src, ctx, m, "Trending")
        for m in data
        if m.get("createdAt") and _dt(m["createdAt"]) >= cutoff and not _excluded(m["id"], ctx)
    ]
    return items, len(data)


def fetch_orgs(src: dict, ctx: Ctx) -> tuple[list, int]:
    items, raw = [], 0
    for org in src["orgs"]:
        r = ctx.client.get(src["url"].format(org=org))
        r.raise_for_status()
        data = r.json()
        raw += len(data)
        items += [
            _model_item(src, ctx, m, f"New {org}")
            for m in data
            if m.get("createdAt") and _dt(m["createdAt"]) >= ctx.since and not _excluded(m["id"], ctx)
        ]
    return items, raw


def refresh_upvotes(ctx: Ctx, arxiv_id: str) -> float | None:
    """Current upvotes for a held paper (used when re-triaging developing items)."""
    try:
        r = ctx.client.get(f"https://huggingface.co/api/papers/{arxiv_id}")
        r.raise_for_status()
        return float(r.json().get("upvotes") or 0)
    except Exception:
        return None
