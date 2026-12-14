"""Resolve a feedback issue to the digest it refers to, its "#N" items and their triage rows; or search for
a story the reader says we missed.

  python -m digest.feedback_resolve --issue 12
  python -m digest.feedback_resolve --ref "#3" --created 2026-11-05T13:00:00Z
  python -m digest.feedback_resolve --search "Mistral Large 4 release" --created 2026-11-05T13:00:00Z
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

import numpy as np

from .cluster import EMBED_PREFIX

ET = ZoneInfo("America/New_York")
DELIVERY = time(8, 0)  # the Shortcut sends the morning digest at 08:00 ET
REF_RE = re.compile(r"#(\d+)\b")
SEARCH_DAYS = 2
TOP_K = 5


def archive_dates(archive_dir: Path) -> list[date]:
    return sorted(date.fromisoformat(p.stem) for p in archive_dir.glob("*.json")
                  if re.fullmatch(r"\d{4}-\d{2}-\d{2}", p.stem))


def resolve_date(created: datetime, dates: list[date]) -> date | None:
    """The latest digest delivered (08:00 ET) before the feedback was written; else the latest on or before that day."""
    delivered = [d for d in dates if datetime.combine(d, DELIVERY, ET) <= created]
    if delivered:
        return max(delivered)
    same_or_before = [d for d in dates if d <= created.astimezone(ET).date()]
    return max(same_or_before) if same_or_before else None


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()] if path.exists() else []


def resolve_ref(n: int, day: date, out_dir: Path, state_dir: Path) -> dict:
    archive = json.loads((out_dir / "archive" / f"{day.isoformat()}.json").read_text())
    item = archive["items"].get(str(n))
    if item is None:
        return {"ref": f"#{n}", "digest_date": day.isoformat(),
                "error": f"no item #{n} in that digest (it has {len(archive['items'])} items)"}
    rows = read_jsonl(state_dir / "triage_log" / f"{day.isoformat()}.jsonl")
    row = next((r for r in rows if r.get("run_id") == archive["run_id"] and r["id"] == item["cluster_id"]), None)
    return {"ref": f"#{n}", "digest_date": day.isoformat(), "item": item, "triage_row": row}


# ---------- "you missed X" ----------

def _published_ids(out_dir: Path, day: str) -> set[str]:
    p = out_dir / "archive" / f"{day}.json"
    return {it["cluster_id"] for it in json.loads(p.read_text())["items"].values()} if p.exists() else set()


def diagnose(row: dict, day: str, later_rows: list[tuple[str, dict]], out_dir: Path) -> str:
    b = row.get("bucket")
    if b == "publish":
        if row["id"] in _published_ids(out_dir, day):
            return f"published on {day}"
        return f"passed triage on {day} (final {row.get('final')}) but was cut by synthesis or section caps"
    if b == "drop":
        if row.get("follow_up_of"):
            return f"dropped on {day} as a follow-up without new material (of: {row['follow_up_of']})"
        return f"scored too low on {day} (final {row.get('final')})"
    if b == "hold":
        urls = {i["url"] for i in row.get("items", [])}
        for d, r in later_rows:
            if r.get("bucket") == "publish" and urls & {i["url"] for i in r.get("items", [])}:
                return f"held on {day}, then published on {d}"
        return f"held on {day} (waiting for engagement) and never published"
    if b == "unscored":
        return f"triage returned no score on {day}"
    return f"bucket {b} on {day}"


def search(query: str, day: date, out_dir: Path, state_dir: Path,
           embed: Callable[[list[str]], list[list[float]]]) -> dict:
    days = [(day - timedelta(days=k)).isoformat() for k in range(SEARCH_DAYS - 1, -1, -1)]
    later = sorted(p.stem for p in (state_dir / "triage_log").glob("*.jsonl") if p.stem >= days[0])
    rows = [(d, r) for d in later for r in read_jsonl(state_dir / "triage_log" / f"{d}.jsonl")]
    cands = []  # (title, kind, payload)
    for d, r in rows:
        if d in days:
            for it in r.get("items") or [{"title": r["title"]}]:
                cands.append((it["title"], "triage", (d, r)))
    triaged_urls = {i["url"] for _, r in rows for i in r.get("items", [])}
    for d in days:
        for r in read_jsonl(state_dir / "ingest_log" / f"{d}.jsonl"):
            if r["url"] not in triaged_urls:
                cands.append((r["title"], "ingest", (d, r)))
    if not cands:
        return {"query": query, "days": days, "candidates": [],
                "diagnosis": "never ingested: nothing logged in these days"}
    vecs = np.array(embed([EMBED_PREFIX + query] + [EMBED_PREFIX + t for t, _, _ in cands]), dtype=np.float32)
    vecs /= np.linalg.norm(vecs, axis=1, keepdims=True) + 1e-9
    sims = vecs[1:] @ vecs[0]
    out, seen = [], set()
    for k in np.argsort(-sims):
        title, kind, (d, r) = cands[k]
        key = (kind, d, r.get("id") or r.get("url"), r.get("run_id"))
        if key in seen:
            continue
        seen.add(key)
        if kind == "triage":
            diag = diagnose(r, d, [(dd, rr) for dd, rr in rows if dd > d], out_dir)
            out.append({"similarity": round(float(sims[k]), 3), "title": title, "cluster_id": r["id"],
                        "date": d, "scores": r.get("scores"), "diagnosis": diag})
        else:
            out.append({"similarity": round(float(sims[k]), 3), "title": title, "url": r["url"], "date": d,
                        "source": r["source"],
                        "diagnosis": "ingested but not triaged: already seen in an earlier run"})
        if len(out) == TOP_K:
            break
    return {"query": query, "days": days, "candidates": out,
            "note": "If no candidate is clearly the same story, it was never ingested "
                    "(not in our sources, or removed by a source filter)."}


# ---------- CLI ----------

def gh_issue(n: int) -> dict:
    r = subprocess.run(["gh", "issue", "view", str(n), "--json", "title,body,createdAt"],
                       check=True, capture_output=True, text=True)
    return json.loads(r.stdout)


def _parse_created(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def main(argv: list[str] | None = None) -> None:
    from .config import load_settings
    from .llm import LLM

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--issue", type=int, help="read createdAt and #N refs from this GitHub issue")
    ap.add_argument("--ref", action="append", default=[], help='item reference like "#3" (repeatable)')
    ap.add_argument("--created", help="feedback time (ISO 8601); defaults to the issue's createdAt or now")
    ap.add_argument("--search", help="free-text description of a story the reader says was missed")
    args = ap.parse_args(argv)

    settings = load_settings()
    refs = [int(m) for r in args.ref for m in REF_RE.findall(r)]
    created = _parse_created(args.created) if args.created else None
    if args.issue:
        issue = gh_issue(args.issue)
        created = created or _parse_created(issue["createdAt"])
        refs += [int(m) for m in REF_RE.findall(issue["body"] or "")]
    created = created or datetime.now(ET)
    day = resolve_date(created, archive_dates(settings.out_dir / "archive"))
    result: dict = {"created": created.isoformat(), "digest_date": day.isoformat() if day else None}
    if day is None:
        result["error"] = "no digest archive on or before that date"
    else:
        result["items"] = [resolve_ref(n, day, settings.out_dir, settings.state_dir) for n in dict.fromkeys(refs)]
        if args.search:
            llm = LLM(settings.gemini_api_key, pace_s=0)
            result["search"] = search(args.search, created.astimezone(ET).date(), settings.out_dir,
                                      settings.state_dir, lambda t: llm.embed(settings.embed_model, t))
        elif not refs:
            result["hint"] = "no #N reference found; for a missed story use --search \"<description>\""
    json.dump(result, sys.stdout, indent=1, ensure_ascii=False, default=str)
    print()


if __name__ == "__main__":
    main()
