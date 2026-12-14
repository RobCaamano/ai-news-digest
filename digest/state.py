"""All persistent state. Loaded once; written only by State.commit() (never in dry-run)."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np

SEEN_TTL_DAYS = 30
PUBLISHED_TTL_DAYS = 7
INGEST_LOG_TTL_DAYS = 14


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return default


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False, sort_keys=True) + "\n")


class State:
    def __init__(self, state_dir: Path):
        self.dir = state_dir
        self.last_run: dict = _read_json(state_dir / "last_run.json", {})
        self.seen: dict[str, str] = _read_json(state_dir / "seen.json", {})
        self.developing: dict[str, dict] = _read_json(state_dir / "developing.json", {})
        self.releases: dict[str, str] = _read_json(state_dir / "releases.json", {})
        self.sitemaps: dict[str, list[str]] = _read_json(state_dir / "sitemaps.json", {})
        self.models: dict[str, dict] = _read_json(state_dir / "models.json", {})
        self.source_health: dict[str, dict] = _read_json(state_dir / "source_health.json", {})
        self.published: list[dict] = _read_json(state_dir / "published.json", [])
        npz = state_dir / "published.npz"
        self.published_emb = np.load(npz)["emb"] if npz.exists() else np.zeros((0, 0), dtype=np.float32)
        # Written at commit:
        self.new_snapshots: dict[str, dict] = {}  # board -> snapshot
        self.triage_log: list[dict] = []
        self.ingest_log: list[dict] = []
        self.usage: dict = {}

    # ---- leaderboards ----
    def previous_snapshot(self, board: str, today: date) -> dict | None:
        """Latest snapshot strictly before today."""
        d = self.dir / "leaderboards" / board
        files = sorted(p for p in d.glob("*.json") if p.stem < today.isoformat()) if d.exists() else []
        return json.loads(files[-1].read_text()) if files else None

    # ---- published stories (cross-day) ----
    def add_published(self, entries: list[dict], embs: np.ndarray) -> None:
        if len(entries) == 0:
            return
        self.published.extend(entries)
        if self.published_emb.size == 0:
            self.published_emb = embs.astype(np.float32)
        else:
            self.published_emb = np.vstack([self.published_emb, embs.astype(np.float32)])

    def prune(self, today: date) -> None:
        cutoff = (today - timedelta(days=SEEN_TTL_DAYS)).isoformat()
        self.seen = {k: v for k, v in self.seen.items() if v >= cutoff}
        pcut = (today - timedelta(days=PUBLISHED_TTL_DAYS)).isoformat()
        keep = [i for i, p in enumerate(self.published) if p["date"] >= pcut]
        self.published = [self.published[i] for i in keep]
        if self.published_emb.size:
            self.published_emb = self.published_emb[keep]

    def commit(self, today: date, now: datetime, advance_last_run: bool = True, target: Path | None = None) -> None:
        """Write all state to self.dir, or to `target` (dry-run preview of what would be stored)."""
        self.prune(today)
        d = target or self.dir
        if advance_last_run:
            _write_json(d / "last_run.json", {"last_success": now.isoformat()})
        _write_json(d / "seen.json", self.seen)
        _write_json(d / "developing.json", self.developing)
        _write_json(d / "releases.json", self.releases)
        _write_json(d / "sitemaps.json", self.sitemaps)
        _write_json(d / "models.json", self.models)
        _write_json(d / "source_health.json", self.source_health)
        _write_json(d / "published.json", self.published)
        d.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(d / "published.npz", emb=self.published_emb.astype(np.float32))
        for board, snap in self.new_snapshots.items():
            _write_json(d / "leaderboards" / board / f"{today.isoformat()}.json", snap)
        if self.usage:
            _write_json(d / "usage" / f"{today.isoformat()}.json", self.usage)
        for name, rows in (("triage_log", self.triage_log), ("ingest_log", self.ingest_log)):
            if rows:
                p = d / name / f"{today.isoformat()}.jsonl"
                p.parent.mkdir(parents=True, exist_ok=True)
                with p.open("a") as f:
                    for row in rows:
                        f.write(json.dumps(row, ensure_ascii=False) + "\n")
        icut = (today - timedelta(days=INGEST_LOG_TTL_DAYS)).isoformat()
        for old in (d / "ingest_log").glob("*.jsonl"):
            if old.stem < icut:
                old.unlink()
