"""Fake board data for the chunk-1 mockup.

Chunk 2 replaces this with real Seerr/Sonarr/Radarr data. Keep the JSON shape
identical so the frontend doesn't need to change.

Board:
    {
      "generated_at": ISO-8601 UTC,
      "refresh_seconds": 60,
      "in_progress": [Item, ...],   # anything with aired-but-not-downloaded episodes
      "completed":   [Item, ...],   # every aired episode downloaded, finished in the last 14 days
      "stale": bool, "errors": [str] # live only: true + error text when serving the last good board
    }

Item:
    {
      "id": "tv:123" | "movie:456",      # stable; used for ping cooldown + UI state
      "kind": "tv" | "movie",
      "title": str, "year": int | None,
      "poster": URL | None,              # TMDB later; None = frontend draws a placeholder
      "requested_by": str,
      "requested_at": ISO,
      "seasons": [int, ...],             # requested seasons only ([] for movies)
      "counts": {"downloaded", "downloading", "stalled", "missing", "unaired", "total"},
      "next_air": ISO | None,            # next unaired episode (tv) / release date (movie)
      "completed_at": ISO | None,        # when the last aired episode landed
      "stuck": bool,                     # any stalled or missing -> ping button shows
      "pinged": bool,                    # filled in by main.py from the in-memory cooldown
      "episodes": [Episode, ...]         # movies have exactly one row
    }

Episode:
    {
      "season": int | None, "episode": int | None, "title": str,
      "state": "downloaded" | "downloading" | "stalled" | "missing" | "unaired",
      "air_date": ISO | None,
      "progress": 0..1 | None,           # downloading/stalled only
      "eta_seconds": int | None,         # downloading only
      "queued": bool,                    # live only: waiting in the client/delay profile, not moving yet
      "note": str | None                 # live only: why it's stalled (download client message)
    }
"""

from __future__ import annotations

import time
import zlib
from datetime import datetime, timedelta, timezone

_START = time.time()

STATE_CODES = {
    "D": "downloaded",
    "G": "downloading",
    "S": "stalled",
    "M": "missing",
    "U": "unaired",
}


def _iso(dt: datetime | None) -> str | None:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z") if dt else None


def _seed(*parts) -> int:
    return zlib.crc32("|".join(map(str, parts)).encode())


def _download(key: str) -> tuple[float, int]:
    """Progress that creeps forward in real time, so refreshes visibly change."""
    s = _seed(key)
    base = 0.05 + (s % 60) / 100            # 5%..64%
    rate = 1 / (900 + (s % 2700))           # full download takes 15-60 min
    span = 0.995 - base
    progress = base + ((time.time() - _START) * rate) % span
    eta = int((1 - progress) / rate)
    return round(progress, 3), eta


def _episodes(key: str, season: int, codes: str, now: datetime,
              last_aired_days_ago: float, titles: dict[int, str] | None = None) -> list[dict]:
    """codes: one letter per episode (D/G/S/M/U). Aired eps are weekly up to
    `last_aired_days_ago`, unaired ones continue weekly after that."""
    n_aired = sum(1 for c in codes if c != "U")
    out = []
    for i, c in enumerate(codes, start=1):
        weeks_from_last = i - n_aired
        air = now - timedelta(days=last_aired_days_ago) + timedelta(weeks=weeks_from_last)
        state = STATE_CODES[c]
        ep = {
            "season": season,
            "episode": i,
            "title": (titles or {}).get(i, f"Episode {i}"),
            "state": state,
            "air_date": _iso(air),
            "progress": None,
            "eta_seconds": None,
        }
        if state == "downloading":
            ep["progress"], ep["eta_seconds"] = _download(f"{key}:{season}:{i}")
        elif state == "stalled":
            ep["progress"] = round(0.02 + (_seed(key, season, i) % 40) / 100, 2)
        out.append(ep)
    return out


def _finish(item: dict, now: datetime) -> dict:
    eps = item["episodes"]
    counts = {k: 0 for k in ("downloaded", "downloading", "stalled", "missing", "unaired")}
    for e in eps:
        counts[e["state"]] += 1
    counts["total"] = len(eps)
    item["counts"] = counts
    item["stuck"] = counts["stalled"] + counts["missing"] > 0
    item["pinged"] = False
    unaired = [e["air_date"] for e in eps if e["state"] == "unaired" and e["air_date"]]
    item.setdefault("next_air", min(unaired) if unaired else None)
    return item


