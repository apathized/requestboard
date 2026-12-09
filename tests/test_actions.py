"""Ping + Search again: limits, Discord payload, search plans and the exact *arr calls."""

import asyncio
import json
import random

import httpx

from app import actions, config
from app.actions import Budget, Cooldown, discord_payload, run_search, stuck_lines
from app.board import public_item, tv_search_plan
from app.ping_lines import LINES, ShuffleBag


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


# ── limits ──

def test_title_cooldown_lasts_24h():
    clock = Clock()
    cd = Cooldown(24 * 3600, clock)
    assert not cd.active("tv:1")
    cd.mark("tv:1")
    clock.t += 23.9 * 3600
    assert cd.active("tv:1") and not cd.active("tv:2")
    clock.t += 0.2 * 3600
    assert not cd.active("tv:1")


def test_board_budget_is_3_per_rolling_hour():
    clock = Clock()
    b = Budget(3, 3600, clock)
    for minute in (0, 10, 20):
        clock.t = 1_000_000 + minute * 60
        assert b.remaining() > 0
        b.use()
    assert b.remaining() == 0
    assert b.next_slot() == 1_000_000 + 3600          # first use + 1h
    clock.t = 1_000_000 + 3600
    assert b.remaining() == 1 and b.next_slot() is None


# ── ping ──

def item(**kw):
    base = {"id": "tv:1", "kind": "tv", "title": "Show", "year": 2024, "poster": "https://img/p.jpg",
            "requested_by": "Alex", "episodes": [
                {"season": 1, "episode": 1, "title": "Pilot", "state": "downloaded", "progress": None},
                {"season": 1, "episode": 2, "title": "Two", "state": "stalled", "progress": 0.15},
                {"season": 1, "episode": 3, "title": "Three", "state": "missing", "progress": None},
                {"season": 1, "episode": 4, "title": "Four", "state": "missing", "progress": None},
                {"season": 1, "episode": 5, "title": "Five", "state": "missing", "progress": None},
                {"season": 2, "episode": 1, "title": "S2", "state": "missing", "progress": None},
            ]}
    return {**base, **kw}


def test_stuck_lines_compress_runs():
    assert stuck_lines(item()) == [
        "`S01E02` Two: stalled at 15%",
        "`S01E03–E05`: can't find (3 episodes)",
        "`S02E01` S2: can't find",
    ]


def test_payload_mentions_only_the_admin():
    p = discord_payload(item(title="@everyone lol"), "**{title}** is stuck", user_id="123", public_url="https://x")
    assert p["content"].startswith("<@123> ")
    assert p["allowed_mentions"] == {"parse": [], "users": ["123"]}
    assert p["embeds"][0]["thumbnail"]["url"] == "https://img/p.jpg"
    assert p["embeds"][0]["url"] == "https://x"


def test_payload_without_user_id_mentions_nobody():
    p = discord_payload(item(), "{title}")
    assert "<@" not in p["content"] and p["allowed_mentions"] == {"parse": [], "users": []}


def test_every_line_has_a_title_slot_and_formats():
    for line in LINES:
        assert "{title}" in line
        line.format(title="X")


def test_shuffle_bag_never_repeats_back_to_back():
    bag = ShuffleBag(LINES, random.Random(1))
    seen = [bag.next() for _ in range(len(LINES) * 3)]
    assert len(set(seen[:len(LINES)])) == len(LINES)
    assert all(a != b for a, b in zip(seen, seen[1:]))


# ── search plans ──

def row(season, state):
    return {"season": season, "state": state}


def test_whole_missing_season_is_one_season_search():
    rows = [(row(1, "downloaded"), 1), (row(1, "missing"), 2), (row(1, "missing"), 3),
            (row(2, "missing"), 10), (row(2, "missing"), 11), (row(2, "unaired"), 12)]
    plan = tv_search_plan(7, rows, {})
    assert plan["season_searches"] == [2] and plan["episode_ids"] == [2, 3]


def test_stalled_season_pack_is_replaced_once():
    rows = [(row(1, "stalled"), 1), (row(1, "stalled"), 2), (row(1, "stalled"), 3)]
    recs = {1: [(101, "PACK")], 2: [(102, "PACK")], 3: [(103, "PACK")]}
    plan = tv_search_plan(7, rows, recs)
    assert plan["replace_queue_ids"] == [101] and plan["episode_ids"] == [] and plan["season_searches"] == []


def test_private_plan_never_reaches_the_browser():
    assert "_actions" not in public_item({"id": "tv:1", "_actions": {"x": 1}})


# ── the actual HTTP calls ──

def run_with_fake_arr(plan):
    calls = []

    def handler(req: httpx.Request):
        calls.append((req.method, req.url.path, dict(req.url.params), json.loads(req.content or b"null")))
        return httpx.Response(201, json={"id": 1}) if req.method == "POST" else httpx.Response(200)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            return await run_search(plan, http)

    return asyncio.run(go()), calls


def test_sonarr_calls(monkeypatch):
    monkeypatch.setattr(config, "SONARR", config.Service("sonarr", "http://sonarr", "k"))
    done, calls = run_with_fake_arr({"service": "sonarr", "series_id": 7, "replace_queue_ids": [101],
                                     "season_searches": [2], "episode_ids": [2, 3]})
    assert calls == [
        ("DELETE", "/api/v3/queue/101", {"removeFromClient": "true", "blocklist": "true", "skipRedownload": "false"}, None),
        ("POST", "/api/v3/command", {}, {"name": "SeasonSearch", "seriesId": 7, "seasonNumber": 2}),
        ("POST", "/api/v3/command", {}, {"name": "EpisodeSearch", "episodeIds": [2, 3]}),
    ]
    assert done == ["Replaced 1 stalled download", "Searched season 2", "Searched 2 episodes"]


def test_radarr_calls(monkeypatch):
    monkeypatch.setattr(config, "RADARR", config.Service("radarr", "http://radarr", "k"))
    done, calls = run_with_fake_arr({"service": "radarr", "movie_id": 5, "replace_queue_ids": [],
                                     "movie_search": True})
    assert calls == [("POST", "/api/v3/command", {}, {"name": "MoviesSearch", "movieIds": [5]})]
    assert done == ["Searched for the movie"]
