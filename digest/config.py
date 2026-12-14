"""Settings from env + YAML config."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def _list(name: str, default: str) -> list[str]:
    return [s.strip() for s in os.environ.get(name, default).split(",") if s.strip()]


def _tunable(tunables: dict, key: str, default, cast):
    """Env (UPPER_CASE) overrides config/settings.yaml, which overrides the code default."""
    return cast(os.environ.get(key.upper(), tunables.get(key, default)))


def _bool(name: str, default: bool) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Settings:
    root: Path = ROOT
    gemini_api_key: str = ""
    aa_api_key: str = ""

    search_enabled: bool = False
    search_model: str = "gemini-2.5-flash"
    triage_models: list[str] = field(default_factory=list)
    synth_models: list[str] = field(default_factory=list)
    embed_model: str = "gemini-embedding-2"

    cluster_same_story: float = 0.86
    cluster_borderline: float = 0.84
    source_silent_days: int = 3

    cap_top: int = 5
    cap_quick: int = 8
    cap_research: int = 3
    cap_platform: int = 5

    triage_batch: int = 25
    llm_pace_s: float = 4.0
    publish_threshold: float = 5.0
    hold_low_signal: float = 0.5  # normalized signal below this counts as "low engagement"
    first_run_hours: int = 36
    overlap_hours: int = 2

    sources: list[dict] = field(default_factory=list)
    signal_ref: dict[str, float] = field(default_factory=dict)
    watchlist: list[dict] = field(default_factory=list)
    keywords: dict[str, list[str]] = field(default_factory=dict)

    @property
    def state_dir(self) -> Path:
        return self.root / "state"

    @property
    def out_dir(self) -> Path:
        return self.root / "out"

    @property
    def prompts_dir(self) -> Path:
        return self.root / "prompts"

    @property
    def feedback_path(self) -> Path:
        return self.root / "config" / "feedback.yaml"


def load_settings(root: Path = ROOT) -> Settings:
    cfg = root / "config"
    sources = yaml.safe_load((cfg / "sources.yaml").read_text())
    path = cfg / "settings.yaml"
    t = (yaml.safe_load(path.read_text()) or {}) if path.exists() else {}
    return Settings(
        root=root,
        gemini_api_key=os.environ.get("GEMINI_API_KEY", ""),
        aa_api_key=os.environ.get("ARTIFICIAL_ANALYSIS_API_KEY", ""),
        search_enabled=_bool("SEARCH_ENABLED", False),
        search_model=os.environ.get("SEARCH_MODEL", "gemini-2.5-flash"),
        triage_models=_list("TRIAGE_MODELS", "gemini-3.5-flash-lite,gemini-3.1-flash-lite"),
        synth_models=_list("SYNTH_MODELS", "gemini-3.8-flash,gemini-3.6-flash,gemini-3-flash-preview,gemini-3.5-flash-lite"),
        embed_model=os.environ.get("EMBED_MODEL", "gemini-embedding-2"),
        cluster_same_story=_tunable(t, "cluster_same_story", 0.86, float),
        cluster_borderline=_tunable(t, "cluster_borderline", 0.84, float),
        source_silent_days=_tunable(t, "source_silent_days", 3, int),
        cap_top=_tunable(t, "cap_top", 5, int),
        cap_quick=_tunable(t, "cap_quick", 8, int),
        cap_research=_tunable(t, "cap_research", 3, int),
        cap_platform=_tunable(t, "cap_platform", 5, int),
        triage_batch=_tunable(t, "triage_batch", 25, int),
        llm_pace_s=_tunable(t, "llm_pace_s", 4.0, float),
        publish_threshold=_tunable(t, "publish_threshold", 5.0, float),
        hold_low_signal=_tunable(t, "hold_low_signal", 0.5, float),
        sources=sources["sources"],
        signal_ref=sources.get("signal_ref", {}),
        watchlist=yaml.safe_load((cfg / "watchlist.yaml").read_text())["repos"],
        keywords=yaml.safe_load((cfg / "keywords.yaml").read_text()),
    )
