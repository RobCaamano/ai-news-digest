"""Replay the last N days of logged triage inputs under the current rules and report what would change.

  python -m digest.tune.replay --days 7      (writes out/tune/replay.md; at most one triage call per day)
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime, timedelta

from .. import feedback as fb
from ..config import Settings, load_settings
from ..feedback_resolve import ET, read_jsonl
from ..llm import LLM, LLMUnavailable
from ..models import Scored
from ..triage import score_value, triage_briefs

PER_DAY = 25
# Measured 2026-11-05: replaying a day under UNCHANGED rules moved items up to ~14 ranks and flipped one
# story across the publish line, so only consistent, directional changes mean anything.
NOISE_NOTE = ("_Triage is not deterministic: even with unchanged rules a replay moves some stories by several ranks "
              "and can flip a borderline story. Look for changes that consistently match the edit's intent._")  # one triage batch per day keeps a replay within free-tier limits


def replay_bucket(s: Scored, row: dict, threshold: float) -> str:
    """The deterministic part of bucketing. The developing hold depends on live timing, so it isn't replayed."""
    if row.get("follow_up_of") and not s.follow_up_material:
        return "drop"
    if s.impact >= 9:
        return "publish"
    return "publish" if score_value(s, row["corroboration"], row["signal_norm"]) >= threshold else "drop"


def select_rows(rows: list[dict], threshold: float, n: int = PER_DAY) -> list[dict]:
    """The last run of the day; its published rows first, then the ones closest to the publish line."""
    rows = [r for r in rows if r.get("brief") and r.get("scores")]
    if not rows:
        return []
    last = max(r["run_id"] for r in rows)
    rows = [r for r in rows if r["run_id"] == last]
    return sorted(rows, key=lambda r: (r["bucket"] != "publish", abs(r["final"] - threshold)))[:n]


def _rank(rows: list[dict], key) -> dict[str, int]:
    return {r["id"]: k for k, r in enumerate(sorted(rows, key=key), 1)}


def day_report(day: str, rows: list[dict], new: dict[str, Scored], threshold: float) -> list[str]:
    scored = [r for r in rows if r["id"] in new]
    new_final = {r["id"]: score_value(new[r["id"]], r["corroboration"], r["signal_norm"]) for r in scored}
    old_rank = _rank(scored, lambda r: -r["final"])
    new_rank = _rank(scored, lambda r: -new_final[r["id"]])
    lines = [f"### {day} ({len(scored)} stories replayed)"]
    for r in scored:
        was, now = r["bucket"] == "publish", replay_bucket(new[r["id"]], r, threshold) == "publish"
        if was != now:
            verb = "now published" if now else "no longer published"
            lines.append(f"- {verb}: {r['title']} (final {r['final']} → {new_final[r['id']]:.2f})")
    moves = sorted(scored, key=lambda r: -abs(old_rank[r["id"]] - new_rank[r["id"]]))
    for r in moves[:5]:
        d = old_rank[r["id"]] - new_rank[r["id"]]
        if abs(d) >= 2:
            lines.append(f"- rank {old_rank[r['id']]} → {new_rank[r['id']]}: {r['title']} "
                         f"(impact {r['scores']['impact']} → {new[r['id']].impact})")
    if len(lines) == 1:
        lines.append("- no change")
    return lines


def replay(settings: Settings, llm: LLM, days: int, today) -> str:
    guidance = fb.load(settings.feedback_path, today)
    out = [f"## Replay: last {days} days under the proposed rules", "",
           NOISE_NOTE, ""]
    for k in range(days, 0, -1):
        day = (today - timedelta(days=k - 1)).isoformat()
        rows = select_rows(read_jsonl(settings.state_dir / "triage_log" / f"{day}.jsonl"), settings.publish_threshold)
        if not rows:
            continue
        try:
            new = triage_briefs(llm, settings, [(r["id"], r["brief"]) for r in rows], guidance)
        except LLMUnavailable as e:
            out += [f"### {day}", f"- replay failed: {e}"]
            continue
        out += day_report(day, rows, new, settings.publish_threshold)
    if len(out) == 4:
        out.append("No logged triage inputs to replay.")
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--days", type=int, default=7)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    settings = load_settings()
    settings.triage_batch = PER_DAY
    report = replay(settings, LLM(settings.gemini_api_key, pace_s=settings.llm_pace_s), args.days,
                    datetime.now(ET).date())
    path = settings.out_dir / "tune" / "replay.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report)
    print(report)


if __name__ == "__main__":
    main()
