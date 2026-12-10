"""Merged Search: the rows of several Indexers side by side, each badged with its Indexer.

The same release on two Indexers stays two rows. Sorting and filtering happen here, on the rows
every Indexer returned.
"""

from __future__ import annotations

from typing import Any


def sort_merged(rows: list[dict[str, Any]], by: str) -> list[dict[str, Any]]:
    """Both Trackers' rows in one order. `recent` and unknown sorts use the publication time.
    Every sort is stable, so a tie keeps c411 first (the default Tracker order)."""
    keys = {
        "seeders": lambda r: r.get("seeders") or 0,
        "size": lambda r: r.get("size") or 0,
        "leechers": lambda r: r.get("leechers") or 0,
        "completed": lambda r: r.get("completions") or 0,
        "title": lambda r: str(r.get("title") or "").casefold(),
    }
    key = keys.get(by, lambda r: r.get("published_at") or 0.0)
    return sorted(rows, key=key, reverse=by != "title")


def filter_tracker(rows: list[dict[str, Any]], trackers: list[str]) -> list[dict[str, Any]]:
    return [r for r in rows if r.get("tracker", "c411") in trackers]
