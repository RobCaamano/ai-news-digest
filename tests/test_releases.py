from datetime import timedelta

import httpx
from packaging.version import Version

from digest.sources import Ctx
from digest.sources.github_releases import check_release, fetch, is_major, parse_tag
from tests.conftest import NOW


def V(s):
    return Version(s)


def test_parse_tag():
    assert parse_tag("v1.2.3") == ("", V("1.2.3"))
    assert parse_tag("langchain-core==1.0.3") == ("langchain-core", V("1.0.3"))
    assert parse_tag("0.14.25") == ("", V("0.14.25"))
    assert parse_tag("v5.0.0rc1")[1].is_prerelease
    assert parse_tag("nightly") is None


def test_major_rules():
    assert is_major(V("2.9.1"), V("3.0.0"))
    assert not is_major(V("2.9.1"), V("2.10.0"))   # minor on >=1.x
    assert not is_major(V("2.9.1"), V("2.9.2"))    # patch
    assert is_major(V("0.3.5"), V("0.4.0"))        # 0.x minor counts
    assert not is_major(V("0.3.5"), V("0.3.6"))    # 0.x patch
    assert is_major(V("0.9.0"), V("1.0.0"))        # 0.x -> 1.0
    assert not is_major(V("2.0.0"), V("3.0.0rc1")) # pre-release
    assert not is_major(V("3.0.0"), V("3.0.0"))


def test_check_release_baseline_then_major():
    rel = {}
    assert not check_release(rel, "o/r", V("1.4.0"))  # first sighting = baseline
    assert rel["o/r"] == "1.4.0"
    assert not check_release(rel, "o/r", V("1.5.0"))
    assert rel["o/r"] == "1.5.0"
    assert check_release(rel, "o/r", V("2.0.0"))
    assert not check_release(rel, "o/r", V("2.0.0"))  # no repeat
    assert not check_release(rel, "o/r", V("3.0.0b1"))
    assert rel["o/r"] == "2.0.0"


def _atom(tags):
    entries = "".join(
        f"<entry><id>{t}</id><title>{t}</title><updated>2026-11-0{i + 1}T00:00:00Z</updated>"
        f'<link rel="alternate" href="https://github.com/o/r/releases/tag/{t}"/>'
        f"<content type=\"html\">notes for {t}</content></entry>"
        for i, t in enumerate(tags)
    )
    return f'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><title>r</title>{entries}</feed>'


def _ctx(settings, releases, body):
    client = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, text=body)))
    settings.watchlist = [{"repo": "o/r"}]
    return Ctx(settings=settings, client=client, since=NOW - timedelta(days=30), now=NOW, releases=releases)


def test_first_run_records_baseline_without_reporting(settings):
    rel = {}
    items, raw = fetch({"name": "gh", "kind": "github", "url": "https://github.com/{repo}/releases.atom"},
                       _ctx(settings, rel, _atom(["v1.0.0", "v2.0.0", "v3.0.0rc1"])))
    assert items == [] and raw == 3
    assert rel == {"o/r": "2.0.0"}


def test_later_run_reports_major_only(settings):
    rel = {"o/r": "2.0.0"}
    src = {"name": "gh", "kind": "github", "url": "https://github.com/{repo}/releases.atom"}
    items, _ = fetch(src, _ctx(settings, rel, _atom(["v2.0.0", "v2.1.0", "v3.0.0", "v3.0.1"])))
    assert [i.extra["version"] for i in items] == ["3.0.0"]
    assert rel["o/r"] == "3.0.1"
