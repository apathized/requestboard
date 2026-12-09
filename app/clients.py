"""Thin async clients for Seerr, Sonarr and Radarr.

Written against real responses saved in samples/ (see scripts/dump_samples.py).
Only the endpoints the board needs. Keys go in the X-Api-Key header and never
leave the backend.
"""

from __future__ import annotations

import asyncio
from datetime import datetime

import httpx

from .config import Service


class ServiceError(Exception):
    def __init__(self, service: str, detail: str):
        super().__init__(f"{service}: {detail}")
        self.service = service
        self.detail = detail


class _Client:
    def __init__(self, svc: Service, http: httpx.AsyncClient, timeout: float = 20):
        self.svc = svc
        self.http = http
        self.timeout = timeout

    async def get(self, path: str, **params):
        return await self.request("GET", path, params=params)

    async def request(self, method: str, path: str, *, params: dict | None = None, json=None):
        try:
            r = await self.http.request(
                method,
                f"{self.svc.url}{path}",
                params=params,
                json=json,
                headers={"X-Api-Key": self.svc.key},
                timeout=self.timeout,
            )
            r.raise_for_status()
            return r.json() if r.content else None
        except httpx.HTTPStatusError as e:
            raise ServiceError(self.svc.name, f"HTTP {e.response.status_code} on {path}") from e
        except httpx.HTTPError as e:
            raise ServiceError(self.svc.name, f"{type(e).__name__} on {path}") from e


class Seerr(_Client):
    async def requests(self, page_size: int = 100) -> list[dict]:
        """Every request, all pages. Seerr's request objects carry the media ids
        (tmdbId/tvdbId, externalServiceId = Sonarr/Radarr id) and requested seasons."""
        out: list[dict] = []
        skip = 0
        while True:
            data = await self.get("/api/v1/request", take=page_size, skip=skip, sort="added", filter="all")
            out += data.get("results", [])
            info = data.get("pageInfo", {})
            skip += page_size
            if skip >= info.get("results", 0) or not data.get("results"):
                return out


class _Arr(_Client):
    async def history_since(self, since: datetime) -> list[dict]:
        """All history events since `since` (grabs, imports, upgrade deletions, ...)."""
        return await self.get("/api/v3/history/since", date=since.strftime("%Y-%m-%dT%H:%M:%SZ"))

    async def command(self, name: str, **body) -> dict:
        """POST /api/v3/command, e.g. EpisodeSearch / SeasonSearch / MoviesSearch."""
        return await self.request("POST", "/api/v3/command", json={"name": name, **body})

    async def replace_download(self, queue_id: int) -> None:
        """Remove a queue item from the download client, blocklist the release and let
        the *arr search for a different one (what Decluttarr does for stalled items)."""
        await self.request("DELETE", f"/api/v3/queue/{queue_id}", params={
            "removeFromClient": "true", "blocklist": "true", "skipRedownload": "false",
        })

    async def queue(self, **extra) -> list[dict]:
        out: list[dict] = []
        page = 1
        while True:
            data = await self.get("/api/v3/queue", page=page, pageSize=500, **extra)
            out += data.get("records", [])
            if len(out) >= data.get("totalRecords", 0) or not data.get("records"):
                return out
            page += 1


class Sonarr(_Arr):
    async def series(self) -> list[dict]:
        return await self.get("/api/v3/series")

    async def sonarr_queue(self) -> list[dict]:
        return await self.queue(includeEpisode="false", includeSeries="false")

    async def episodes(self, series_id: int) -> list[dict]:
        return await self.get("/api/v3/episode", seriesId=series_id)

    async def episodes_for(self, series_ids: list[int], concurrency: int = 8) -> dict[int, list[dict]]:
        sem = asyncio.Semaphore(concurrency)

        async def one(sid: int):
            async with sem:
                return sid, await self.episodes(sid)

        return dict(await asyncio.gather(*(one(s) for s in series_ids)))


class Radarr(_Arr):
    async def movies(self) -> list[dict]:
        return await self.get("/api/v3/movie")

    async def radarr_queue(self) -> list[dict]:
        return await self.queue(includeMovie="false")
