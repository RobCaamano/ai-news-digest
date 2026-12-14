"""Grounded Google Search sweep (disabled by default; see README).

URLs come ONLY from grounding_metadata.grounding_chunks, never from the model's prose.
Grounding is never combined with forced JSON output.
"""
from __future__ import annotations

import httpx
from google.genai import types

from . import Ctx, make_item

QUERIES = [
    "New LLM and AI model releases (open-weight and closed) announced since {since}.",
    "AI leaderboard changes or major AI benchmark results published in the past 48 hours.",
    "Major AI company news since {since}: funding rounds, acquisitions, leadership changes, product launches. "
    "Exclude politics, legislation and regulation.",
]
REDIRECT_HOST = "vertexaisearch.cloud.google.com"


def resolve_redirect(client: httpx.Client, url: str) -> str:
    if REDIRECT_HOST not in url:
        return url
    try:
        r = client.get(url, follow_redirects=False)
        return r.headers.get("location") or url
    except httpx.HTTPError:
        return url


def chunk_items(src: dict, ctx: Ctx, resp) -> list:
    gm = resp.candidates[0].grounding_metadata if resp.candidates else None
    if not gm or not gm.grounding_chunks:
        return []
    # Text the model attributed to each chunk becomes that chunk's summary.
    support_text: dict[int, list[str]] = {}
    for s in gm.grounding_supports or []:
        for idx in s.grounding_chunk_indices or []:
            support_text.setdefault(idx, []).append(s.segment.text if s.segment else "")
    items = []
    for idx, ch in enumerate(gm.grounding_chunks):
        if not ch.web or not ch.web.uri:
            continue
        url = resolve_redirect(ctx.client, ch.web.uri)
        summary = " ".join(t for t in support_text.get(idx, []) if t)[:600]
        items.append(make_item(src, ctx, title=summary[:120] or (ch.web.title or url), url=url,
                               summary=summary, published=ctx.now, extra={"domain": ch.web.title}))
    return items


def fetch(src: dict, ctx: Ctx) -> tuple[list, int]:
    items = []
    for q in QUERIES:
        _, resp = ctx.llm.generate(
            [ctx.settings.search_model],
            q.format(since=ctx.since.strftime("%Y-%m-%d %H:%M UTC")),
            tools=[types.Tool(google_search=types.GoogleSearch())],
            temperature=0.1,
        )
        items += chunk_items(src, ctx, resp)
    return items, len(items)
