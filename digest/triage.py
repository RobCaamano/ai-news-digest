"""Triage: LLM scoring per cluster, final score in code, bucketing (publish / hold / drop)."""
from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta

import numpy as np

from .cluster import merge
from .config import Settings
from .feedback import Guidance
from .llm import LLM, LLMUnavailable
from .models import AUTHORITATIVE_KINDS, Cluster, Scored, TriageResult
from .normalize import truncate_words
from .prompting import load_prompt, wrap_source

log = logging.getLogger(__name__)

HOLD_MAX_AGE = timedelta(hours=8)
CORROBORATION_CAP = 3


def cluster_brief(c: Cluster) -> str:
    p = c.primary
    lines = [
        f"title: {p.title}",
        f"primary source: {p.source} ({p.kind}); published {p.published:%Y-%m-%d %H:%M} UTC",
        f"distinct sources: {c.corroboration} ({', '.join(sorted({i.source for i in c.items}))})",
    ]
    if c.has_engagement_metric:
        lines.append(f"engagement (normalized, computed by code): {c.signal_norm:.2f}")
    for other in c.items:
        if other is not p:
            lines.append(f"also reported as: {other.title}")
    words = 1500 if p.kind == "github" else 150
    lines.append(f"summary: {truncate_words(p.summary, words)}")
    if c.borderline_with:
        lines.append(f"possibly same story as: {', '.join(c.borderline_with)}")
    if c.follow_up_of:
        lines.append(f"follow-up of: {c.follow_up_of}")
    return wrap_source(c.id, "\n".join(lines))


def _clamp(s: Scored) -> Scored:
    s.impact = max(0, min(10, s.impact))
    s.novelty = max(0, min(10, s.novelty))
    return s


def triage(llm: LLM, settings: Settings, clusters: list[Cluster], guidance: Guidance | None = None,
           centroid_of: dict[str, np.ndarray] | None = None) -> dict[str, Scored]:
    """Score all clusters in batches. Raises LLMUnavailable only if every batch fails."""
    return triage_briefs(llm, settings, [(c.id, cluster_brief(c)) for c in clusters], guidance, centroid_of)


def triage_briefs(llm: LLM, settings: Settings, briefs: list[tuple[str, str]], guidance: Guidance | None = None,
                  centroid_of: dict[str, np.ndarray] | None = None) -> dict[str, Scored]:
    """Batch triage over prepared briefs (also used by replay on logged briefs)."""
    rubric = load_prompt(settings.prompts_dir, "triage.md")
    scores: dict[str, Scored] = {}
    known = {cid for cid, _ in briefs}
    failures = 0
    batches = [briefs[i : i + settings.triage_batch] for i in range(0, len(briefs), settings.triage_batch)]
    for batch in batches:
        prompt = "Stories:\n\n" + "\n\n".join(b for _, b in batch)
        if guidance and not guidance.empty:
            vecs = [centroid_of[cid] for cid, _ in batch if centroid_of and cid in centroid_of]
            examples = guidance.pick_examples(np.stack(vecs) if vecs else None)
            prompt = guidance.block(examples) + "\n\n" + prompt
        try:
            result, _ = llm.generate(settings.triage_models, prompt, schema=TriageResult,
                                     system=rubric, temperature=0.1, low_thinking=True)
        except Exception as e:
            log.error("triage batch failed: %s", e)
            failures += 1
            continue
        for s in result.items:
            if s.id in known:
                scores[s.id] = _clamp(s)
        missing = [cid for cid, _ in batch if cid not in scores]
        if missing:
            log.warning("triage returned no score for %s", missing)
    if batches and failures == len(batches):
        raise LLMUnavailable("all triage batches failed")
    return scores


def apply_same_story(clusters: list[Cluster], scores: dict[str, Scored]) -> list[Cluster]:
    """Merge borderline pairs that triage confirmed. Only pairs we flagged as borderline are honored."""
    by_id = {c.id: c for c in clusters}
    for cid in list(by_id):
        s = scores.get(cid)
        if cid not in by_id or not s or not s.same_story_as:
            continue
        other = s.same_story_as
        if other not in by_id or other == cid or other not in by_id[cid].borderline_with:
            continue
        a, b = by_id[cid], by_id.pop(other)
        merged = merge(a, b)
        by_id[cid] = merged
        sb = scores.get(other)
        if sb and sb.impact > s.impact:  # keep the stronger assessment under the surviving id
            scores[cid] = sb.model_copy(update={"id": cid, "same_story_as": None})
        scores.pop(other, None)
    return [by_id[c.id] for c in clusters if c.id in by_id]


def final_score(s: Scored, c: Cluster) -> float:
    return score_value(s, c.corroboration, c.signal_norm)


def score_value(s: Scored, corroboration: int, signal_norm: float) -> float:
    corr = min(corroboration, CORROBORATION_CAP)
    return 0.6 * s.impact + 0.2 * s.novelty + math.log1p(max(signal_norm, 0.0)) / 3 + 1.5 * (corr - 1)


def top3_eligible(s: Scored, c: Cluster) -> bool:
    """Single-source items from non-authoritative sources can't make the top 3 unless impact >= 9."""
    return c.corroboration >= 2 or c.primary.kind in AUTHORITATIVE_KINDS or s.impact >= 9


def bucket(s: Scored, c: Cluster, now: datetime, settings: Settings) -> str:
    if c.follow_up_of and not s.follow_up_material:
        return "drop"
    if s.impact >= 9:
        return "publish"
    age = now - min(i.published for i in c.items)
    if (age < HOLD_MAX_AGE and s.impact >= 6 and c.has_engagement_metric
            and c.signal_norm < settings.hold_low_signal and not c.was_held):
        return "hold"
    return "publish" if final_score(s, c) >= settings.publish_threshold else "drop"


def rank(pairs: list[tuple[Cluster, Scored]]) -> list[tuple[Cluster, Scored]]:
    """Order by final score, then enforce: first 3 slots only for top3-eligible clusters."""
    ordered = sorted(pairs, key=lambda p: -final_score(p[1], p[0]))
    eligible = [p for p in ordered if top3_eligible(p[1], p[0])]
    head = eligible[:3]
    rest = [p for p in ordered if p not in head]
    return head + rest
