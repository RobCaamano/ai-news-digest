"""Per-source health: consecutive runs with 0 items or an error."""
from __future__ import annotations


def update_health(health: dict[str, dict], results: dict[str, tuple[int, str | None]], run_date: str) -> None:
    """results: source name -> (item_count, error message or None)."""
    for name, (count, error) in results.items():
        h = health.setdefault(name, {"streak": 0})
        bad = count == 0 or error is not None
        h["streak"] = h.get("streak", 0) + 1 if bad else 0
        h["last_count"] = count
        h["last_error"] = error
        h["last_run"] = run_date


def silent_sources(health: dict[str, dict], enabled: list[str], days: int) -> list[str]:
    return sorted(n for n in enabled if health.get(n, {}).get("streak", 0) >= days)
