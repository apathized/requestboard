from __future__ import annotations

import asyncio
import contextlib
import logging
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import actions, config, mock
from .actions import iso_ts, pings, search_budget, searches
from .board import Board, public_item
from .clients import ServiceError

STATIC = Path(__file__).resolve().parent.parent / "static"
log = logging.getLogger("requestboard")
if not log.handlers:  # show ping/search activity in the server (and docker) logs
    _h = logging.StreamHandler()
    _h.setFormatter(logging.Formatter("%(levelname)s:     requestboard: %(message)s"))
    log.addHandler(_h)
    log.setLevel(logging.INFO)

_live = Board()
_ping_lock = asyncio.Lock()
_search_lock = asyncio.Lock()


def use_live() -> bool:
    return config.SOURCE != "mock"


@contextlib.asynccontextmanager
async def lifespan(_app: FastAPI):
    task = None
    if use_live() and not Board.missing_config():  # fully configured
        # Warm the cache so the first visitor doesn't wait on a cold fetch.
        task = asyncio.create_task(_live._quiet_refresh())
    elif use_live():
        log.warning("Live data not configured (%s); /api/board will return 503", ", ".join(Board.missing_config()))
    yield
    if task:
        task.cancel()


app = FastAPI(title="requestboard", docs_url=None, redoc_url=None, lifespan=lifespan)


# ───────────────────────── board ─────────────────────────

def search_state(item_id: str) -> dict:
    until = searches.until(item_id)
    return {"state": "cooldown" if until else "ready", "next_at": iso_ts(until)}


def _for_browser(data: dict) -> dict:
    def item(i: dict) -> dict:
        return {**public_item(i), "pinged": pings.active(i["id"]), "search": search_state(i["id"])}

    return {
        **data,
        "in_progress": [item(i) for i in data["in_progress"]],
        "completed": [item(i) for i in data["completed"]],
        "search_budget": search_budget.view(),
    }


async def current_board(fresh: bool = False) -> dict:
    if not use_live():
        return {**mock.board(), "stale": False, "errors": [], "source": "mock"}
    missing = Board.missing_config()
    if missing:
        raise HTTPException(503, f"Not configured: {', '.join(missing)} (set *_URL and *_API_KEY)")
    try:
        if fresh:
            await _live.refresh()
        data = await _live.get()
    except ServiceError as e:
        raise HTTPException(502, f"Couldn't reach {e.service.capitalize()}") from e
    if fresh and data.get("stale"):
        raise HTTPException(502, "Couldn't get fresh data: " + "; ".join(data["errors"]))
    return {**data, "source": "live"}


def _stuck_item(data: dict, item_id: str) -> dict:
    item = next((i for i in data["in_progress"] if i["id"] == item_id), None)
    if item is None or not item["stuck"]:
        raise HTTPException(404, "Nothing stuck to act on")
    return item


@app.get("/healthz")
def healthz():
    """Liveness for Docker/Uptime Kuma. Doesn't call Seerr/Sonarr/Radarr."""
    return {"ok": True}


@app.get("/api/board")
async def get_board():
    return JSONResponse(_for_browser(await current_board()), headers={"Cache-Control": "no-store"})


@app.get("/api/board/mock")
def get_mock_board():
    """Fake data for working on the look without touching the real services."""
    data = {**mock.board(), "stale": False, "errors": [], "source": "mock"}
    return JSONResponse(_for_browser(data), headers={"Cache-Control": "no-store"})


# ───────────────────────── ping ─────────────────────────

@app.post("/api/ping/{item_id}")
async def ping(item_id: str):
    async with _ping_lock:  # no double-sends when two phones tap at once
        if pings.active(item_id):
            return {"id": item_id, "pinged": True}
        data = await current_board()
        item = _stuck_item(data, item_id)
        if data["source"] == "live":
            if not config.DISCORD_WEBHOOK:
                raise HTTPException(503, "Ping isn't set up (no REQUESTBOARD_DISCORD_WEBHOOK)")
            async with httpx.AsyncClient() as http:
                try:
                    await actions.send_ping(item, http)
                except ServiceError as e:
                    log.warning("Ping failed for %s: %s", item_id, e)
                    raise HTTPException(502, "Couldn't reach Discord") from e
        else:
            log.info("Mock mode: would ping Discord about %s", item["title"])
        pings.mark(item_id)
        return {"id": item_id, "pinged": True}


# ───────────────────────── search again ─────────────────────────

def _search_blocked(item_id: str) -> HTTPException | None:
    if searches.active(item_id):
        return HTTPException(429, {"reason": "title", "message": "Already searched today",
                                   "search": search_state(item_id), "search_budget": search_budget.view()})
    if search_budget.remaining() <= 0:
        return HTTPException(429, {"reason": "budget", "message": "Search limit reached for this hour",
                                   "search": search_state(item_id), "search_budget": search_budget.view()})
    return None


@app.post("/api/search/{item_id}")
async def search_again(item_id: str):
    async with _search_lock:  # check, act and record as one step
        if (blocked := _search_blocked(item_id)):
            raise blocked
        if use_live():
            # Act on fresh data, never on a cached view that may be minutes old.
            data = await current_board(fresh=True)
            item = _stuck_item(data, item_id)
            plan = item.get("_actions")
            if not plan:
                raise HTTPException(409, "Nothing to search for")
            async with httpx.AsyncClient() as http:
                try:
                    done = await actions.run_search(plan, http)
                except ServiceError as e:
                    log.warning("Search failed for %s: %s", item_id, e)
                    raise HTTPException(502, f"Couldn't reach {e.service.capitalize()}") from e
            _live.invalidate()
        else:
            item = _stuck_item(await current_board(), item_id)
            done = ["Mock mode: nothing was searched"]
        searches.mark(item_id)
        search_budget.use()
        log.info("Search again for %s: %s", item["title"], "; ".join(done))
        return {"id": item_id, "done": done, "search": search_state(item_id),
                "search_budget": search_budget.view()}


app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
