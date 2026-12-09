from __future__ import annotations

import time
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import mock
from .board import Board
from .clients import ServiceError

STATIC = Path(__file__).resolve().parent.parent / "static"
PING_COOLDOWN = 24 * 60 * 60

app = FastAPI(title="requestboard", docs_url=None, redoc_url=None)

# title id -> unix time of last ping. In memory on purpose (resets on restart).
_pings: dict[str, float] = {}


def _is_pinged(item_id: str) -> bool:
    ts = _pings.get(item_id)
    return ts is not None and time.time() - ts < PING_COOLDOWN


def _board() -> dict:
    data = mock.board()
    for item in data["in_progress"] + data["completed"]:
        item["pinged"] = _is_pinged(item["id"])
    return data


@app.get("/api/board")
def get_board():
    return JSONResponse(_board(), headers={"Cache-Control": "no-store"})


_live = Board()


@app.get("/api/board/live")
async def get_live_board():
    """Real data from Seerr/Sonarr/Radarr. Chunk 3 makes this the page's source."""
    missing = Board.configured()
    if missing:
        raise HTTPException(503, f"Not configured: {', '.join(missing)} (set *_URL and *_API_KEY)")
    try:
        data = await _live.get()
    except ServiceError as e:
        raise HTTPException(502, str(e)) from e
    for item in data["in_progress"] + data["completed"]:
        item["pinged"] = _is_pinged(item["id"])
    return JSONResponse(data, headers={"Cache-Control": "no-store"})


@app.post("/api/ping/{item_id}")
def ping(item_id: str):
    data = _board()
    item = next((i for i in data["in_progress"] if i["id"] == item_id), None)
    if item is None or not item["stuck"]:
        raise HTTPException(404, "Nothing stuck to ping about")
    if not _is_pinged(item_id):
        _pings[item_id] = time.time()
        # Chunk 4: POST to REQUESTBOARD_DISCORD_WEBHOOK here (+ optional re-search).
    return {"id": item_id, "pinged": True}


app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
