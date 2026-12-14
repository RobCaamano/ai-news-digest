"""URL canonicalization, tracking-param cleanup, hashing, text helpers."""
from __future__ import annotations

import hashlib
import html
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

TRACKING_EXACT = {"ref", "fbclid", "gclid", "ref_src", "ref_url", "mc_cid", "mc_eid"}


def _is_tracking(key: str) -> bool:
    k = key.lower()
    return k.startswith("utm_") or k in TRACKING_EXACT


def clean_tracking(url: str) -> str:
    """Remove tracking params (utm_*, ref, fbclid, gclid, ...); keep everything else as-is."""
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not _is_tracking(k)]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def canonical_url(url: str) -> str:
    """Normalize for dedup: lowercase scheme/host, drop www., fragment, tracking params, trailing slash."""
    parts = urlsplit(clean_tracking(url.strip()))
    host = parts.netloc.lower().removeprefix("www.")
    path = parts.path.rstrip("/") or "/"
    # arXiv: treat abs/pdf/versioned links as the same paper
    if host == "arxiv.org":
        m = re.match(r"^/(?:abs|pdf)/(\d{4}\.\d{4,5})", path)
        if m:
            path = f"/abs/{m.group(1)}"
    query = urlencode(sorted(parse_qsl(parts.query, keep_blank_values=True)))
    scheme = "https" if parts.scheme.lower() in ("http", "https", "") else parts.scheme.lower()
    return urlunsplit((scheme, host, path, query, ""))


def url_hash(url: str) -> str:
    return hashlib.sha1(canonical_url(url).encode()).hexdigest()[:16]


_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")


def strip_html(text: str) -> str:
    return _WS.sub(" ", html.unescape(_TAG.sub(" ", text or ""))).strip()


def truncate_words(text: str, n: int) -> str:
    words = text.split()
    return text if len(words) <= n else " ".join(words[:n]) + " …"
