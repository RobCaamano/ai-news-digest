"""Post-synthesis validation in code: known ids only, URL scrubbing, top-3 rule, caps, link attachment."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from urllib.parse import urlsplit

from .models import AUTHORITATIVE_KINDS, SOURCE_RANK, Cluster, Digest, Scored, Story
from .normalize import clean_tracking
from .triage import top3_eligible

log = logging.getLogger(__name__)

URL_RE = re.compile(
    r"(\[([^\]]*)\]\([^)]*\))"                 # markdown link -> keep the text
    r"|(?:https?://|www\.)\S+"                  # explicit URLs
    r"|\b[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}/\S*",   # bare domain with a path
    re.I,
)


def scrub_urls(text: str) -> str:
    """Remove URL-like text; keeps paragraph breaks (blank lines) intact."""
    out = URL_RE.sub(lambda m: m.group(2) or "", text)
    out = re.sub(r"\([ \t]*\)", "", out)
    paragraphs = [re.sub(r"\s+", " ", p).strip() for p in re.split(r"\n\s*\n", out)]
    return "\n\n".join(p for p in paragraphs if p)


MAX_LINKS = 3


BREAKING_IMPACT = 9  # the triage rubric reserves 9-10 for frontier launches, a new #1, industry-wide deals
SHORT_MAX_CHARS = 40


@dataclass
class RenderStory:
    headline: str
    body: str
    links: list[str]  # primary first, then corroborating sources on other sites
    more: int  # distinct sources not linked
    cluster_id: str
    short: str = ""  # one-line glance headline
    impact: int | None = None
    breaking: bool = False


def is_breaking(s: Scored | None, c: Cluster) -> bool:
    """Impact 9+ from an authoritative source or 2+ sources. Triage alone isn't enough: it rated a
    single Reddit post about a mid-tier open model 9."""
    return bool(s) and s.impact >= BREAKING_IMPACT and (c.corroboration >= 2 or c.primary.kind in AUTHORITATIVE_KINDS)


def shorten(text: str) -> str:
    """Whole words up to SHORT_MAX_CHARS; fallback when synthesis gives no short headline."""
    out = ""
    for w in text.split():
        if len(out) + len(w) + 1 > SHORT_MAX_CHARS:
            return out.rstrip(",;:") + "…" if out else w
        out = f"{out} {w}".strip()
    return out


def evidence_links(c: Cluster) -> tuple[list[str], int]:
    """Up to MAX_LINKS cleaned links on distinct sites (primary first), and how many sources weren't linked."""
    links, domains = [], set()
    others = sorted((i for i in c.items if i is not c.primary), key=lambda i: SOURCE_RANK.get(i.kind, 9))
    for it in [c.primary, *others]:
        url = clean_tracking(it.url)
        dom = urlsplit(url).netloc.lower().removeprefix("www.")
        if dom not in domains and len(links) < MAX_LINKS:
            links.append(url)
            domains.add(dom)
    linked = {i.source for i in c.items if clean_tracking(i.url) in links}
    return links, max(0, c.corroboration - len(linked))


SECTIONS = ("top", "quick_hits", "research", "platform")
SECTION_CATEGORY = {"research": "research", "platform": "platform"}  # triage category required per section


def validate(digest: Digest, clusters: dict[str, Cluster], scores: dict[str, Scored],
             caps: dict[str, int]) -> dict[str, list[RenderStory]]:
    used: set[str] = set()
    checked: dict[str, list[Story]] = {}
    for sec in SECTIONS:
        keep = []
        for st in getattr(digest, sec):
            if not st.source_ids or any(sid not in clusters for sid in st.source_ids):
                log.warning("dropping story with unknown source ids %s: %r", st.source_ids, st.headline)
                continue
            if st.source_ids[0] in used:
                continue
            need = SECTION_CATEGORY.get(sec)
            got = scores.get(st.source_ids[0])
            if need and (got is None or got.category != need):
                log.info("dropping %r from %s: triage category %s", st.headline, sec, got and got.category)
                continue
            used.add(st.source_ids[0])
            keep.append(st)
        checked[sec] = keep

    # Single-source rule: ineligible stories can't occupy top positions 1-3.
    def eligible(st: Story) -> bool:
        cid = st.source_ids[0]
        return cid in scores and top3_eligible(scores[cid], clusters[cid])

    elig = [s for s in checked["top"] if eligible(s)]
    inel = [s for s in checked["top"] if not eligible(s)]
    if len(elig) >= 3:
        checked["top"] = elig[:3] + (elig[3:] + inel)
    else:
        checked["top"] = elig
        checked["quick_hits"] = inel + checked["quick_hits"]
    # Breaking stories lead (they're always top-3 eligible, so the rule above still holds).
    breaking = {cid for cid, s in scores.items() if cid in clusters and is_breaking(s, clusters[cid])}
    checked["top"].sort(key=lambda st: st.source_ids[0] not in breaking)

    out: dict[str, list[RenderStory]] = {}
    for sec in SECTIONS:
        rs = []
        for st in checked[sec][: caps[sec]]:
            c = clusters[st.source_ids[0]]
            headline, body = scrub_urls(st.headline), scrub_urls(st.summary)
            if not headline:
                continue
            short = scrub_urls(st.short_headline).rstrip(".")
            rs.append(RenderStory(headline, body, *evidence_links(c), c.id,
                                  short=short if 0 < len(short) <= SHORT_MAX_CHARS + 10 else shorten(headline),
                                  impact=scores[c.id].impact if c.id in scores else None,
                                  breaking=c.id in breaking))
        out[sec] = rs
    return out


def degraded_sections(ranked: list[tuple[Cluster, Scored]], n: int) -> dict[str, list[RenderStory]]:
    """Headlines-only fallback from triage results when synthesis is unavailable."""
    stories = []
    for c, s in ranked[:n]:
        title = scrub_urls(c.primary.title)
        stories.append(RenderStory(title, scrub_urls(s.one_liner) if s else "", *evidence_links(c), c.id,
                                   short=shorten(title), impact=s.impact if s else None,
                                   breaking=is_breaking(s, c)))
    return {"top": [], "quick_hits": stories, "research": [], "platform": []}
