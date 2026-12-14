"""News pages of labs without a feed (Anthropic, Mistral): URLs under `prefix` in their sitemap.xml that
weren't there on the previous run. Sitemap lastmod dates aren't used: sites re-touch hundreds of old pages."""
from __future__ import annotations

import html
import logging
import re

from ..http import safe_fetch
from . import Ctx, make_item

log = logging.getLogger(__name__)

MAX_NEW = 10  # more new URLs than this at once is a site restructure, not news: re-baseline silently
MAX_SUBSITEMAPS = 5
LOC_RE = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>")
META_RE = re.compile(r"<meta\s[^>]*>", re.I)
ATTR_RE = re.compile(r'([\w:-]+)\s*=\s*"([^"]*)"')
TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)


def sitemap_urls(ctx: Ctx, url: str) -> list[str]:
    r = ctx.client.get(url)
    r.raise_for_status()
    locs = LOC_RE.findall(r.text)
    if "<sitemapindex" not in r.text:
        return locs
    out = []
    for sub in locs[:MAX_SUBSITEMAPS]:
        out += sitemap_urls(ctx, sub)
    return out


def page_meta(page: str | None) -> tuple[str | None, str]:
    """(title, description) from og:/meta tags, falling back to <title>."""
    if not page:
        return None, ""
    meta = {}
    for tag in META_RE.findall(page):
        attrs = dict(ATTR_RE.findall(tag))
        key = attrs.get("property") or attrs.get("name")
        if key and "content" in attrs:
            meta.setdefault(key.lower(), html.unescape(attrs["content"]).strip())
    title = meta.get("og:title")
    if not title:
        m = TITLE_RE.search(page)
        title = html.unescape(m.group(1)).strip() if m else None
    return title or None, meta.get("og:description") or meta.get("description") or ""


def slug_title(url: str) -> str:
    return url.rstrip("/").rsplit("/", 1)[-1].replace("-", " ").capitalize()


def fetch(src: dict, ctx: Ctx) -> tuple[list, int]:
    prefix = src["prefix"]
    urls = list(dict.fromkeys(u for u in sitemap_urls(ctx, src["url"])
                              if u.startswith(prefix) and u.rstrip("/") != prefix.rstrip("/")))
    known = ctx.sitemaps.get(src["name"])
    ctx.sitemaps[src["name"]] = sorted(set(urls) | set(known or []))
    if known is None:  # first sighting: baseline, report nothing
        return [], len(urls)
    new = [u for u in urls if u not in set(known)]
    if len(new) > MAX_NEW:
        log.warning("%s: %d new sitemap URLs at once; treating as a site change, not news", src["name"], len(new))
        return [], len(urls)
    items = []
    for u in new:
        title, summary = page_meta(safe_fetch(ctx.client, u))
        items.append(make_item(src, ctx, title=title or slug_title(u), url=u, summary=summary, published=ctx.now))
    return items, len(urls)
