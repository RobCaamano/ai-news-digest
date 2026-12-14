import hashlib
import json
from datetime import date, datetime

import numpy as np

from digest.feedback_resolve import ET, resolve_date, resolve_ref, search

D3, D4, D5 = date(2026, 11, 3), date(2026, 11, 4), date(2026, 11, 5)


def et(d, h, m=0):
    return datetime(d.year, d.month, d.day, h, m, tzinfo=ET)


def test_resolve_date_around_delivery():
    dates = [D3, D4, D5]
    assert resolve_date(et(D5, 7, 59), dates) == D4      # today's digest not delivered yet
    assert resolve_date(et(D5, 8, 1), dates) == D5
    assert resolve_date(et(D5, 23, 0), dates) == D5


def test_resolve_date_skipped_day_and_fallback():
    assert resolve_date(et(D5, 9), [D3]) == D3            # 11-04 and 11-05 never ran
    assert resolve_date(et(D3, 7), [D3]) == D3            # nothing delivered yet: latest on/before that day
    assert resolve_date(et(D3, 7), [D4]) is None


def write_day(root, day, run_id, items, rows, ingest=()):
    (root / "out" / "archive").mkdir(parents=True, exist_ok=True)
    (root / "out" / "archive" / f"{day}.json").write_text(json.dumps({"run_id": run_id, "date": day, "items": items}))
    for name, data in (("triage_log", rows), ("ingest_log", ingest)):
        (root / "state" / name).mkdir(parents=True, exist_ok=True)
        (root / "state" / name / f"{day}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in data))


def row(cid, title, bucket, run_id="r2", url=None, final=4.0, **kw):
    return {"run_id": run_id, "id": cid, "title": title, "bucket": bucket, "final": final,
            "items": [{"title": title, "url": url or f"https://x/{cid}", "source": "s", "signal": None}], **kw}


def test_resolve_ref_matches_run_id(tmp_path):
    items = {"1": {"cluster_id": "c1", "headline": "A"}, "2": {"cluster_id": "c4", "headline": "B"}}
    rows = [row("c4", "old run", "publish", run_id="r1"), row("c4", "B title", "publish", run_id="r2")]
    write_day(tmp_path, "2026-11-04", "r2", items, rows)
    got = resolve_ref(2, D4, tmp_path / "out", tmp_path / "state")
    assert got["item"]["headline"] == "B" and got["triage_row"]["title"] == "B title"
    assert "error" in resolve_ref(9, D4, tmp_path / "out", tmp_path / "state")


def fake_embed(texts):
    """Same title -> same vector; different titles -> orthogonal-ish."""
    out = []
    for t in texts:
        v = np.zeros(512)
        v[int(hashlib.md5(t.split("query: ")[-1].lower().encode()).hexdigest(), 16) % 512] = 1
        out.append(v)
    return out


def test_search_diagnoses_each_outcome(tmp_path):
    write_day(tmp_path, "2026-11-04", "r2", {"1": {"cluster_id": "c1", "headline": "Pub"}}, [
        row("c1", "Published story", "publish"),
        row("c2", "Cut story", "publish"),
        row("c3", "Low story", "drop", final=3.1),
        row("c4", "Held story", "hold"),
        row("c5", "Held then published", "hold", url="https://x/h"),
        row("c6", "Unscored story", "unscored"),
    ], ingest=[{"title": "Seen before", "url": "https://x/seen", "source": "hn", "run_id": "r2"}])
    write_day(tmp_path, "2026-11-05", "r3", {"1": {"cluster_id": "c9", "headline": "H"}}, [row("c9", "Held then published", "publish", run_id="r3",
                                                      url="https://x/h")])
    out, st = tmp_path / "out", tmp_path / "state"

    def top(q):
        return search(q, D5, out, st, fake_embed)["candidates"][0]["diagnosis"]

    assert top("Published story") == "published on 2026-11-04"
    assert "cut by synthesis" in top("Cut story")
    assert "scored too low" in top("Low story") and "3.1" in top("Low story")
    assert "never published" in top("Held story")
    diags = [c["diagnosis"] for c in search("held then published", D5, out, st, fake_embed)["candidates"][:2]]
    assert set(diags) == {"held on 2026-11-04, then published on 2026-11-05", "published on 2026-11-05"}
    assert "no score" in top("Unscored story")
    assert "already seen" in top("Seen before")
    empty = search("x", date(2026, 10, 1), out, st, fake_embed)
    assert empty["candidates"] == [] and "never ingested" in empty["diagnosis"]