def _show(id_, title, year, who, req_days, seasons: dict[int, str], now,
          last_aired_days_ago=10.0, completed_days_ago=None, titles=None):
    eps = []
    for s, codes in seasons.items():
        # Earlier seasons in a multi-season request aired long ago.
        offset = last_aired_days_ago if s == max(seasons) else 400 + (max(seasons) - s) * 365
        eps += _episodes(id_, s, codes, now, offset, (titles or {}).get(s))
    return _finish({
        "id": id_, "kind": "tv", "title": title, "year": year, "poster": None,
        "requested_by": who, "requested_at": _iso(now - timedelta(days=req_days)),
        "seasons": sorted(seasons),
        "completed_at": _iso(now - timedelta(days=completed_days_ago)) if completed_days_ago is not None else None,
        "episodes": eps,
    }, now)


def _movie(id_, title, year, who, req_days, code, now, completed_days_ago=None, release_in_days=None):
    state = STATE_CODES[code]
    ep = {"season": None, "episode": None, "title": title, "state": state,
          "air_date": None, "progress": None, "eta_seconds": None}
    if state == "downloading":
        ep["progress"], ep["eta_seconds"] = _download(id_)
    elif state == "stalled":
        ep["progress"] = round(0.02 + (_seed(id_) % 40) / 100, 2)
    item = {
        "id": id_, "kind": "movie", "title": title, "year": year, "poster": None,
        "requested_by": who, "requested_at": _iso(now - timedelta(days=req_days)),
        "seasons": [],
        "completed_at": _iso(now - timedelta(days=completed_days_ago)) if completed_days_ago is not None else None,
        "episodes": [ep],
    }
    if release_in_days is not None:
        rel = now + timedelta(days=release_in_days)
        ep["air_date"] = _iso(rel)
        item["next_air"] = _iso(rel)
    return _finish(item, now)


def board() -> dict:
    now = datetime.now(timezone.utc)

    in_progress = [
        _show("tv:severance", "Severance", 2022, "Alex", 0.2,
              {2: "DDDDDDGSMM"}, now, last_aired_days_ago=4,
              titles={2: {1: "Hello, Ms. Cobel", 2: "Goodbye, Mrs. Selvig", 3: "Who Is Alive?",
                          4: "Woe's Hollow", 5: "Trojan's Horse", 6: "Attila", 7: "Chikhai Bardo",
                          8: "Sweet Vitriol", 9: "The After Hours", 10: "Cold Harbor"}}),
        _movie("movie:dune2", "Dune: Part Two", 2024, "Jordan", 0.05, "G", now),
        _show("tv:frieren", "Frieren: Beyond Journey's End", 2023, "Alex", 1.5,
              {1: "DDDDDDDDDDDDDDDDDDDDGGGGMMMM"}, now, last_aired_days_ago=200),
        _show("tv:abbott", "Abbott Elementary", 2021, "Sam", 3,
              {4: "DDDDDDDMUUUUUUUUUUUUUU"}, now, last_aired_days_ago=2),
        _movie("movie:pastlives", "Past Lives", 2023, "Alex", 2, "S", now),
        _show("tv:avatar", "Avatar: The Last Airbender", 2005, "Jordan", 0.6,
              {1: "DDDDDDDDDDDDDDDDDDDD", 2: "DDDDDDDDDDDDDDDDDDGG", 3: "GGGGGGGGGGGGGGGGGGGGG"},
              now, last_aired_days_ago=6000),
        _movie("movie:zone", "The Zone of Interest", 2023, "Sam", 5, "M", now),
        _show("tv:thebear", "The Bear", 2022, "Ryan", 0.1,
              {3: "DDDGGGGGGG"}, now, last_aired_days_ago=150),
    ]

    completed = [
        _show("tv:slowhorses", "Slow Horses", 2022, "Ryan", 30,
              {4: "DDDDUU"}, now, last_aired_days_ago=4, completed_days_ago=4),
        _movie("movie:insideout2", "Inside Out 2", 2024, "Alex", 2, "D", now, completed_days_ago=1),
        _show("tv:penguin", "The Penguin", 2024, "Jordan", 9,
              {1: "DDDDDDDD"}, now, last_aired_days_ago=40, completed_days_ago=2),
        _show("tv:omitb", "Only Murders in the Building", 2021, "Alex", 40,
              {4: "DDDDDDDDDU"}, now, last_aired_days_ago=6, completed_days_ago=6),
        _show("tv:arcane", "Arcane", 2021, "Sam", 12,
              {1: "DDDDDDDDD", 2: "DDDDDDDDD"}, now, last_aired_days_ago=380, completed_days_ago=8),
        _movie("movie:wicked", "Wicked", 2024, "Alex", 14, "D", now, completed_days_ago=11),
    ]

    in_progress.sort(key=lambda i: i["requested_at"], reverse=True)
    completed.sort(key=lambda i: i["completed_at"], reverse=True)

    return {
        "generated_at": _iso(now),
        "refresh_seconds": 60,
        "in_progress": in_progress,
        "completed": completed,
    }
