from digest.models import Digest, Story
from digest.normalize import canonical_url, clean_tracking
from digest.validate import scrub_urls, validate
from tests.conftest import cluster, item, scored

CAPS = {"top": 5, "quick_hits": 8, "research": 3, "platform": 5}


def st(headline, ids, why="why"):
    return Story(headline=headline, summary=why, source_ids=ids, score=7, evidence="none")


def test_clean_tracking():
    u = "https://x.com/a?utm_source=t&id=3&ref=hn&fbclid=1&gclid=2&UTM_Medium=e#frag"
    assert clean_tracking(u) == "https://x.com/a?id=3#frag"


def test_canonical_url():
    assert canonical_url("https://WWW.Example.com/a/?utm_x=1#f") == "https://example.com/a"
    assert canonical_url("http://arxiv.org/pdf/2611.01234v2") == canonical_url("https://arxiv.org/abs/2611.01234")


def test_scrub_urls():
    assert scrub_urls("See https://evil.com/x now") == "See now"
    assert scrub_urls("Read [the post](https://a.b/c) here") == "Read the post here"
    assert scrub_urls("visit www.foo.com today") == "visit today"
    assert scrub_urls("on example.com/path ok") == "on ok"
    assert scrub_urls("GPT-5.5 and Node.js beat v1.2") == "GPT-5.5 and Node.js beat v1.2"
    assert scrub_urls("First  para https://x.y/z.\n\n Second\npara.") == "First para\n\nSecond para."


def test_unknown_ids_dropped_and_links_attached():
    c1 = cluster("c1", [item("a", url="https://lab.ai/post?utm_source=x"), item("b", source="hn", kind="community")])
    c2 = cluster("c2", [item("p", kind="paper", url="https://arxiv.org/abs/1")])
    d = Digest(top=[st("Big https://x.y/z", ["c1"]), st("Ghost", ["c9"]), st("Mixed", ["c2", "c404"])],
               quick_hits=[st("Paper", ["c2"])], research=[], platform=[], quiet_day=False)
    out = validate(d, {"c1": c1, "c2": c2}, {"c1": scored("c1"), "c2": scored("c2")}, CAPS)
    assert [s.headline for s in out["top"]] == ["Big"]
    assert out["top"][0].links == ["https://lab.ai/post", "https://example.com/b"] and out["top"][0].more == 0
    assert [s.headline for s in out["quick_hits"]] == ["Paper"]


def test_ineligible_demoted_from_top():
    lone = cluster("c1", [item("h", kind="community", source="hn")])
    lab = cluster("c2", [item("l", kind="lab_blog")])
    d = Digest(top=[st("Hype", ["c1"]), st("Lab", ["c2"])], quick_hits=[], research=[], platform=[], quiet_day=False)
    out = validate(d, {"c1": lone, "c2": lab}, {"c1": scored("c1", impact=8), "c2": scored("c2", impact=7)}, CAPS)
    assert [s.headline for s in out["top"]] == ["Lab"]
    assert [s.headline for s in out["quick_hits"]] == ["Hype"]


def test_duplicate_primary_and_caps():
    c = cluster("c1")
    d = Digest(top=[st("A", ["c1"])], quick_hits=[st("A again", ["c1"])], research=[], platform=[], quiet_day=False)
    out = validate(d, {"c1": c}, {"c1": scored("c1")}, CAPS)
    assert len(out["top"]) == 1 and out["quick_hits"] == []


def test_section_category_enforced():
    paper, cloud = cluster("c1", [item("p", kind="paper")]), cluster("c2", [item("a", kind="cloud", source="aws")])
    d = Digest(top=[], quick_hits=[], research=[st("Cloud thing", ["c2"])],
               platform=[st("Robot paper", ["c1"]), st("Bedrock GA", ["c2"])], quiet_day=False)
    out = validate(d, {"c1": paper, "c2": cloud},
                   {"c1": scored("c1", category="research"), "c2": scored("c2", category="platform")}, CAPS)
    assert out["research"] == [] and [s.headline for s in out["platform"]] == ["Bedrock GA"]


def test_evidence_links_distinct_sites_capped():
    from digest.validate import evidence_links
    c = cluster("c1", [item("p", kind="lab_blog", source="openai", url="https://openai.com/a?utm_source=x"),
                       item("h", kind="community", source="hacker_news", url="https://openai.com/a"),
                       item("n", kind="newsletter", source="simon", url="https://simonwillison.net/x"),
                       item("r", kind="community", source="reddit", url="https://reddit.com/r/1"),
                       item("t", kind="research_blog", source="ai2", url="https://allenai.org/x")])
    links, more = evidence_links(c)
    assert links == ["https://openai.com/a", "https://allenai.org/x", "https://simonwillison.net/x"]
    assert more == 1   # reddit not linked (openai + hacker_news share the primary URL)


def test_breaking_leads_top_and_short_headline_falls_back():
    cs = {f"c{k}": cluster(f"c{k}", [item(f"i{k}", kind="paper", url=f"https://arxiv.org/abs/{k}")]) for k in (1, 2)}
    long_short = "x" * 60
    d = Digest(top=[Story(headline="Regular paper story", short_headline=long_short, summary="s", source_ids=["c1"],
                          score=7, evidence="none"),
                    Story(headline="Lab launches frontier model", short_headline="Frontier model ships.", summary="s",
                          source_ids=["c2"], score=6, evidence="none")],
               quick_hits=[], research=[], platform=[], quiet_day=False)
    out = validate(d, cs, {"c1": scored("c1", impact=8), "c2": scored("c2", impact=9)}, CAPS)["top"]
    assert [(s.cluster_id, s.short, s.breaking) for s in out] == [
        ("c2", "Frontier model ships", True), ("c1", "Regular paper story", False)]


def test_breaking_needs_an_authoritative_or_corroborated_source():
    from digest.validate import is_breaking
    reddit = cluster("c1", [item("a", source="r_localllama", kind="community")])
    assert not is_breaking(scored("c1", impact=9), reddit)
    assert is_breaking(scored("c1", impact=9), cluster("c1", [item("a")]))           # lab blog
    assert is_breaking(scored("c1", impact=9), cluster("c1", [item("a", source="hn", kind="community"),
                                                               item("b", source="r", kind="community")]))
    assert not is_breaking(scored("c1", impact=8), cluster("c1", [item("a")]))
