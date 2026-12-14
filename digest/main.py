"""CLI + orchestration: python -m digest.main --mode daily [--dry-run] [--since ISO8601]"""
from __future__ import annotations

import argparse
import json
import logging
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

from . import cluster as clus
from . import feedback as fb
from . import leaderboards as lb
from . import registry
from .config import Settings, load_settings
from .enrich import enrich
from .health import silent_sources, update_health
from .http import make_client
from .llm import LLM, LLMUnavailable
from .models import SOURCE_RANK, Cluster, Item, Scored
from .render import number_stories, render
from .sources import Ctx, fetch_all
from .sources.hf import refresh_upvotes
from .sources.hn import refresh_points
from .standings import models_section
from .state import State
from .synth import synthesize
from .triage import apply_same_story, bucket, cluster_brief, final_score, rank, triage
from .validate import degraded_sections, validate

log = logging.getLogger("digest")
ET = ZoneInfo("America/New_York")
DEGRADED_N = 10
FULL_READ_N = 8        # top-ranked clusters that get the large source-text budget
FULL_READ_WORDS = 2000
BRIEF_WORDS = 700
CREDITS = {"artificial_analysis": "artificialanalysis.ai", "lmarena_text": "lmarena.ai", "lmarena_coding": "lmarena.ai",
           "lmarena_agent": "lmarena.ai", "lmarena_webdev": "lmarena.ai"}  # webdev: older registry entries


# ---------- small helpers ----------

def window_start(state: State, now: datetime, settings: Settings, since: datetime | None) -> datetime:
    if since:
        return since
    last = state.last_run.get("last_success")
    if last:
        return datetime.fromisoformat(last) - timedelta(hours=settings.overlap_hours)
    return now - timedelta(hours=settings.first_run_hours)


def restore_developing(state: State, fresh: list[Item], ctx: Ctx) -> list[Item]:
    """Bring held items back for re-triage, with refreshed engagement where possible."""
    fresh_ids = {i.id for i in fresh}
    back = []
    for entry in state.developing.values():
        for raw in entry["items"]:
            item = Item.model_validate(raw)
            item.extra["held"] = True
            if item.id in fresh_ids:
                continue  # a fresh copy (with current signal) is already in this run
            pts = None
            if item.extra.get("hn_id"):
                pts = refresh_points(ctx, item.extra["hn_id"])
            elif item.extra.get("arxiv_id"):
                pts = refresh_upvotes(ctx, item.extra["arxiv_id"])
            ref = ctx.settings.signal_ref.get(item.source)
            if pts is not None and ref:
                item.signal, item.signal_norm = pts, pts / ref
            back.append(item)
    for i in fresh:
        if any(i.id == r["id"] for e in state.developing.values() for r in e["items"]):
            i.extra["held"] = True
    state.developing = {}
    return back


def event_scored(cid: str, board: str, ev: dict, text: str) -> Scored:
    """Leaderboard events are scored in code (no LLM): they're independent data."""
    major = board in ("lmarena_text", "artificial_analysis")
    t, r = ev["type"], ev["rank"]
    if t == "new_leader":
        impact = 9 if major else 8
    elif t == "new_entry":
        impact = 8 if r <= 3 else 6
    elif t == "confirmed":
        impact = 7
    else:  # moved
        impact = 7 if r <= 3 else 5
    return Scored(id=cid, category="benchmark", impact=impact, novelty=7, evidence="independent", one_liner=text)


def code_rank(clusters: list[Cluster]) -> list[tuple[Cluster, None]]:
    """Fallback ranking without the LLM: corroboration, authority, engagement."""
    return [(c, None) for c in sorted(
        clusters, key=lambda c: (-c.corroboration, SOURCE_RANK.get(c.primary.kind, 9), -c.signal_norm))]


