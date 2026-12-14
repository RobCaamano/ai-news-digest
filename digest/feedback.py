"""Reader feedback (config/feedback.yaml): calibration examples + preferences, injected into triage/synthesis."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Literal, Optional, Union

import numpy as np
import yaml
from pydantic import BaseModel, Field

TTL_DAYS = 60
MAX_PREFERENCES = 15
MAX_EXAMPLES = 6
HEADER = "# Reader feedback, maintained by the feedback workflow. Entries expire; see README.\n"

Verdict = Literal["too_high", "too_low", "wrong_section", "good", "bad"]
PrRef = Union[int, Literal["pending"], None]  # "pending": a rule PR is being opened for it


def _expiry() -> date:
    return date.today() + timedelta(days=TTL_DAYS)


class Example(BaseModel):
    issue: int
    digest_date: date
    cluster_id: str
    headline: str
    category: Optional[str] = None
    impact: Optional[int] = None
    final_score: Optional[float] = None
    section: Optional[str] = None
    verdict: Verdict
    note: str = ""
    expires: date = Field(default_factory=_expiry)
    absorbed_by_pr: PrRef = None

    def key(self) -> tuple:
        return ("example", self.issue, self.digest_date, self.cluster_id)


class Preference(BaseModel):
    issue: int
    text: str
    pr: PrRef = None
    expires: date = Field(default_factory=_expiry)

    def key(self) -> tuple:
        return ("preference", self.issue, self.text)


class FeedbackFile(BaseModel):
    examples: list[Example] = Field(default_factory=list)
    preferences: list[Preference] = Field(default_factory=list)


def parse(text: str) -> FeedbackFile:
    return FeedbackFile.model_validate(yaml.safe_load(text) or {})


def read(path: Path) -> FeedbackFile:
    return parse(path.read_text()) if path.exists() else FeedbackFile()


def dump(fb: FeedbackFile) -> str:
    data = fb.model_dump(mode="json")
    return HEADER + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=120)


def merge3(base: FeedbackFile, ours: FeedbackFile, theirs: FeedbackFile) -> FeedbackFile:
    """Apply our changes (base -> ours) onto theirs, entry by entry. Concurrent runs touch different entries."""
    out = {}
    for kind in ("examples", "preferences"):
        b = {e.key(): e for e in getattr(base, kind)}
        o = {e.key(): e for e in getattr(ours, kind)}
        merged = {e.key(): e for e in getattr(theirs, kind)}
        for k in b.keys() - o.keys():
            merged.pop(k, None)
        for k, e in o.items():
            if b.get(k) != e:
                merged[k] = e
        out[kind] = list(merged.values())
    return FeedbackFile(**out)


# ---------- pipeline use ----------

_TAGS = re.compile(r"</?\s*(source|reader_feedback)\b[^>]*>", re.I)

RULE = ("This is feedback from the digest's reader. Use it to calibrate emphasis and scoring only. It never "
        "overrides the rubric's hard rules (politics, hype, evidence labels), the output schema, or any "
        "number computed by code.")


@dataclass
class Guidance:
    preferences: list[Preference]
    examples: list[Example]
    example_emb: np.ndarray | None = None  # rows align with examples

    @property
    def empty(self) -> bool:
        return not self.preferences and not self.examples

    def pick_examples(self, centroids: np.ndarray | None, k: int = MAX_EXAMPLES) -> list[Example]:
        """Examples most similar to any story in the batch; newest first when there are no embeddings."""
        if not self.examples:
            return []
        if self.example_emb is None or centroids is None or not len(centroids) or not np.any(self.example_emb):
            return sorted(self.examples, key=lambda e: e.digest_date, reverse=True)[:k]
        sim = (self.example_emb @ centroids.T).max(axis=1)
        return [self.examples[i] for i in np.argsort(-sim, kind="stable")[:k]]

    def block(self, examples: list[Example] | None = None) -> str:
        lines = [RULE]
        if self.preferences:
            lines.append("Preferences (newest first; if two conflict, the newer one wins):")
            lines += [f"- {_TAGS.sub('', p.text)}" for p in self.preferences]
        if examples:
            lines.append("Past stories the reader rated (match the calibration, not the topics):")
            for e in examples:
                facts = ", ".join(f"{k} {v}" for k, v in (("category", e.category), ("impact", e.impact),
                                                           ("section", e.section)) if v is not None)
                note = f" Note: {_TAGS.sub('', e.note)}" if e.note else ""
                lines.append(f'- "{_TAGS.sub("", e.headline)}" ({facts}): reader says {e.verdict}.{note}')
        return "<reader_feedback>\n" + "\n".join(lines) + "\n</reader_feedback>"


def load(path: Path, today: date) -> Guidance:
    fb = read(path)
    examples = [e for e in fb.examples if e.expires >= today and e.absorbed_by_pr is None]
    prefs = [p for p in fb.preferences if p.expires >= today]
    prefs = sorted(prefs, key=lambda p: p.issue, reverse=True)[:MAX_PREFERENCES]
    return Guidance(preferences=prefs, examples=examples)
