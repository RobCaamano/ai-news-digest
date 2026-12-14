"""GitHub releases watchlist via releases.atom. Reports MAJOR releases only."""
from __future__ import annotations

import re

import feedparser
from packaging.version import InvalidVersion, Version

from ..normalize import strip_html, truncate_words
from . import Ctx, make_item
from .feeds import entry_time

TAG_RE = re.compile(r"^(?P<pkg>.*?)(?:==|@|-|_)?v?(?P<ver>\d+(?:\.\d+)*(?:[-.]?[A-Za-z0-9.]+)?)$")


def parse_tag(tag: str) -> tuple[str, Version] | None:
    """'v1.2.3' -> ('', 1.2.3); 'langchain-core==1.0.0' -> ('langchain-core', 1.0.0)."""
    m = TAG_RE.match(tag.strip())
    if not m:
        return None
    try:
        return m.group("pkg").strip("-_=@ "), Version(m.group("ver"))
    except InvalidVersion:
        return None


def is_major(prev: Version, new: Version) -> bool:
    """Major increment; for 0.x lines a minor bump (0.3 -> 0.4) or 0.x -> 1.0 also counts."""
    if new.is_prerelease or new.is_devrelease or new <= prev:
        return False
    if prev.major == 0:
        return new.major > 0 or new.minor > prev.minor
    return new.major > prev.major


def check_release(releases: dict[str, str], key: str, version: Version) -> bool:
    """Update the stored baseline; return True only for a reportable major release.
    First sighting records a baseline and reports nothing."""
    if version.is_prerelease or version.is_devrelease:
        return False
    prev_s = releases.get(key)
    if prev_s is None:
        releases[key] = str(version)
        return False
    prev = Version(prev_s)
    if version <= prev:
        return False
    releases[key] = str(version)
    return is_major(prev, version)


def _tracked(repo_cfg: dict, pkg: str) -> bool:
    name = repo_cfg["repo"].split("/")[1]
    allowed = repo_cfg.get("packages")
    if allowed:
        return pkg in allowed or (pkg == "" and name in allowed)
    return pkg in ("", name)


def fetch(src: dict, ctx: Ctx) -> tuple[list, int]:
    items, raw = [], 0
    new_keys: set[str] = set()
    for repo_cfg in ctx.settings.watchlist:
        repo = repo_cfg["repo"]
        r = ctx.client.get(src["url"].format(repo=repo))
        r.raise_for_status()
        feed = feedparser.parse(r.content)
        raw += len(feed.entries)
        # Oldest first so baselines advance in order.
        parsed = []
        for e in feed.entries:
            tag = e.get("link", "").rsplit("/", 1)[-1]
            pt = parse_tag(tag)
            if pt and _tracked(repo_cfg, pt[0]):
                parsed.append((pt[1], pt[0], tag, e))
        # First sighting of a repo/package: baseline at the newest stable version, report nothing.
        for version, pkg, _, _ in parsed:
            key = f"{repo}:{pkg}" if pkg else repo
            if key not in ctx.releases or key in new_keys:
                new_keys.add(key)
                if not (version.is_prerelease or version.is_devrelease):
                    cur = ctx.releases.get(key)
                    if cur is None or version > Version(cur):
                        ctx.releases[key] = str(version)
        for version, pkg, tag, e in sorted(parsed, key=lambda x: x[0]):
            key = f"{repo}:{pkg}" if pkg else repo
            if key in new_keys:
                continue
            if not check_release(ctx.releases, key, version):
                continue
            notes = truncate_words(strip_html(e.get("content", [{}])[0].get("value", "") or e.get("summary", "")), 1500)
            items.append(make_item(
                src, ctx,
                title=f"{repo} {pkg + ' ' if pkg else ''}{version} released (major version)",
                url=e["link"],
                summary=notes,
                published=entry_time(e) or ctx.now,
                extra={"repo": repo, "version": str(version)},
            ))
    return items, raw