def triage_row(c: Cluster, s: Scored | None, decision: str, run_id: str, brief: str | None = None) -> dict:
    """One row per cluster per run, including the exact triage input (brief) so it can be replayed."""
    return {
        "run_id": run_id, "id": c.id, "title": c.primary.title, "url": c.primary.url, "kind": c.primary.kind,
        "sources": sorted({i.source for i in c.items}), "corroboration": c.corroboration,
        "signal_norm": round(c.signal_norm, 3), "follow_up_of": c.follow_up_of, "was_held": c.was_held,
        "scores": s.model_dump() if s else None,
        "final": round(final_score(s, c), 2) if s else None, "bucket": decision,
        "brief": brief,
        "items": [{"title": i.title, "url": i.url, "source": i.source, "signal": i.signal} for i in c.items],
    }


def archive_record(run_id: str, today, sections: dict, clusters: dict[str, Cluster],
                   scores: dict[str, Scored]) -> dict:
    """Number -> story mapping for the digest as rendered; feedback "#N" resolves through this."""
    items = {}
    for n, sec, st in number_stories(sections):
        c, s = clusters.get(st.cluster_id), scores.get(st.cluster_id)
        items[str(n)] = {
            "cluster_id": st.cluster_id, "headline": st.headline, "section": sec,
            "category": s.category if s else None, "impact": s.impact if s else None,
            "novelty": s.novelty if s else None,
            "final_score": round(final_score(s, c), 2) if s and c else None,
            "evidence": s.evidence if s else None,
            "sources": sorted({i.source for i in c.items}) if c else [],
            "url": st.links[0] if st.links else None,
        }
    return {"run_id": run_id, "date": today.isoformat(), "kind": "daily", "items": items}


def record_published(state: State, sections: dict, by_id: dict, centroid_of: dict, today) -> None:
    """Remember today's cited stories (headline + embedding) for cross-day follow-up detection."""
    entries, embs = [], []
    for sec in sections.values():
        for story in sec:
            cid = story.cluster_id
            if cid in centroid_of and cid in by_id:
                entries.append({"id": cid, "headline": story.headline, "date": today.isoformat(), "url": story.links[0]})
                embs.append(centroid_of[cid])
    if embs:
        state.add_published(entries, np.stack(embs))


def yesterday_headlines(state: State, today) -> list[str]:
    since = (today - timedelta(days=2)).isoformat()
    return [p["headline"] for p in state.published if since <= p["date"] < today.isoformat()]


# ---------- pipeline ----------

