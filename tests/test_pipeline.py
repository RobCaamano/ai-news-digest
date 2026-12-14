"""End-to-end run with mocked Gemini + HTTP: dry-run leaves state untouched; real run writes it."""
import hashlib
import re
import shutil
from types import SimpleNamespace

import httpx
import numpy as np
import pytest

from digest.config import ROOT
from digest.llm import LLMUnavailable
from digest.main import run
from digest.models import Digest, ExtractResult, Scored, Story, TriageResult
from tests.conftest import NOW

FEED = """<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
<item><title>Lab launches Model Z</title><link>https://lab.ai/z?utm_source=rss</link><description>Model Z beats everything.</description><pubDate>Wed, 04 Nov 2026 03:00:00 GMT</pubDate></item>
<item><title>Lab opinion piece</title><link>https://lab.ai/op</link><description>Thoughts.</description><pubDate>Wed, 04 Nov 2026 04:00:00 GMT</pubDate></item>
</channel></rss>"""
ROWS = {"rows": [{"row": {"model_name": f"M{i}", "organization": "o", "rank": i, "rating": 1500 - i,
                           "category": "overall", "leaderboard_publish_date": "2026-11-03"}} for i in range(1, 6)]}


def handler(req):
    u = str(req.url)
    if "datasets-server" in u:
        coding = [{"row": r["row"] | {"category": "coding"}} for r in ROWS["rows"]]
        return httpx.Response(200, json={"rows": ROWS["rows"] + coding})
    if u.startswith("https://feed"):
        return httpx.Response(200, text=FEED)
    return httpx.Response(200, headers={"content-type": "text/html"}, text="<html><body><p>short</p></body></html>")


class FakeLLM:
    def __init__(self, synth_fails=False):
        self.usage, self.synth_fails = {"fake": {"calls": 0}}, synth_fails

    def embed(self, model, texts, dim=768):
        out = []
        for t in texts:
            v = np.zeros(dim)
            v[int(hashlib.md5(t.encode()).hexdigest(), 16) % dim] = 1
            out.append(v)
        return out

    def generate(self, models, prompt, *, schema=None, **kw):
        self.usage["fake"]["calls"] += 1
        ids = re.findall(r'<source id="(c\d+|lb\d+)">', prompt)
        if schema is TriageResult:
            return TriageResult(items=[
                Scored(id=i, category="model_release", impact=9 if "Model Z" in prompt.split(f'id="{i}"')[1][:200] else 2,
                       novelty=8, evidence="self_reported", one_liner=f"one liner {i}") for i in ids]), None
        if schema is ExtractResult:
            return ExtractResult(models=[]), None
        if schema is Digest:
            if self.synth_fails:
                raise LLMUnavailable("down")
            return Digest(top=[Story(headline="Model Z launches", summary="It matters. See https://bad.link/x",
                                     source_ids=[ids[0]], score=9, evidence="self_reported")],
                          quick_hits=[], research=[], platform=[], quiet_day=False), None
        raise AssertionError(schema)


@pytest.fixture
def sandbox(tmp_path, settings):
    shutil.copytree(ROOT / "prompts", tmp_path / "prompts")
    settings.root = tmp_path
    settings.sources = [{"name": "lab", "kind": "lab_blog", "url": "https://feed/rss", "enabled": True, "max_items": 10}]
    settings.watchlist = []
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "seen.json").write_text("{}\n")
    return settings


def snapshot(d):
    return {p.relative_to(d): p.read_bytes() for p in sorted(d.rglob("*")) if p.is_file()}


def client():
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_dry_run_leaves_state_untouched(sandbox):
    before = snapshot(sandbox.state_dir)
    text = run(sandbox, dry_run=True, now=NOW, llm=FakeLLM(), client=client())
    assert snapshot(sandbox.state_dir) == before
    assert not (sandbox.out_dir / "latest.txt").exists()
    assert (sandbox.out_dir / "dry" / "latest.txt").read_text() == text
    dry_state = sandbox.out_dir / "dry" / "state"   # what a real run would have stored
    for f in ("seen.json", "models.json", "published.json", "triage_log/2026-11-04.jsonl",
              "leaderboards/lmarena_text/2026-11-04.json"):
        assert (dry_state / f).exists(), f
    assert text.splitlines()[0] .startswith("AI Digest — 2026-11-04 · ")
    assert (sandbox.out_dir / "dry" / "archive" / "2026-11-04.json").exists()
    assert (dry_state / "ingest_log" / "2026-11-04.jsonl").exists()


def test_real_run_writes_outputs_and_state(sandbox):
    text = run(sandbox, now=NOW, llm=FakeLLM(), client=client())
    lines = text.splitlines()
    assert lines[0].startswith("AI Digest — 2026-11-04 · ")
    assert "🚨 1. Model Z launches" in lines and "It matters. See" in text and "bad.link" not in text
    assert "🔗 https://lab.ai/z" in lines   # tracking param stripped, attached by code
    assert (sandbox.out_dir / "latest.txt").read_text() == text
    assert (sandbox.out_dir / "archive" / "2026-11-04.txt").exists()
    st = sandbox.state_dir
    for f in ("last_run.json", "seen.json", "published.json", "published.npz", "source_health.json"):
        assert (st / f).exists(), f
    assert (st / "leaderboards" / "lmarena_text" / "2026-11-04.json").exists()
    assert (st / "triage_log" / "2026-11-04.jsonl").read_text().count("\n") == 2
    # Second run the same morning: everything is seen -> quiet day, no repeats.
    text2 = run(sandbox, now=NOW, llm=FakeLLM(), client=client())
    assert "Model Z" not in text2 and "Quiet day" in text2


