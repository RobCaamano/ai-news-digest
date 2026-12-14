from digest.enrich import paper_sections
from digest.standings import models_section

MD = """# Paper Title
###### Abstract
We propose X. It beats Y by 5 points.
## 1 Introduction
""" + "intro " * 300 + """
## 2 Method
Method details here.
## 4 Evaluation
### 4.1 Setup
We test on 12 benchmarks.
### 4.2 Results
X scores 81.2 vs 76.0 for Y.
## 6 Related Work
Lots of citations.
## 7 Conclusion and Limitations
Only English was evaluated.
## References
[1] Someone.
## Appendix A Hyperparameters
lr=1e-4
"""


def test_paper_sections_picks_abstract_results_conclusion():
    text = paper_sections(MD, 400)
    assert text.startswith("Abstract")
    for want in ("beats Y by 5", "81.2 vs 76.0", "12 benchmarks", "Only English"):
        assert want in text
    for unwanted in ("Lots of citations", "Someone", "lr=1e-4"):
        assert unwanted not in text
    assert text.count("intro") <= 80   # intro is budget-capped (20% of 400 words)


SNAP = {"as_of": "2026-10-28", "entries": [{"model": f"M{i}", "rank": i, "score": 1500.0 - i} for i in range(1, 6)]}


def test_models_section_baseline_and_new_models():
    reg = {"Foo-7B": {"lab": "FooLab", "params": "7B", "open_weights": True,
                      "claims": [{"benchmark": "MMLU", "score": "80%"}], "leaderboard": {"lmarena_text": {"rank": 4}}}}
    text = models_section({"lmarena_text": SNAP}, {"lmarena_text": False}, [], ["Foo-7B"], reg)
    assert text.startswith("📊 Models & Leaderboards\nLMArena Text (as of 2026-10-28)\n1. M1 (1499)\n2. M2 (1498)\n"
                           "3. M3 (1497)\n4. M4 (1496)\n5. M5 (1495)\n\n")
    assert "By model:" not in text   # no duplicate variants: one list
    assert "Baseline recorded today" in text
    assert "• Foo-7B (FooLab, 7B, open weights): MMLU 80% (self-reported). Independently: #4 on LMArena Text" in text


def test_models_section_changes_and_empty():
    ev = [("lmarena_text", {"type": "new_leader", "model": "M2", "rank": 1, "score": 1600, "previous": "M1"})]
    text = models_section({"lmarena_text": SNAP}, {"lmarena_text": True}, ev, [], {})
    assert "Changes since last snapshot:\n• M2 is the new #1 on LMArena Text" in text
    assert "No rank changes" in models_section({"lmarena_text": SNAP}, {"lmarena_text": True}, [], [], {})
    assert models_section({}, {}, [], [], {}) == ""


def test_models_section_top10_by_model_and_all_variants():
    names = ["Gemini 4 (High)", "Opus 5 (Max)", "Gemini 4 (Low)", *[f"M{i}" for i in range(1, 12)]]
    snap = {"as_of": "d", "entries": [{"model": m, "rank": r, "score": 60.0 - r} for r, m in enumerate(names, 1)]}
    text = models_section({"artificial_analysis": snap}, {"artificial_analysis": True}, [], [], {})
    by_model = text.split("By model:\n")[1].split("\nAll variants:")[0].splitlines()
    variants = text.split("All variants:\n")[1].split("\n\n")[0].splitlines()
    assert by_model[:4] == ["1. Gemini 4 (High) (59)", "2. Opus 5 (Max) (58)", "3. M1 (56)", "4. M2 (55)"]
    assert len(by_model) == 10 and len(variants) == 10
    assert variants[2] == "3. Gemini 4 (Low) (57)" and variants[-1] == "10. M7 (50)"
