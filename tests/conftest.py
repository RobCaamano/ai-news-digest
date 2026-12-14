from __future__ import annotations

from datetime import datetime, timezone

import pytest

from digest.config import ROOT, load_settings
from digest.models import Cluster, Item, Scored
from digest.cluster import make_cluster

NOW = datetime(2026, 11, 4, 11, 0, tzinfo=timezone.utc)


def item(id="a", source="openai", kind="lab_blog", title="Title", url=None, signal=None, signal_norm=0.0,
         published=NOW, summary="summary") -> Item:
    return Item(id=id, source=source, kind=kind, title=title, url=url or f"https://example.com/{id}",
                summary=summary, published=published, signal=signal, signal_norm=signal_norm)


def scored(id="c1", impact=5, novelty=5, category="other", evidence="none", **kw) -> Scored:
    return Scored(id=id, category=category, impact=impact, novelty=novelty, evidence=evidence,
                  one_liner=kw.pop("one_liner", "one liner"), **kw)


def cluster(cid="c1", items=None) -> Cluster:
    return make_cluster(cid, items or [item()])


@pytest.fixture
def settings(tmp_path):
    s = load_settings(ROOT)
    s.llm_pace_s = 0
    return s
