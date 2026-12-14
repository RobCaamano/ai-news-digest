"""Data types. LLM-facing schemas are kept flat and constraint-free; values are clamped in code."""
from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field

Category = Literal["model_release", "benchmark", "company", "research", "platform", "other"]
Evidence = Literal["independent", "self_reported", "none"]

# Lower = more authoritative primary link. "leaderboard" is our own benchmark-event kind.
SOURCE_RANK = {
    "paper": 0,
    "leaderboard": 0,
    "lab_blog": 1,
    "research_blog": 1,
    "cloud": 2,
    "github": 2,
    "newsletter": 3,
    "models_hub": 4,
    "community": 5,
    "search": 6,
}
AUTHORITATIVE_KINDS = {"paper", "leaderboard", "lab_blog", "research_blog"}


class Item(BaseModel):
    id: str  # canonical-URL hash
    source: str  # source name from config
    kind: str
    title: str
    url: str
    summary: str = ""
    published: datetime
    signal: Optional[float] = None  # raw engagement (points/upvotes/likes); None = source has no metric
    signal_norm: float = 0.0
    extra: dict = Field(default_factory=dict)


class Cluster(BaseModel):
    id: str
    items: list[Item]
    primary: Item
    corroboration: int
    all_ids: list[str]
    borderline_with: list[str] = Field(default_factory=list)  # cluster ids possibly the same story
    follow_up_of: Optional[str] = None
    was_held: bool = False
    text: str = ""  # enriched text

    @property
    def signal_norm(self) -> float:
        return max(i.signal_norm for i in self.items)

    @property
    def has_engagement_metric(self) -> bool:
        return any(i.signal is not None for i in self.items)


class Scored(BaseModel):
    id: str
    category: Category
    impact: int
    novelty: int
    evidence: Evidence
    same_story_as: Optional[str] = None
    follow_up_material: Optional[bool] = None
    one_liner: str


class TriageResult(BaseModel):
    items: list[Scored]


class Story(BaseModel):
    headline: str
    short_headline: str = ""  # one phone line for the glance at the top of the message
    summary: str
    source_ids: list[str]
    score: float
    evidence: Evidence


class Digest(BaseModel):
    top: list[Story]
    quick_hits: list[Story]
    research: list[Story]
    platform: list[Story]
    quiet_day: bool


class Claim(BaseModel):
    benchmark: str
    score: str


class ExtractedModel(BaseModel):
    name: str
    aliases: list[str]
    lab: str
    release_date: Optional[str] = None
    open_weights: Optional[bool] = None
    params: Optional[str] = None
    context: Optional[str] = None
    pricing: Optional[str] = None
    claims: list[Claim]
    source_id: str


class ExtractResult(BaseModel):
    models: list[ExtractedModel]
