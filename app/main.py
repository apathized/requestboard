from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import config, mock
from .board import Board
from .clients import ServiceError

STATIC = Path(__file__).resolve().parent.parent / "static"
PING_COOLDOWN = 24 * 60 * 60
log = logging.getLogger("requestboard")

_live = Board()
# title id -> unix time of last ping. In memory on purpose (resets on restart).
_pings: dict[str, float] = {}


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


def _is_pinged(item_id: str) -> bool:
    ts = _pings.get(item_id)
    return ts is not None and time.time() - ts < PING_COOLDOWN


def _with_pings(data: dict) -> dict:
    return {
        **data,
        "in_progress": [{**i, "pinged": _is_pinged(i["id"])} for i in data["in_progress"]],
        "completed": [{**i, "pinged": _is_pinged(i["id"])} for i in data["completed"]],
    }


async def current_board() -> dict:
    if not use_live():
        return {**mock.board(), "stale": False, "errors": [], "source": "mock"}
    missing = Board.missing_config()
    if missing:
        raise HTTPException(503, f"Not configured: {', '.join(missing)} (set *_URL and *_API_KEY)")
    try:
        data = await _live.get()
    except ServiceError as e:
        raise HTTPException(502, f"Couldn't reach {e.service.capitalize()}") from e
    return {**data, "source": "live"}


@app.get("/api/board")
async def get_board():
    return JSONResponse(_with_pings(await current_board()), headers={"Cache-Control": "no-store"})


@app.get("/api/board/mock")
def get_mock_board():
    """Fake data for working on the look without touching the real services."""
    data = {**mock.board(), "stale": False, "errors": [], "source": "mock"}
    return JSONResponse(_with_pings(data), headers={"Cache-Control": "no-store"})


@app.post("/api/ping/{item_id}")
async def ping(item_id: str):
    data = await current_board()
    item = next((i for i in data["in_progress"] if i["id"] == item_id), None)
    if item is None or not item["stuck"]:
        raise HTTPException(404, "Nothing stuck to ping about")
    if not _is_pinged(item_id):
        _pings[item_id] = time.time()
        # Chunk 4: POST to REQUESTBOARD_DISCORD_WEBHOOK here (+ optional re-search).
    return {"id": item_id, "pinged": True}


app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
