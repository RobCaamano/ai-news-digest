"""Fetch and extract source text for published clusters only.

The writer needs real material to produce a full read, so each cluster gets:
- primary text: article body, or for papers the key sections of the arXiv full text (HTML version);
- one corroborating source from a different site, when the cluster has one.
Higher-ranked clusters get a bigger word budget.
"""
from __future__ import annotations

import re
import threading
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

import httpx
import trafilatura

from .http import safe_fetch
from .models import SOURCE_RANK, Cluster, Item
from .normalize import truncate_words

MIN_WORDS = 80
# Fetches run in parallel, but trafilatura/lxml parsing isn't thread-safe (a local run aborted with
# "munmap_chunk(): invalid pointer"), so parsing is serialized.
_PARSE = threading.Lock()
SECONDARY_WORDS = 500
NO_FETCH_KINDS = {"github", "leaderboard"}  # release notes / event text are already in the summary
SKIP_SECTIONS = re.compile(r"reference|appendix|related work|acknowledg|impact statement|ethics", re.I)
# Paper sections in priority order: what a reader needs to understand the claim and the evidence.
PAPER_PRIORITY = [
    (re.compile(r"abstract", re.I), 1.0),
    (re.compile(r"result|evaluation|experiment|benchmark|performance", re.I), 0.45),
    (re.compile(r"conclusion|limitation|discussion", re.I), 0.2),
    (re.compile(r"introduction", re.I), 0.2),
]


def extract(html: str | None, words: int) -> str | None:
    if not html:
        return None
    with _PARSE:
        text = trafilatura.extract(html, include_comments=False)
    if not text or len(text.split()) < MIN_WORDS:
        return None
    return truncate_words(text, words)


def paper_sections(md: str, words: int) -> str | None:
    """Pick abstract, results, conclusion/limitations and intro from a paper's markdown, within a word budget."""
    sections: list[tuple[str, str]] = []  # (top-level heading, text)
    top, buf = "", []
    for line in md.splitlines():
        if line.startswith("#"):
            if buf:
                sections.append((top, "\n".join(buf)))
            buf = []
            level = len(line) - len(line.lstrip("#"))
            heading = line.lstrip("#").strip()
            if level <= 2 or heading.lower() == "abstract":  # '##' sections and '###### Abstract'
                top = heading
            buf.append(heading.upper() if level <= 2 else heading)
        else:
            buf.append(line)
    if buf:
        sections.append((top, "\n".join(buf)))
    sections = [(h, t) for h, t in sections if h and not SKIP_SECTIONS.search(h)]
    if not sections:
        return None
    picked: list[str] = []
    for pattern, share in PAPER_PRIORITY:
        quota = int(words * share) if share < 1 else words
        body = "\n".join(t for h, t in sections if pattern.search(h))
        if body:
            picked.append(truncate_words(body, quota))
    text = "\n\n".join(picked)
    return text if len(text.split()) >= MIN_WORDS else None


def fetch_paper(client: httpx.Client, item: Item, words: int) -> str | None:
    arxiv_id = item.extra.get("arxiv_id") or item.url.rsplit("/", 1)[-1]
    html = safe_fetch(client, f"https://arxiv.org/html/{arxiv_id}")
    if not html:
        return None
    with _PARSE:
        md = trafilatura.extract(html, include_comments=False, output_format="markdown")
    return paper_sections(md or "", words)


def _domain(url: str) -> str:
    return urlsplit(url).netloc.lower().removeprefix("www.")


def secondary_item(c: Cluster) -> Item | None:
    """Best other source on a different site (skip model listings; prefer authoritative kinds)."""
    primary_domain = _domain(c.primary.url)
    others = [i for i in c.items if i is not c.primary and i.kind not in ("models_hub", "leaderboard")
              and _domain(i.url) != primary_domain]
    return min(others, key=lambda i: SOURCE_RANK.get(i.kind, 9), default=None)


def enrich_one(client: httpx.Client, c: Cluster, words: int) -> str:
    p = c.primary
    if p.kind in NO_FETCH_KINDS:
        text = p.summary
    elif p.kind == "paper":
        text = fetch_paper(client, p, words) or p.summary
    else:
        text = extract(safe_fetch(client, p.url), words) or p.summary
    sec = secondary_item(c)
    if sec is not None:
        sec_text = extract(safe_fetch(client, sec.url), SECONDARY_WORDS) or sec.summary
        if sec_text:
            text += f"\n\n[Also reported by {sec.source}: {sec.title}]\n{sec_text}"
    return text


def enrich(client: httpx.Client, clusters: list[Cluster], budgets: list[int], workers: int = 8) -> None:
    """budgets[i] = word budget for clusters[i] (callers give top-ranked stories more)."""
    with ThreadPoolExecutor(max_workers=workers) as pool:
        texts = pool.map(lambda cb: enrich_one(client, cb[0], cb[1]), zip(clusters, budgets))
        for c, text in zip(clusters, texts):
            c.text = text
