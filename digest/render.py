"""Plain-text rendering for iMessage."""
from __future__ import annotations

import re

from .validate import SECTIONS, RenderStory

DEGRADED_BANNER = "⚠️ Synthesis unavailable today: headlines only"
QUIET_LINE = "Quiet day: nothing major in AI today."
# The phone turns any self-sent message containing "feedback:" into a feedback issue; a digest must never trigger it.
FEEDBACK_RE = re.compile(r"feedback\s*[:：]", re.I)
BIG_DAY_IMPACT, BIG_DAY_COUNT = 8, 2  # without breaking news: "normal" needs at least 2 stories at impact 8+
HEADERS = {
    "quick_hits": "⚡ Quick hits",
    "research": "📄 Research",
    "platform": "🛠 Platform & tooling",
}


def _links(s: RenderStory) -> list[str]:
    lines = [f"🔗 {u}" for u in s.links]
    if lines and s.more > 0:
        lines[-1] += f" (+{s.more} more sources)"
    return lines


def number_stories(sections: dict[str, list[RenderStory]]) -> list[tuple[int, str, RenderStory]]:
    """Sequential numbers across all sections, in render order. Feedback refers to items as #N."""
    out = []
    for sec in SECTIONS:
        for s in sections.get(sec, []):
            out.append((len(out) + 1, sec, s))
    return out


def day_rating(sections: dict[str, list[RenderStory]]) -> str:
    stories = [s for sec in SECTIONS for s in sections.get(sec, [])]
    if any(s.breaking for s in stories):
        return "📈 Big news day"
    if sum((s.impact or 0) >= BIG_DAY_IMPACT for s in stories) >= BIG_DAY_COUNT:
        return "📰 Normal news day"
    return "😴 Slow news day"


def _label(n: int, s: RenderStory, text: str) -> str:
    return f"{'🚨 ' if s.breaking else ''}{n}. {text}"


def render(date_str: str, sections: dict[str, list[RenderStory]], *, quiet_day: bool = False,
           silent: list[str] | None = None, degraded: bool = False, credits: list[str] | None = None,
           title: str = "AI Digest", models_block: str = "") -> str:
    number = {id(s): n for n, _, s in number_stories(sections)}
    # The glance: what a phone shows before the message is expanded. Line 1 keeps "<title> — <date>"
    # first; the Shortcut and the workflow's skip check look for the date there.
    glance = [f"{title} — {date_str} · {day_rating(sections)}"]
    glance += [_label(number[id(s)], s, s.short or s.headline) for s in sections.get("top", [])]
    blocks = ["\n".join(glance)]
    if quiet_day:
        blocks.append(QUIET_LINE)
    # Every story: headline, write-up, evidence links; stories separated by a blank line.
    for key, header in (("top", "🔥 Top"), *HEADERS.items()):
        items = sections.get(key, [])
        if not items:
            continue
        stories = []
        for s in items:
            lines = [_label(number[id(s)], s, s.headline)]
            if s.body:
                lines.append(s.body)
            lines += _links(s)
            stories.append("\n".join(lines))
        blocks.append(header + "\n" + "\n\n".join(stories))
    if not any(sections.get(k) for k in ("top", *HEADERS)) and not quiet_day:
        blocks.append(QUIET_LINE)
    if models_block:  # long and the same every day: last, so the news never needs scrolling past it
        blocks.append(models_block)
    footer = []
    if silent:
        footer.append(f"⚠️ Silent sources: {', '.join(silent)}")
    if degraded:
        footer.append(DEGRADED_BANNER)
    if credits:
        footer.append("Leaderboard data: " + ", ".join(credits))
    if footer:
        blocks.append("\n".join(footer))
    return FEEDBACK_RE.sub("feedback -", "\n\n".join(blocks)) + "\n"