def run(settings: Settings, *, dry_run: bool = False, since: datetime | None = None,
        now: datetime | None = None, llm: LLM | None = None, client=None) -> str:
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(ET).date()
    run_id = now.isoformat(timespec="seconds")
    state = State(settings.state_dir)
    guidance = fb.load(settings.feedback_path, today)
    llm = llm or LLM(settings.gemini_api_key, pace_s=settings.llm_pace_s)
    client = client or make_client()
    ctx = Ctx(settings=settings, client=client, since=window_start(state, now, settings, since),
              now=now, releases=state.releases, llm=llm, sitemaps=state.sitemaps)
    log.info("window: since %s", ctx.since.isoformat())

    # 1-2. Ingest, normalize, drop seen
    items, health = fetch_all(ctx)
    state.ingest_log = [{"run_id": run_id, "title": i.title, "url": i.url, "source": i.source} for i in items]
    items = [i for i in items if i.id not in state.seen]
    items += restore_developing(state, items, ctx)
    log.info("%d new items after seen-filter", len(items))

    snapshots, lb_health = lb.fetch_snapshots(client, settings.aa_api_key)
    health.update(lb_health)

    # 3. Cluster (within run + against the last 7 days of published stories)
    clusters: list[Cluster] = []
    centroids = np.zeros((0, 768), dtype=np.float32)
    if items:
        # Feedback example headlines ride along in the same embed call (no extra request).
        texts = [clus.embed_text(i) for i in items] + [clus.EMBED_PREFIX + e.headline for e in guidance.examples]
        try:
            all_emb = np.array(llm.embed(settings.embed_model, texts), dtype=np.float32)
            emb, guidance.example_emb = all_emb[: len(items)], all_emb[len(items):]
        except Exception as e:  # no embeddings: fall back to same-URL grouping only
            log.error("embedding failed, clustering by URL only: %s", e)
            emb = np.zeros((len(items), 768), dtype=np.float32)
        clusters, centroids = clus.build_clusters(items, emb, settings.cluster_same_story, settings.cluster_borderline)
        clus.tag_follow_ups(clusters, centroids, state.published, state.published_emb, settings.cluster_same_story)
    centroid_of = {c.id: centroids[k] for k, c in enumerate(clusters)}
    log.info("%d clusters", len(clusters))

    # 4-5. Triage and bucket
    degraded, triage_ok = False, True
    scores: dict[str, Scored] = {}
    briefs = {c.id: cluster_brief(c) for c in clusters}
    try:
        scores = triage(llm, settings, clusters, guidance, centroid_of) if clusters else {}
        clusters = apply_same_story(clusters, scores)
    except LLMUnavailable as e:
        log.error("triage unavailable: %s", e)
        triage_ok, degraded = False, True

    published: list[tuple[Cluster, Scored]] = []
    if triage_ok:
        for c in clusters:
            s = scores.get(c.id)
            decision = bucket(s, c, now, settings) if s else "unscored"
            state.triage_log.append(triage_row(c, s, decision, run_id, briefs.get(c.id)))
            if decision == "hold":
                state.developing[c.primary.id] = {"first_seen": now.isoformat(),
                                                  "items": [i.model_dump(mode="json") for i in c.items]}
                continue
            if decision == "unscored":
                continue  # not marked seen: retried next run
            for i in c.items:
                state.seen[i.id] = today.isoformat()
            if decision == "publish":
                published.append((c, s))
    ranked = rank(published)
    log.info("published %d clusters (held %d)", len(ranked), len(state.developing))

    # 6. Enrich: the top-ranked stories get a full-read budget, the rest a shorter one.
    enrich(client, [c for c, _ in ranked],
           [FULL_READ_WORDS if k < FULL_READ_N else BRIEF_WORDS for k in range(len(ranked))])

    # 7. Registry + leaderboards
    new_models: list[str] = []
    if triage_ok:
        releases = [c for c, s in ranked if s.category == "model_release"]
        if releases:
            try:
                result = registry.extract(llm, settings, releases)
                new_models = registry.upsert(state.models, result, {c.id: c for c in releases}, today.isoformat())
            except LLMUnavailable as e:
                log.error("registry extraction unavailable: %s", e)
    events: list[tuple[str, dict]] = []
    event_clusters: dict[str, Cluster] = {}
    event_scores: dict[str, Scored] = {}
    had_previous: dict[str, bool] = {}
    for board, snap in snapshots.items():
        state.new_snapshots[board] = snap
        prev = state.previous_snapshot(board, today)
        had_previous[board] = prev is not None
        events += [(board, ev) for ev in lb.diff(prev, snap)]
        events += [(board, ev) for ev in registry.apply_leaderboard(state.models, board, snap)]
    for n, (board, ev) in enumerate(events, 1):
        item = lb.event_items(board, [ev], now)[0]
        c = clus.make_cluster(f"lb{n}", [item])
        c.text = item.summary
        s = event_scored(c.id, board, ev, item.title)
        event_clusters[c.id], event_scores[c.id] = c, s
        decision = "publish" if final_score(s, c) >= settings.publish_threshold else "drop"
        state.triage_log.append(triage_row(c, s, decision, run_id))
        if decision == "publish":
            published.append((c, s))
    ranked = rank(published)

    # 8-9. Synthesize, validate, attach links
    by_id = {c.id: c for c, _ in ranked}
    caps = {"top": settings.cap_top, "quick_hits": settings.cap_quick,
            "research": settings.cap_research, "platform": settings.cap_platform}
    quiet = False
    reg_ctx = registry.context_for(state.models, [c for c, _ in ranked])
    if degraded:
        sections = degraded_sections(code_rank(clusters), DEGRADED_N)
    elif not ranked:
        sections, quiet = {k: [] for k in caps}, True
    else:
        try:
            digest = synthesize(llm, settings, ranked, reg_ctx, yesterday_headlines(state, today), guidance)
            sections = validate(digest, by_id, scores | {c.id: s for c, s in ranked}, caps)
            quiet = digest.quiet_day
        except LLMUnavailable as e:
            log.error("synthesis unavailable: %s", e)
            degraded = True
            sections = degraded_sections(ranked, DEGRADED_N)

    # Leaderboard attribution (required by Artificial Analysis) when their data is used.
    cited = {s.cluster_id for sec in sections.values() for s in sec}
    boards_used = {by_id[cid].primary.source for cid in cited if cid in by_id and by_id[cid].primary.kind == "leaderboard"}
    if reg_ctx and not degraded:
        boards_used |= {b for b in CREDITS if f'"{b}"' in reg_ctx}
    models_block = models_section(snapshots, had_previous, events, new_models, state.models)
    if models_block:
        boards_used |= set(snapshots)
    credits = sorted({CREDITS[b] for b in boards_used})

    # 10. Render
    enabled = [s["name"] for s in settings.sources if s.get("enabled", True)
               and not (s.get("handler") == "search" and not settings.search_enabled)] + list(lb_health)
    update_health(state.source_health, health, today.isoformat())
    silent = silent_sources(state.source_health, enabled, settings.source_silent_days)
    text = render(today.isoformat(), sections, quiet_day=quiet, silent=silent, degraded=degraded, credits=credits,
                  models_block=models_block)

    # 11. Outputs, state, usage
    archive = archive_record(run_id, today, sections, {c.id: c for c in clusters} | event_clusters,
                             scores | event_scores)
    usage = {"date": today.isoformat(), "total_calls": sum(u["calls"] for u in llm.usage.values()),
             "by_model": dict(llm.usage)}
    out = settings.out_dir
    if dry_run:
        # Real state/ is never touched; out/dry/state/ shows exactly what a real run would store.
        dry = out / "dry"
        shutil.rmtree(dry, ignore_errors=True)
        dry.mkdir(parents=True)
        (dry / "latest.txt").write_text(text)
        (dry / "archive").mkdir()
        (dry / "archive" / f"{today.isoformat()}.json").write_text(json.dumps(archive, indent=1, ensure_ascii=False))
        record_published(state, sections, by_id, centroid_of, today)
        state.usage = usage
        state.commit(today, now, advance_last_run=triage_ok, target=dry / "state")
        print(text)
        print(json.dumps(usage, indent=1), file=sys.stderr)
        return text

    (out / "archive").mkdir(parents=True, exist_ok=True)
    (out / "latest.txt").write_text(text)
    (out / "archive" / f"{today.isoformat()}.txt").write_text(text)
    (out / "archive" / f"{today.isoformat()}.json").write_text(json.dumps(archive, indent=1, ensure_ascii=False))
    record_published(state, sections, by_id, centroid_of, today)
    state.usage = usage
    state.commit(today, now, advance_last_run=triage_ok)
    log.info("usage: %s", json.dumps(usage))
    return text


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Daily AI digest")
    ap.add_argument("--mode", choices=["daily"], default="daily")
    ap.add_argument("--dry-run", action="store_true", help="print digest; write only out/dry/; no state changes")
    ap.add_argument("--since", type=datetime.fromisoformat, help="override window start (ISO8601, UTC if no tz)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", stream=sys.stderr)
    for noisy in ("httpx", "google_genai", "trafilatura"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    since = args.since
    if since and since.tzinfo is None:
        since = since.replace(tzinfo=timezone.utc)
    settings = load_settings()
    if not settings.gemini_api_key:
        sys.exit("GEMINI_API_KEY is not set")
    run(settings, dry_run=args.dry_run, since=since)


if __name__ == "__main__":
    main()
