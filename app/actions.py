"""Ping (Discord) and Search again (Sonarr/Radarr), plus their in-memory limits.

Limits reset when the process restarts. That's intended, there's no database.
"""

from __future__ import annotations

import time
from collections import deque
from datetime import datetime, timezone

import httpx

from . import config
from .clients import Radarr, ServiceError, Sonarr
from .ping_lines import bag

PING_COOLDOWN = 24 * 3600
SEARCH_TITLE_COOLDOWN = 24 * 3600   # per title, from the first press on requestboard
SEARCH_GLOBAL_LIMIT = 3             # across the whole board...
SEARCH_GLOBAL_WINDOW = 3600         # ...per rolling hour
EMBED_MAX_LINES = 12
ORANGE = 0xFE8019


def iso_ts(ts: float | None) -> str | None:
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ───────────────────────── limits ─────────────────────────

class Cooldown:
    """One action per key per `seconds`."""

    def __init__(self, seconds: int, clock=time.time):
        self.seconds = seconds
        self.clock = clock
        self._at: dict[str, float] = {}

    def until(self, key: str) -> float | None:
        ts = self._at.get(key)
        if ts is None or self.clock() - ts >= self.seconds:
            return None
        return ts + self.seconds

    def active(self, key: str) -> bool:
        return self.until(key) is not None

    def mark(self, key: str) -> None:
        self._at[key] = self.clock()


class Budget:
    """At most `limit` actions in any rolling `window` seconds."""

    def __init__(self, limit: int, window: int, clock=time.time):
        self.limit = limit
        self.window = window
        self.clock = clock
        self._used: deque[float] = deque()

    def _trim(self) -> None:
        now = self.clock()
        while self._used and now - self._used[0] >= self.window:
            self._used.popleft()

    def remaining(self) -> int:
        self._trim()
        return self.limit - len(self._used)

    def next_slot(self) -> float | None:
        """When the next action becomes possible, if the budget is used up."""
        self._trim()
        return self._used[0] + self.window if len(self._used) >= self.limit else None

    def use(self) -> None:
        self._used.append(self.clock())

    def view(self) -> dict:
        return {"limit": self.limit, "remaining": self.remaining(), "next_slot_at": iso_ts(self.next_slot())}


pings = Cooldown(PING_COOLDOWN)
searches = Cooldown(SEARCH_TITLE_COOLDOWN)
search_budget = Budget(SEARCH_GLOBAL_LIMIT, SEARCH_GLOBAL_WINDOW)


# ───────────────────────── describing what's stuck ─────────────────────────

def _pct(p) -> str:
    return f"{round((p or 0) * 100)}%"


def stuck_lines(item: dict) -> list[str]:
    """Human summary of the stuck episodes, compressing runs of can't-find."""
    eps = item["episodes"]
    if item["kind"] == "movie":
        e = eps[0]
        return [f"Stalled at {_pct(e['progress'])}" if e["state"] == "stalled" else "Can't find a download"]
    out: list[str] = []
    i = 0
    while i < len(eps):
        e = eps[i]
        if e["state"] == "stalled":
            out.append(f"`S{e['season']:02d}E{e['episode']:02d}` {e['title']}: stalled at {_pct(e['progress'])}")
            i += 1
        elif e["state"] == "missing":
            j = i
            while j + 1 < len(eps) and eps[j + 1]["state"] == "missing" and eps[j + 1]["season"] == e["season"]:
                j += 1
            if j == i:
                out.append(f"`S{e['season']:02d}E{e['episode']:02d}` {e['title']}: can't find")
            else:
                out.append(f"`S{e['season']:02d}E{e['episode']:02d}–E{eps[j]['episode']:02d}`: can't find ({j - i + 1} episodes)")
            i = j + 1
        else:
            i += 1
    return out


# ───────────────────────── ping ─────────────────────────

def discord_payload(item: dict, line: str, user_id: str = "", public_url: str = "") -> dict:
    lines = stuck_lines(item)
    if len(lines) > EMBED_MAX_LINES:
        lines = lines[:EMBED_MAX_LINES - 1] + [f"…and {len(lines) - EMBED_MAX_LINES + 1} more"]
    text = line.format(title=item["title"])
    embed = {
        "title": item["title"] + (f" ({item['year']})" if item.get("year") else ""),
        "description": "\n".join(lines),
        "color": ORANGE,
        "footer": {"text": f"Requested by {item['requested_by']} · requestboard"},
    }
    if public_url:
        embed["url"] = public_url
    if item.get("poster"):
        embed["thumbnail"] = {"url": item["poster"]}
    return {
        "username": "requestboard",
        "content": f"<@{user_id}> {text}" if user_id else text,
        # Only ever mention the admin: no @everyone/@here/roles, whatever a title contains.
        "allowed_mentions": {"parse": [], "users": [user_id] if user_id else []},
        "embeds": [embed],
    }


async def send_ping(item: dict, http: httpx.AsyncClient) -> None:
    payload = discord_payload(item, bag.next(), config.DISCORD_USER_ID, config.PUBLIC_URL)
    try:
        r = await http.post(config.DISCORD_WEBHOOK, json=payload, timeout=15)
        r.raise_for_status()
    except httpx.HTTPStatusError as e:
        raise ServiceError("discord", f"HTTP {e.response.status_code}") from e
    except httpx.HTTPError as e:
        raise ServiceError("discord", type(e).__name__) from e


# ───────────────────────── search again ─────────────────────────

async def run_search(plan: dict, http: httpx.AsyncClient) -> list[str]:
    """Carry out an item's `_actions` plan. Returns what was done, for the UI."""
    done: list[str] = []
    if plan["service"] == "sonarr":
        arr = Sonarr(config.SONARR, http)
    else:
        arr = Radarr(config.RADARR, http)

    replaced = 0
    for qid in plan.get("replace_queue_ids", []):
        await arr.replace_download(qid)
        replaced += 1
    if replaced:
        done.append(f"Replaced {replaced} stalled download{'s' if replaced > 1 else ''}")

    if plan["service"] == "sonarr":
        for season in plan.get("season_searches", []):
            await arr.command("SeasonSearch", seriesId=plan["series_id"], seasonNumber=season)
            done.append(f"Searched season {season}")
        if plan.get("episode_ids"):
            await arr.command("EpisodeSearch", episodeIds=plan["episode_ids"])
            n = len(plan["episode_ids"])
            done.append(f"Searched {n} episode{'s' if n > 1 else ''}")
    elif plan.get("movie_search"):
        await arr.command("MoviesSearch", movieIds=[plan["movie_id"]])
        done.append("Searched for the movie")
    return done
