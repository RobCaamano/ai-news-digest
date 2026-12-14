"""Leaderboard snapshots (Artificial Analysis, LMArena) and code-side diffing into benchmark events."""
from __future__ import annotations

import logging
import re
import time
from datetime import datetime

import httpx

from .models import Item
from .normalize import url_hash

log = logging.getLogger(__name__)

TOP_N = 50
NEW_ENTRY_MAX_RANK = 15
MOVE_MIN = 3

LMARENA_ROWS = ("https://datasets-server.huggingface.co/rows?dataset=lmarena-ai/leaderboard-dataset"
                "&config={config}&split=latest&offset={offset}&length={length}")
PAGE = 100
MAX_PAGES = 40  # rows are grouped by category (overall first, then alphabetical); coding starts around row 800
PAGE_ATTEMPTS, RETRY_S = 3, 5  # the datasets-server intermittently answers 500/502
BOARDS = {
    "lmarena_text": {"label": "LMArena Text", "url": "https://lmarena.ai/leaderboard/text",
                     "config": "text", "category": "overall"},
    "lmarena_coding": {"label": "LMArena Text (Coding)", "url": "https://lmarena.ai/leaderboard/text/coding",
                       "config": "text", "category": "coding"},
    "lmarena_agent": {"label": "LMArena Agent", "url": "https://lmarena.ai/leaderboard/agent",
                      "config": "agent", "category": "overall"},
    "artificial_analysis": {"label": "Artificial Analysis Intelligence Index",
                            "url": "https://artificialanalysis.ai/models"},
}
AA_URL = "https://artificialanalysis.ai/api/v2/language/models/free"  # paginated; the free tier has no coding index
AA_MAX_PAGES = 10


def fetch_lmarena(client: httpx.Client, config: str, category: str) -> dict:
    """Page through /rows until this category's top rows are collected. (The /filter endpoint would be one
    request, but it returned 500/502 on most calls when tested.)"""
    rows: list[dict] = []
    for page in range(MAX_PAGES):
        url = LMARENA_ROWS.format(config=config, offset=page * PAGE, length=PAGE)
        for attempt in range(PAGE_ATTEMPTS):
            try:
                r = client.get(url, timeout=30)
                r.raise_for_status()
                break
            except httpx.HTTPError:
                if attempt == PAGE_ATTEMPTS - 1:
                    raise
                time.sleep(RETRY_S)
        got = [x["row"] for x in r.json()["rows"]]
        rows += [x for x in got if x.get("category") == category]
        if len(got) < PAGE or len(rows) >= TOP_N or (rows and got[-1].get("category") != category):
            break
    rows.sort(key=lambda x: x["rank"])
    if not rows:
        raise ValueError(f"no {category} rows")
    return {
        "as_of": rows[0].get("leaderboard_publish_date"),
        # Arena boards report an Elo-style "rating"; the agent board reports a task "score" instead.
        "entries": [{"model": x["model_name"], "org": x.get("organization"), "rank": int(x["rank"]),
                     "score": round(float(x["rating"]), 1) if x.get("rating") is not None
                     else round(float(x["score"]), 3)} for x in rows[:TOP_N]],
    }


def fetch_aa(client: httpx.Client, key: str) -> dict:
    models = []
    for page in range(1, AA_MAX_PAGES + 1):
        r = client.get(AA_URL, headers={"x-api-key": key}, params={"page": page}, timeout=30)
        r.raise_for_status()
        body = r.json()
        for m in body.get("data", []):
            score = (m.get("evaluations") or {}).get("artificial_analysis_intelligence_index")
            if score is not None:
                models.append((float(score), m.get("name"), (m.get("model_creator") or {}).get("name")))
        if not (body.get("pagination") or {}).get("has_more"):
            break
    models.sort(key=lambda x: -x[0])
    entries, rank, prev = [], 0, None
    for i, (score, name, org) in enumerate(models[:TOP_N]):
        if score != prev:
            rank, prev = i + 1, score
        entries.append({"model": name, "org": org, "rank": rank, "score": score})
    return {"as_of": datetime.now().date().isoformat(), "entries": entries}


def fetch_snapshots(client: httpx.Client, aa_key: str) -> tuple[dict[str, dict], dict[str, tuple[int, str | None]]]:
    snaps, health = {}, {}
    for board, meta in BOARDS.items():
        if board == "artificial_analysis" and not aa_key:
            continue
        try:
            snaps[board] = (fetch_aa(client, aa_key) if board == "artificial_analysis"
                            else fetch_lmarena(client, meta["config"], meta["category"]))
            health[board] = (len(snaps[board]["entries"]), None)
        except Exception as e:
            log.warning("leaderboard %s failed: %s", board, e)
            health[board] = (0, f"{type(e).__name__}: {str(e)[:200]}")
    return snaps, health


def diff(prev: dict | None, cur: dict) -> list[dict]:
    """Events: new_leader, new_entry (rank <= 15), moved (|Δ| >= 3 or any change within the top 3).
    No previous snapshot = baseline, no events. An unchanged publish date = no events."""
    if not prev or not prev.get("entries") or prev.get("as_of") == cur.get("as_of") and prev["entries"] == cur["entries"]:
        return []
    old = {e["model"]: e["rank"] for e in prev["entries"]}
    events = []
    leader_prev = min(prev["entries"], key=lambda e: e["rank"])["model"]
    leader = min(cur["entries"], key=lambda e: e["rank"])
    if leader["model"] != leader_prev:
        events.append({"type": "new_leader", "model": leader["model"], "rank": 1, "score": leader["score"],
                       "previous": leader_prev})
    for e in cur["entries"]:
        m, r = e["model"], e["rank"]
        if m == leader["model"] and events and events[0]["type"] == "new_leader":
            continue
        if m not in old:
            if r <= NEW_ENTRY_MAX_RANK:
                events.append({"type": "new_entry", "model": m, "rank": r, "score": e["score"]})
        elif old[m] != r and (abs(old[m] - r) >= MOVE_MIN or min(old[m], r) <= 3):
            events.append({"type": "moved", "model": m, "rank": r, "from_rank": old[m], "score": e["score"]})
    return events


def describe(board: str, ev: dict) -> str:
    label = BOARDS[board]["label"]
    t = ev["type"]
    if t == "new_leader":
        return f"{ev['model']} is the new #1 on {label} (score {ev['score']}), overtaking {ev['previous']}"
    if t == "new_entry":
        return f"{ev['model']} enters {label} at #{ev['rank']} (score {ev['score']})"
    if t == "moved":
        return f"{ev['model']} moves from #{ev['from_rank']} to #{ev['rank']} on {label}"
    if t == "confirmed":
        return f"{ev['model']}, previously known only from self-reported claims, is now independently confirmed at #{ev['rank']} on {label}"
    return f"{ev['model']}: {t} on {label}"


def event_items(board: str, events: list[dict], now: datetime) -> list[Item]:
    items = []
    for ev in events:
        text = describe(board, ev)
        url = BOARDS[board]["url"]
        items.append(Item(
            # Unique per event so seen.json doesn't suppress tomorrow's events on the same board page.
            id=url_hash(f"{url}#{ev['type']}-{ev['model']}-{ev['rank']}-{now.date()}"),
            source=board, kind="leaderboard", title=text, url=url,
            summary=text + " (independent leaderboard data)", published=now, extra={"event": ev, "board": board},
        ))
    return items


def norm_name(s: str) -> str:
    """'Claude Opus 5.5 (High)' -> 'claudeopus55'"""
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\(.*?\)", "", s.lower()))
