import math
from datetime import timedelta

from digest.triage import apply_same_story, bucket, final_score, rank, top3_eligible
from tests.conftest import NOW, cluster, item, scored


def test_final_score_formula_and_corroboration_cap():
    c = cluster(items=[item("a", source="s1", signal=200, signal_norm=2.0), item("b", source="s2")])
    s = scored(impact=8, novelty=5)
    assert math.isclose(final_score(s, c), 0.6 * 8 + 0.2 * 5 + math.log1p(2.0) / 3 + 1.5)
    many = cluster(items=[item(str(i), source=f"s{i}") for i in range(6)])
    assert math.isclose(final_score(scored(impact=0, novelty=0), many), 1.5 * 2)  # capped at 3 sources


def test_single_source_top3_rule():
    community = cluster(items=[item(kind="community", source="hacker_news")])
    assert not top3_eligible(scored(impact=8), community)
    assert top3_eligible(scored(impact=9), community)
    assert top3_eligible(scored(impact=5), cluster(items=[item(kind="paper")]))
    two = cluster(items=[item("a", kind="community", source="hn"), item("b", kind="community", source="reddit")])
    assert top3_eligible(scored(impact=5), two)


def test_rank_keeps_ineligible_out_of_first_three():
    hype = (cluster("c1", [item("h", kind="community", source="hn")]), scored("c1", impact=8, novelty=10))
    labs = [(cluster(f"c{i}", [item(f"l{i}", kind="lab_blog")]), scored(f"c{i}", impact=7)) for i in (2, 3, 4)]
    order = [c.id for c, _ in rank([hype, *labs])]
    assert order[:3] == ["c2", "c3", "c4"] and order[3] == "c1"


def test_injected_rating_cannot_lift_single_source():
    # Even with impact 8 / novelty 10 (as if injected text worked), corroboration 1 community stays out of top 3.
    test_rank_keeps_ineligible_out_of_first_three()


def _c(kind="paper", age_h=1, signal=5.0, norm=0.1, held=False, follow=None):
    it = item(kind=kind, signal=signal, signal_norm=norm, published=NOW - timedelta(hours=age_h))
    c = cluster(items=[it])
    c.was_held, c.follow_up_of = held, follow
    return c


def test_bucket_publish_hold_drop(settings):
    assert bucket(scored(impact=9, novelty=0), _c(), NOW, settings) == "publish"
    assert bucket(scored(impact=7, novelty=6), _c(age_h=2, norm=0.1), NOW, settings) == "hold"
    assert bucket(scored(impact=7, novelty=6), _c(age_h=9, norm=0.1), NOW, settings) == "publish"   # old enough
    assert bucket(scored(impact=7, novelty=6), _c(age_h=2, norm=2.0), NOW, settings) == "publish"   # engaged
    assert bucket(scored(impact=7, novelty=6), _c(age_h=2, held=True), NOW, settings) == "publish"  # held once
    assert bucket(scored(impact=5, novelty=3), _c(age_h=2, held=True), NOW, settings) == "drop"
    # no engagement metric (lab blog): never held
    assert bucket(scored(impact=7, novelty=6), _c(kind="lab_blog", signal=None, norm=0), NOW, settings) == "publish"
    assert bucket(scored(impact=5, novelty=5), _c(age_h=20), NOW, settings) == "drop"


def test_follow_up_needs_material(settings):
    c = _c(age_h=20, follow="Old, 2026-11-03")
    assert bucket(scored(impact=8, novelty=5, follow_up_material=False), c, NOW, settings) == "drop"
    assert bucket(scored(impact=8, novelty=5, follow_up_material=True), c, NOW, settings) == "publish"


def test_same_story_only_for_flagged_borderline_pairs():
    a, b, d = cluster("c1", [item("a")]), cluster("c2", [item("b", source="s2")]), cluster("c3", [item("d", source="s3")])
    a.borderline_with, b.borderline_with = ["c2"], ["c1"]
    scores = {"c1": scored("c1", impact=5, same_story_as="c2"), "c2": scored("c2", impact=8),
              "c3": scored("c3", same_story_as="c1")}  # c3 not flagged: ignored
    out = apply_same_story([a, b, d], scores)
    assert [c.id for c in out] == ["c1", "c3"]
    assert out[0].corroboration == 2 and scores["c1"].impact == 8 and "c2" not in scores