def test_degraded_when_synthesis_fails(sandbox):
    text = run(sandbox, now=NOW, llm=FakeLLM(synth_fails=True), client=client())
    assert text.splitlines()[0] .startswith("AI Digest — 2026-11-04 · ")
    assert "one liner c1" in text and "Synthesis unavailable today" in text


PAPERS = [{"paper": {"id": "2611.00001", "title": "Paper P", "summary": "A method.", "upvotes": 1,
                     "submittedOnDailyAt": "2026-11-04T09:00:00.000Z", "publishedAt": "2026-11-04T09:00:00.000Z"},
           "publishedAt": "2026-11-04T09:00:00.000Z"}]


class PaperLLM(FakeLLM):
    def generate(self, models, prompt, *, schema=None, **kw):
        if schema is TriageResult:
            ids = re.findall(r'<source id="(c\d+)">', prompt)
            return TriageResult(items=[Scored(id=i, category="research", impact=7, novelty=6, evidence="none",
                                              one_liner="Paper P result") for i in ids]), None
        return super().generate(models, prompt, schema=schema, **kw)


def test_developing_hold_then_publish(sandbox):
    import json
    from datetime import timedelta
    sandbox.sources = [{"name": "hf_daily_papers", "kind": "paper", "handler": "hf_papers",
                        "url": "https://hfapi/daily_papers", "enabled": True, "max_items": 25}]
    upvotes = {"n": 1}

    def h(req):
        u = str(req.url)
        if "daily_papers" in u:
            fresh = json.loads(json.dumps(PAPERS))
            fresh[0]["paper"]["upvotes"] = upvotes["n"]
            return httpx.Response(200, json=fresh)
        if "/api/papers/2611.00001" in u:
            return httpx.Response(200, json={"upvotes": upvotes["n"]})
        return handler(req)

    c = lambda: httpx.Client(transport=httpx.MockTransport(h))
    text = run(sandbox, now=NOW, llm=PaperLLM(), client=c())          # 2h old, 1 upvote -> hold
    assert "Paper P" not in text
    dev = json.loads((sandbox.state_dir / "developing.json").read_text())
    assert len(dev) == 1
    upvotes["n"] = 40
    text = run(sandbox, now=NOW + timedelta(days=1), llm=PaperLLM(), client=c())  # re-triaged with fresh signal
    assert json.loads((sandbox.state_dir / "developing.json").read_text()) == {}
    log = (sandbox.state_dir / "triage_log" / "2026-11-05.jsonl").read_text()
    row = json.loads(log.splitlines()[0])
    assert row["was_held"] and row["bucket"] == "publish" and row["signal_norm"] == 2.0


def test_archive_json_triage_rows_and_ingest_log(sandbox):
    import json
    text = run(sandbox, now=NOW, llm=FakeLLM(), client=client())
    arch = json.loads((sandbox.out_dir / "archive" / "2026-11-04.json").read_text())
    assert arch["run_id"] == NOW.isoformat(timespec="seconds") and arch["date"] == "2026-11-04"
    for n, it in arch["items"].items():                       # numbers match the rendered text
        assert any(l.endswith(f"{n}. {it['headline']}") for l in text.splitlines())
    first = arch["items"]["1"]
    assert first["headline"] == "Model Z launches" and first["section"] == "top"
    assert first["impact"] == 9 and first["category"] == "model_release" and first["sources"] == ["lab"]
    rows = [json.loads(l) for l in (sandbox.state_dir / "triage_log" / "2026-11-04.jsonl").read_text().splitlines()]
    row = next(r for r in rows if r["id"] == first["cluster_id"])
    assert row["run_id"] == arch["run_id"] and "Lab launches Model Z" in row["brief"]
    assert row["items"][0]["source"] == "lab"
    ingest = (sandbox.state_dir / "ingest_log" / "2026-11-04.jsonl").read_text().splitlines()
    assert {json.loads(l)["title"] for l in ingest} == {"Lab launches Model Z", "Lab opinion piece"}


class RecordingLLM(FakeLLM):
    def __init__(self):
        super().__init__()
        self.prompts = {}

    def generate(self, models, prompt, *, schema=None, **kw):
        self.prompts[schema.__name__] = prompt
        return super().generate(models, prompt, schema=schema, **kw)


def test_feedback_injected_into_triage_and_synthesis(sandbox):
    (sandbox.root / "config").mkdir()
    sandbox.feedback_path.write_text("""
examples:
  - {issue: 3, digest_date: 2026-11-03, cluster_id: c2, headline: "Some opinion piece", verdict: too_high, expires: 2027-01-01}
  - {issue: 4, digest_date: 2026-11-03, cluster_id: c5, headline: "Expired one", verdict: too_low, expires: 2026-10-01}
preferences:
  - {issue: 5, text: "Fewer opinion pieces", expires: 2027-01-01}
""")
    llm = RecordingLLM()
    run(sandbox, now=NOW, llm=llm, client=client())
    tri, syn = llm.prompts["TriageResult"], llm.prompts["Digest"]
    assert "<reader_feedback>" in tri and "Fewer opinion pieces" in tri and "Some opinion piece" in tri
    assert "Expired one" not in tri
    assert "Fewer opinion pieces" in syn and "Some opinion piece" not in syn   # synthesis gets preferences only
