"""Model registry (state/models.json): upsert from extraction, leaderboard positions, synthesis context."""
from __future__ import annotations

import json
import logging

from .config import Settings
from .leaderboards import norm_name
from .llm import LLM
from .models import Cluster, ExtractResult
from .prompting import load_prompt, wrap_source

log = logging.getLogger(__name__)


def find(models: dict[str, dict], name: str) -> str | None:
    key = norm_name(name)
    if not key:
        return None
    for canon, m in models.items():
        if key in {norm_name(a) for a in [canon, *m.get("aliases", [])]}:
            return canon
    return None


def extract(llm: LLM, settings: Settings, clusters: list[Cluster]) -> ExtractResult:
    prompt = "Stories:\n\n" + "\n\n".join(wrap_source(c.id, f"title: {c.primary.title}\n{c.text}") for c in clusters)
    result, _ = llm.generate(settings.triage_models, prompt, schema=ExtractResult,
                             system=load_prompt(settings.prompts_dir, "extract.md"),
                             temperature=0.1, low_thinking=True)
    return result


def upsert(models: dict[str, dict], result: ExtractResult, clusters: dict[str, Cluster], today: str) -> list[str]:
    """Insert/update models; returns the canonical names touched."""
    touched: list[str] = []
    for em in result.models:
        c = clusters.get(em.source_id)
        if c is None:
            continue
        url = c.primary.url
        canon = find(models, em.name) or next((find(models, a) for a in em.aliases if find(models, a)), None)
        m = models.setdefault(canon or em.name, {
            "aliases": [], "lab": em.lab.strip() or None, "release_date": em.release_date or today, "open_weights": em.open_weights,
            "params": None, "context": None, "pricing": None, "source_urls": [], "claims": [], "leaderboard": {},
        })
        for a in [em.name, *em.aliases]:
            if a != (canon or em.name) and a not in m["aliases"]:
                m["aliases"].append(a)
        if not m.get("lab") and em.lab.strip():
            m["lab"] = em.lab.strip()
        for f in ("params", "context", "pricing", "open_weights"):
            v = getattr(em, f)
            if v is not None and m.get(f) is None:
                m[f] = v
        if url not in m["source_urls"]:
            m["source_urls"].append(url)
        for cl in em.claims:
            claim = {"benchmark": cl.benchmark, "score": cl.score, "source_url": url, "evidence": "self_reported"}
            if claim not in m["claims"]:
                m["claims"].append(claim)
        if (canon or em.name) not in touched:
            touched.append(canon or em.name)
    return touched


def apply_leaderboard(models: dict[str, dict], board: str, snap: dict) -> list[dict]:
    """Record positions for registry models; return 'confirmed' events for models that had only
    self-reported claims and now appear on a leaderboard for the first time."""
    events = []
    for e in snap["entries"]:
        canon = find(models, e["model"])
        if canon is None:
            continue
        m = models[canon]
        first_time = not m["leaderboard"]
        m["leaderboard"][board] = {"rank": e["rank"], "score": e["score"], "as_of": snap.get("as_of")}
        if first_time and m["claims"]:
            events.append({"type": "confirmed", "model": canon, "rank": e["rank"], "score": e["score"]})
    return events


def context_for(models: dict[str, dict], clusters: list[Cluster]) -> str:
    """Registry entries for models mentioned in today's stories, as compact JSON lines."""
    haystack = norm_name(" ".join(f"{c.primary.title} {c.text[:2000]}" for c in clusters))
    lines = []
    for canon, m in models.items():
        names = [canon, *m.get("aliases", [])]
        if any(len(norm_name(n)) >= 4 and norm_name(n) in haystack for n in names):
            lines.append(json.dumps({"model": canon, "lab": m.get("lab"), "release_date": m.get("release_date"),
                                     "leaderboard": m.get("leaderboard"), "claims_self_reported": m.get("claims", [])[:5]},
                                    ensure_ascii=False))
    return "\n".join(lines)
