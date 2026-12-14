import numpy as np

from digest.cluster import build_clusters, group, merge, tag_follow_ups, unit_rows
from tests.conftest import item


def vec(*xs):
    v = np.zeros(8, dtype=np.float32)
    v[: len(xs)] = xs
    return v


def angle_pair(cos):
    """Two unit vectors with exactly the given cosine."""
    return vec(1, 0), vec(cos, np.sqrt(1 - cos**2))


def test_union_find_transitive_groups():
    a, b = angle_pair(0.95)
    c = vec(0, 0, 1)
    emb = unit_rows(np.stack([a, b, c, a]))
    assert sorted(map(sorted, group(emb, 0.86))) == [[0, 1, 3], [2]]


def test_threshold_edges():
    for cos, merged in [(0.87, True), (0.86, True), (0.859, False)]:
        a, b = angle_pair(cos)
        assert (len(group(unit_rows(np.stack([a, b])), 0.86)) == 1) is merged


def test_borderline_flagged_not_merged():
    a, b = angle_pair(0.82)
    items = [item("x", source="s1"), item("y", source="s2")]
    clusters, _ = build_clusters(items, np.stack([a, b]), 0.86, 0.80)
    assert len(clusters) == 2
    assert clusters[0].borderline_with == ["c2"] and clusters[1].borderline_with == ["c1"]
    a, b = angle_pair(0.79)
    clusters, _ = build_clusters(items, np.stack([a, b]), 0.86, 0.80)
    assert all(not c.borderline_with for c in clusters)


def test_cluster_fields_primary_and_corroboration():
    a, b = angle_pair(0.9)
    items = [item("hn", source="hacker_news", kind="community", signal=300, signal_norm=3),
             item("blog", source="openai", kind="lab_blog"),
             item("hn2", source="hacker_news", kind="community")]
    clusters, cents = build_clusters(items, np.stack([a, b, a]), 0.86, 0.80)
    (c,) = clusters
    assert c.primary.id == "blog"          # lab blog outranks community
    assert c.corroboration == 2            # distinct sources
    assert c.all_ids == ["hn", "blog", "hn2"]
    assert np.isclose(np.linalg.norm(cents[0]), 1.0)


def test_unnormalized_vectors_are_renormalized():
    a, b = angle_pair(0.9)
    clusters, _ = build_clusters([item("x"), item("y", source="s2")], np.stack([a * 7, b * 0.1]), 0.86, 0.8)
    assert len(clusters) == 1


def test_same_url_merges_regardless_of_embedding():
    items = [item("same", source="hacker_news", kind="community"), item("same", source="openai")]
    clusters, _ = build_clusters(items, np.stack([vec(1), vec(0, 1)]), 0.86, 0.8)
    assert len(clusters) == 1 and clusters[0].corroboration == 2


def test_cross_day_follow_up_tagging():
    a, b = angle_pair(0.9)
    _, far = angle_pair(0.5)
    clusters, cents = build_clusters([item("n1"), item("n2", source="s2")], np.stack([b, far]), 0.86, 0.99)
    published = [{"headline": "Old story", "date": "2026-11-02"}]
    tag_follow_ups(clusters, cents, published, np.stack([a]), 0.86)
    assert clusters[0].follow_up_of == "Old story, 2026-11-02"
    assert clusters[1].follow_up_of is None


def test_merge():
    from tests.conftest import cluster
    m = merge(cluster("c1", [item("a")]), cluster("c2", [item("b", source="hn", kind="community")]))
    assert m.id == "c1" and m.corroboration == 2 and m.primary.id == "a"


def test_average_linkage_blocks_chaining():
    # A~B and B~C are each above threshold (cos 25° = 0.906), but A~C is not (cos 50° = 0.643): no A-B-C chain.
    emb = np.stack([vec(np.cos(np.radians(a)), np.sin(np.radians(a))) for a in (0, 25, 50)])
    assert sorted(map(sorted, group(emb, 0.86))) in ([[0, 1], [2]], [[0], [1, 2]])


def test_same_source_never_merges_by_embedding():
    a, b = angle_pair(0.95)
    items = [item("x", source="hf_trending_models"), item("y", source="hf_trending_models")]
    clusters, _ = build_clusters(items, np.stack([a, b]), 0.86, 0.80)
    assert len(clusters) == 2 and all(not c.borderline_with for c in clusters)


def test_boilerplate_summary_not_embedded():
    from digest.cluster import embed_text
    it = item(title="Kimi K3.1 Pro weights are out", summary="Hacker News: 300 points, 10 comments.")
    it.extra["meta_summary"] = True
    assert embed_text(it).endswith("Kimi K3.1 Pro weights are out")
    assert "summary" in embed_text(item(summary="summary"))
