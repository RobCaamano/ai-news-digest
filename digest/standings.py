"""📊 Models & Leaderboards section, built entirely in code from snapshots, events and the registry."""
from __future__ import annotations

from .leaderboards import BOARDS, describe, norm_name

TOP_N = 10


def _claims(m: dict) -> str:
    return "; ".join(f"{c['benchmark']} {c['score']} (self-reported)" for c in m.get("claims", [])[:4])


def _model_line(name: str, m: dict) -> str:
    facts = [x for x in (m.get("lab"), m.get("params"), m.get("context") and f"{m['context']} context",
                         m.get("pricing"), "open weights" if m.get("open_weights") else None) if x]
    line = f"• {name}" + (f" ({', '.join(facts)})" if facts else "")
    claims = _claims(m)
    if claims:
        line += f": {claims}"
    ranks = [f"#{v['rank']} on {BOARDS[b]['label']}" for b, v in m.get("leaderboard", {}).items() if b in BOARDS]
    if ranks:
        line += f". Independently: {', '.join(ranks)}"
    return line


def _top(entries: list[dict]) -> list[str]:
    return [f"{n}. {e['model']} ({e['score']:g})" for n, e in enumerate(entries[:TOP_N], 1)]


def _board(board: str, snap: dict) -> str:
    """Top 10 with one row per model (its best variant), then the raw top 10 if it differs."""
    ranked = sorted(snap["entries"], key=lambda e: e["rank"])
    best: dict[str, dict] = {}
    for e in ranked:
        best.setdefault(norm_name(e["model"]), e)
    per_model = list(best.values())
    header = f"{BOARDS[board]['label']} (as of {snap.get('as_of') or 'today'})"
    if per_model[:TOP_N] == ranked[:TOP_N]:
        return "\n".join([header, *_top(ranked)])
    return "\n".join([header, "By model:", *_top(per_model), "All variants:", *_top(ranked)])


def models_section(snapshots: dict[str, dict], had_previous: dict[str, bool], events: list[tuple[str, dict]],
                   new_models: list[str], registry: dict[str, dict]) -> str:
    """Plain-text section; empty string if there's nothing to show."""
    blocks = []
    for board, snap in snapshots.items():
        blocks.append(_board(board, snap))
    if events:
        blocks.append("Changes since last snapshot:\n" + "\n".join(f"• {describe(b, ev)}" for b, ev in events))
    elif snapshots:
        baseline = [BOARDS[b]["label"] for b in snapshots if not had_previous.get(b)]
        blocks.append("Baseline recorded today; rank changes are reported from the next run."
                      if baseline else "No rank changes since the last snapshot.")
    tracked = [n for n in new_models if n in registry]
    if tracked:
        blocks.append("New models tracked today:\n" + "\n".join(_model_line(n, registry[n]) for n in tracked))
    if not blocks:
        return ""
    return "📊 Models & Leaderboards\n" + "\n\n".join(blocks)
