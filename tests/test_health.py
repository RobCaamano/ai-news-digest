from digest.health import silent_sources, update_health


def test_streaks():
    h = {}
    for day in range(3):
        update_health(h, {"dead": (0, None), "err": (5, "boom"), "ok": (4, None)}, f"d{day}")
    assert h["dead"]["streak"] == 3 and h["err"]["streak"] == 3 and h["ok"]["streak"] == 0
    assert silent_sources(h, ["dead", "err", "ok"], 3) == ["dead", "err"]
    assert silent_sources(h, ["dead", "ok"], 4) == []
    update_health(h, {"dead": (2, None)}, "d3")
    assert h["dead"]["streak"] == 0
    assert silent_sources(h, ["dead", "err"], 3) == ["err"]
    assert silent_sources(h, ["ok"], 3) == []  # disabled sources aren't reported: only names passed in count
