from digest.leaderboards import diff, event_items, norm_name
from digest.registry import apply_leaderboard
from tests.conftest import NOW


def snap(as_of, *models):
    return {"as_of": as_of, "entries": [{"model": m, "rank": r, "score": 1500 - r} for r, m in enumerate(models, 1)]}


BASE = [f"m{i}" for i in range(1, 21)]


def types(events):
    return [(e["type"], e["model"]) for e in events]


def test_first_snapshot_is_baseline():
    assert diff(None, snap("d1", *BASE)) == []


def test_unchanged_no_events():
    assert diff(snap("d1", *BASE), snap("d1", *BASE)) == []


def test_new_leader():
    cur = ["m2", "m1", *BASE[2:]]
    ev = types(diff(snap("d1", *BASE), snap("d2", *cur)))
    assert ("new_leader", "m2") in ev
    assert ("moved", "m1") in ev       # change within top 3
    assert ("moved", "m2") not in ev   # covered by new_leader


def test_new_entry_rank_limit():
    cur = BASE[:4] + ["fresh"] + BASE[4:]
    ev = types(diff(snap("d1", *BASE), snap("d2", *cur)))
    assert ("new_entry", "fresh") in ev
    late = BASE[:17] + ["late"] + BASE[17:]
    assert ("new_entry", "late") not in types(diff(snap("d1", *BASE), snap("d2", *late)))  # rank 18 > 15


def test_moves_threshold():
    cur = BASE[:5] + [BASE[9]] + BASE[5:9] + BASE[10:]   # m10: 10 -> 6 (Δ4); m6..m9 shift by 1
    ev = types(diff(snap("d1", *BASE), snap("d2", *cur)))
    assert ("moved", "m10") in ev
    assert not any(m in ("m6", "m7", "m8", "m9") for _, m in ev)


def test_event_items_are_independent_benchmark_items():
    (it,) = event_items("lmarena_text", [{"type": "new_leader", "model": "X", "rank": 1, "score": 1600,
                                          "previous": "Y"}], NOW)
    assert it.kind == "leaderboard" and "new #1" in it.title and "Y" in it.title


def test_confirmed_event_for_self_reported_model():
    models = {"Foo 2": {"aliases": ["foo-2"], "claims": [{"benchmark": "X", "score": "90%"}], "leaderboard": {}},
              "Bar": {"aliases": [], "claims": [], "leaderboard": {}}}
    s = snap("d2", "Foo 2 (High)", "Bar")
    ev = apply_leaderboard(models, "lmarena_text", s)
    assert types(ev) == [("confirmed", "Foo 2")]
    assert models["Foo 2"]["leaderboard"]["lmarena_text"]["rank"] == 1
    assert apply_leaderboard(models, "lmarena_text", s) == []  # only the first time


def test_norm_name():
    assert norm_name("Claude Opus 5.5 (High)") == "claudeopus55"


def test_fetch_aa_pages_and_lmarena_agent_score():
    import httpx
    from digest.leaderboards import fetch_aa, fetch_lmarena

    def model(name, score):
        return {"name": name, "model_creator": {"name": "Lab"},
                "evaluations": {"artificial_analysis_intelligence_index": score}}

    def handler(req):
        if "artificialanalysis" in str(req.url):
            page = int(req.url.params["page"])
            data = [model("A", 50.0), model("NoScore", None)] if page == 1 else [model("B", 60.0)]
            return httpx.Response(200, json={"data": data, "pagination": {"has_more": page == 1}})
        assert req.url.params["config"] == "agent"
        return httpx.Response(200, json={"rows": [{"row": {"model_name": "X", "rank": 1, "score": 0.2014,
                                                            "category": "overall",
                                                            "leaderboard_publish_date": "2026-11-04"}}]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    aa = fetch_aa(client, "k")
    assert [(e["rank"], e["model"], e["score"]) for e in aa["entries"]] == [(1, "B", 60.0), (2, "A", 50.0)]
    agent = fetch_lmarena(client, "agent", "overall")
    assert agent["as_of"] == "2026-11-04" and agent["entries"][0]["score"] == 0.201


def test_fetch_lmarena_pages_to_the_category():
    import httpx
    from digest.leaderboards import PAGE, TOP_N, fetch_lmarena

    # 150 overall rows, then 120 coding rows, then other categories: coding starts mid-page 2.
    table = ([("overall", r) for r in range(1, 151)] + [("coding", r) for r in range(1, 121)]
             + [("english", r) for r in range(1, 200)])
    calls = []

    def handler(req):
        off = int(req.url.params["offset"])
        calls.append(off)
        page = table[off: off + PAGE]
        return httpx.Response(200, json={"rows": [{"row": {"model_name": f"{c}{r}", "rank": r, "rating": 1500 - r,
                                                            "category": c}} for c, r in page]})

    snap = fetch_lmarena(httpx.Client(transport=httpx.MockTransport(handler)), "text", "coding")
    assert [e["model"] for e in snap["entries"][:2]] == ["coding1", "coding2"] and len(snap["entries"]) == TOP_N
    assert calls == [0, 100]   # stops once the top rows are collected
