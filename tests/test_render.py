import re

from digest.render import DEGRADED_BANNER, day_rating, number_stories, render
from digest.validate import RenderStory, degraded_sections, shorten
from tests.conftest import cluster, item, scored


def rs(h, body="Body.", more=0):
    return RenderStory(h, body, [f"https://x.com/{h}"], more, h)


def test_first_line_and_sections_order():
    text = render("2026-11-04", {"top": [rs("T1", more=2)], "quick_hits": [rs("Q")], "research": [],
                                 "platform": [rs("P")]})
    lines = text.splitlines()
    assert lines[0] == "AI Digest — 2026-11-04 · 😴 Slow news day"
    assert "1. T1" in lines and "🔗 https://x.com/T1 (+2 more sources)" in lines
    assert text.index("🔥 Top") < text.index("⚡ Quick hits") < text.index("🛠 Platform & tooling")
    assert "📄 Research" not in text
    assert "2. Q\nBody.\n🔗 https://x.com/Q" in text                     # every section: paragraph + link
    assert "🔗 https://x.com/T1 (+2 more sources)\n\n⚡ Quick hits" in text
    assert "⚠️" not in text


def test_multi_paragraph_body_evidence_links_and_models_block():
    story = RenderStory("Big", "Para one.\n\nPara two.", ["https://a.com/1", "https://b.com/2"], 1, "c1")
    text = render("2026-11-04", {"top": [story], "quick_hits": [rs("Q")]}, models_block="📊 Models & Leaderboards\nX",
                  credits=["lmarena.ai"])
    assert "1. Big\nPara one.\n\nPara two.\n🔗 https://a.com/1\n🔗 https://b.com/2 (+1 more sources)" in text
    # Leaderboards go last, after every news section and before the footer.
    assert text.index("🔥 Top") < text.index("⚡ Quick hits") < text.index("📊 Models & Leaderboards") \
        < text.index("Leaderboard data:")


def test_quiet_and_footers():
    text = render("2026-11-04", {"top": [], "quick_hits": [], "research": [], "platform": []}, quiet_day=True,
                  silent=["a", "b"], credits=["lmarena.ai"])
    assert text.startswith("AI Digest — 2026-11-04 · 😴 Slow news day\n")
    assert "Quiet day" in text and "⚠️ Silent sources: a, b" in text and "Leaderboard data: lmarena.ai" in text
    assert text.count("Quiet day") == 1


def test_degraded_mode():
    ranked = [(cluster("c1", [item("a", url="https://a.com/x?utm_source=1")]), scored("c1", one_liner="Headline one")),
              (cluster("c2", [item("b")]), None)]
    text = render("2026-11-04", degraded_sections(ranked, 10), degraded=True)
    assert text.splitlines()[0].startswith("AI Digest — 2026-11-04 · ")
    assert "1. Title\nHeadline one\n🔗 https://a.com/x" in text   # title + triage note + clean link
    assert "2. Title\n🔗 https://example.com/b" in text
    assert text.rstrip().endswith(DEGRADED_BANNER)


def test_numbering_is_sequential_across_sections():
    sections = {"top": [rs("T1"), rs("T2")], "quick_hits": [rs("Q")], "research": [rs("R")], "platform": [rs("P")]}
    text = render("2026-11-04", sections, models_block="📊 Models & Leaderboards\n1. Some model (1500)")
    body = text[text.index("🔥 Top"):]
    heads = [l for l in body.splitlines() if re.match(r"\d+\. [TQRP]", l)]
    assert heads == ["1. T1", "2. T2", "3. Q", "4. R", "5. P"]
    assert [(n, sec, s.headline) for n, sec, s in number_stories(sections)] == [
        (1, "top", "T1"), (2, "top", "T2"), (3, "quick_hits", "Q"), (4, "research", "R"), (5, "platform", "P")]


def test_never_emits_feedback_trigger():
    story = RenderStory("Feedback: users love it", "Reader FEEDBACK : strong. feedback：yes. feedback loop ok.",
                        ["https://x.com/feedback:1"], 0, "c1")
    text = render("2026-11-04", {"top": [story]}, models_block="feedback:")
    assert not re.search(r"feedback\s*[:：]", text, re.I)
    assert "feedback loop ok" in text


def test_glance_lists_top_short_headlines_breaking_first_and_rates_the_day():
    big = RenderStory("OpenAI releases GPT-6 Cyber and patches 948 Linux kernel bugs", "B.", [], 0, "c1",
                      short="GPT-6 Cyber patches 948 kernel bugs", impact=9, breaking=True)
    text = render("2026-11-05", {"top": [big, RenderStory("Other long headline", "B.", [], 0, "c2", short="Other",
                                                          impact=8)], "quick_hits": [rs("Q")]})
    assert text.startswith("AI Digest — 2026-11-05 · 📈 Big news day\n"
                           "🚨 1. GPT-6 Cyber patches 948 kernel bugs\n2. Other\n\n🔥 Top\n"
                           "🚨 1. OpenAI releases GPT-6 Cyber")


def test_day_rating():
    def story(impact, breaking=False):
        return RenderStory("H", "", [], 0, "c", impact=impact, breaking=breaking)
    assert day_rating({"top": [story(9, breaking=True)]}) == "📈 Big news day"
    assert day_rating({"top": [story(9)]}) == "😴 Slow news day"   # impact 9 without a solid source
    assert day_rating({"top": [story(8)], "quick_hits": [story(8)]}) == "📰 Normal news day"
    assert day_rating({"top": [story(8), story(7)]}) == "😴 Slow news day"
    assert day_rating({}) == "😴 Slow news day"


def test_shorten_keeps_whole_words():
    assert shorten("Short one") == "Short one"
    out = shorten("Decoupled Predictive Decision Making boosts agent accuracy without updating weights")
    assert out == "Decoupled Predictive Decision Making…" and len(out) <= 41
