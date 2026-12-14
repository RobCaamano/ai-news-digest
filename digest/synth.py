"""Digest synthesis (LLM, structured output; cites source ids only)."""
from __future__ import annotations

from .config import Settings
from .feedback import Guidance
from .llm import LLM
from .models import Cluster, Digest, Scored
from .prompting import load_prompt, wrap_source
from .triage import final_score


def story_block(c: Cluster, s: Scored) -> str:
    lines = [
        f"title: {c.primary.title}",
        f"category: {s.category}; score: {final_score(s, c):.1f}; evidence: {s.evidence}; distinct sources: {c.corroboration}",
        f"triage note: {s.one_liner}",
    ]
    if c.follow_up_of:
        lines.append(f"follow-up of: {c.follow_up_of}")
    lines.append(f"source text:\n{c.text or c.primary.summary}")
    return wrap_source(c.id, "\n".join(lines))


def synthesize(llm: LLM, settings: Settings, ranked: list[tuple[Cluster, Scored]],
               registry_context: str, yesterday_headlines: list[str], guidance: Guidance | None = None) -> Digest:
    system = load_prompt(settings.prompts_dir, "synth.md").format(
        cap_top=settings.cap_top, cap_quick=settings.cap_quick,
        cap_research=settings.cap_research, cap_platform=settings.cap_platform,
    )
    prompt = "\n\n".join([
        "STORIES (ranked):\n\n" + "\n\n".join(story_block(c, s) for c, s in ranked),
        "MODEL REGISTRY:\n" + wrap_source("registry", registry_context or "(none)"),
        "YESTERDAY'S HEADLINES:\n" + wrap_source("yesterday", "\n".join(yesterday_headlines) or "(none)"),
    ])
    if guidance and guidance.preferences:
        prompt = Guidance(guidance.preferences, []).block() + "\n\n" + prompt
    digest, _ = llm.generate(settings.synth_models, prompt, schema=Digest, system=system,
                             temperature=0.3, low_thinking=False)
    return digest
