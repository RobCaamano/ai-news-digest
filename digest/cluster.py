"""Embedding clustering: within-run union-find, borderline pairs for triage, cross-day follow-ups."""
from __future__ import annotations

import numpy as np

from .models import SOURCE_RANK, Cluster, Item

# gemini-embedding-2 has no task_type; it takes a task prefix instead.
EMBED_PREFIX = "task: sentence similarity | query: "


def embed_text(item: Item) -> str:
    # Code-generated summaries (HN points, HF likes) are identical boilerplate across items and would
    # dominate the embedding, making unrelated items look alike; embed only real text.
    if item.extra.get("meta_summary") or not item.summary:
        return f"{EMBED_PREFIX}{item.title}"
    return f"{EMBED_PREFIX}{item.title}. {item.summary[:300]}"


def unit_rows(m: np.ndarray) -> np.ndarray:
    m = np.asarray(m, dtype=np.float32)
    norms = np.linalg.norm(m, axis=1, keepdims=True)
    return m / np.where(norms == 0, 1, norms)


class UnionFind:
    def __init__(self, n: int):
        self.parent = list(range(n))

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


def group(emb: np.ndarray, same: float, keys: list[str] | None = None,
          sources: list[str] | None = None) -> list[list[int]]:
    """Union-find over pairs with cosine >= same, gated by average linkage (the merged groups' mean
    pairwise similarity must also be >= same). Items with an equal key (same canonical URL seen via
    two sources) always merge. Returns groups (index lists) in first-seen order."""
    n = len(emb)
    uf = UnionFind(n)
    if keys:
        first: dict[str, int] = {}
        for i, k in enumerate(keys):
            uf.union(first.setdefault(k, i), i)
    if n:
        sim = emb @ emb.T
        members = {i: [i] for i in range(n)}
        for i in range(n):
            r = uf.find(i)
            if r != i:
                members[r] += members.pop(i)
        ii, jj = np.where(np.triu(sim, k=1) >= same)
        # Strongest pairs first; merge only if the two groups are similar on AVERAGE, so a single
        # borderline pair can't chain unrelated groups together.
        for k in np.argsort(-sim[ii, jj]):
            if sources and sources[ii[k]] == sources[jj[k]]:
                continue  # one source doesn't corroborate itself; same-URL merges above still apply
            ra, rb = uf.find(int(ii[k])), uf.find(int(jj[k]))
            if ra == rb or sim[np.ix_(members[ra], members[rb])].mean() < same:
                continue
            uf.union(ra, rb)
            keep, gone = (ra, rb) if uf.find(ra) == ra else (rb, ra)
            members[keep] += members.pop(gone)
    groups: dict[int, list[int]] = {}
    for i in range(n):
        groups.setdefault(uf.find(i), []).append(i)
    return list(groups.values())


def pick_primary(items: list[Item]) -> Item:
    return min(items, key=lambda i: (SOURCE_RANK.get(i.kind, 9), -i.signal_norm, i.published))


def make_cluster(cid: str, items: list[Item]) -> Cluster:
    return Cluster(
        id=cid,
        items=items,
        primary=pick_primary(items),
        corroboration=len({i.source for i in items}),
        all_ids=[i.id for i in items],
        was_held=any(i.extra.get("held") for i in items),
    )


def build_clusters(items: list[Item], emb: np.ndarray, same: float, borderline: float
                   ) -> tuple[list[Cluster], np.ndarray]:
    """Returns clusters and their unit-norm centroid embeddings (row-aligned)."""
    emb = unit_rows(emb)
    groups = group(emb, same, [i.id for i in items], [i.source for i in items])
    clusters = [make_cluster(f"c{k + 1}", [items[i] for i in g]) for k, g in enumerate(groups)]
    centroids = unit_rows(np.stack([emb[g].mean(axis=0) for g in groups])) if groups else np.zeros((0, emb.shape[1] if emb.ndim == 2 else 0))
    # Borderline: any member pair across two clusters in [borderline, same). Not merged; triage decides.
    if len(groups) > 1:
        owner = np.empty(len(items), dtype=int)
        for k, g in enumerate(groups):
            owner[g] = k
        sim = emb @ emb.T
        ii, jj = np.where(np.triu((sim >= borderline) & (sim < same), k=1))
        for i, j in zip(ii, jj):
            a, b = owner[i], owner[j]
            if a != b and items[i].source != items[j].source:
                if clusters[b].id not in clusters[a].borderline_with:
                    clusters[a].borderline_with.append(clusters[b].id)
                if clusters[a].id not in clusters[b].borderline_with:
                    clusters[b].borderline_with.append(clusters[a].id)
    return clusters, centroids


def tag_follow_ups(clusters: list[Cluster], centroids: np.ndarray, published: list[dict],
                   published_emb: np.ndarray, same: float) -> None:
    if not clusters or not published or published_emb.size == 0:
        return
    sim = unit_rows(centroids) @ unit_rows(published_emb).T
    best = sim.argmax(axis=1)
    for k, c in enumerate(clusters):
        j = int(best[k])
        if sim[k, j] >= same:
            p = published[j]
            c.follow_up_of = f"{p['headline']}, {p['date']}"


def merge(a: Cluster, b: Cluster) -> Cluster:
    """Merge b into a (confirmed same story after triage)."""
    merged = make_cluster(a.id, a.items + [i for i in b.items if i.id not in set(a.all_ids)])
    merged.follow_up_of = a.follow_up_of or b.follow_up_of
    merged.was_held = a.was_held or b.was_held
    return merged
