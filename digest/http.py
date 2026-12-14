"""HTTP helpers: a shared client for APIs/feeds and a guarded fetch for arbitrary article URLs."""
from __future__ import annotations

import logging

import httpx

log = logging.getLogger(__name__)

USER_AGENT = "Mozilla/5.0 (compatible; ai-digest/1.0; +https://github.com)"
MAX_BYTES = 2 * 1024 * 1024


def make_client() -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": USER_AGENT},
        timeout=15.0,
        follow_redirects=True,
        max_redirects=5,
    )


def safe_fetch(client: httpx.Client, url: str) -> str | None:
    """Fetch an HTML page: http(s) only, ≤5 redirects, HTML content-type only, 2 MB cap. None on any failure."""
    if not url.lower().startswith(("http://", "https://")):
        return None
    try:
        with client.stream("GET", url) as r:
            if r.status_code != 200:
                return None
            ctype = r.headers.get("content-type", "").lower()
            if "text/html" not in ctype and "application/xhtml" not in ctype:
                return None
            buf = bytearray()
            for chunk in r.iter_bytes():
                buf.extend(chunk)
                if len(buf) > MAX_BYTES:
                    break
            return bytes(buf[:MAX_BYTES]).decode(r.encoding or "utf-8", errors="replace")
    except (httpx.HTTPError, ValueError) as e:
        log.info("safe_fetch failed for %s: %s", url, e)
        return None
