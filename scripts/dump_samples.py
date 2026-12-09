"""Dump real Seerr/Sonarr/Radarr API responses to samples/ (gitignored).

Chunk 2 code is written against these files rather than the API docs.
Usage: .venv/bin/python -m scripts.dump_samples
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

from app.config import RADARR, ROOT, SEERR, SONARR, Service

OUT = ROOT / "samples"


def get(svc: Service, path: str, timeout: float = 60, **params):
    r = httpx.get(f"{svc.url}{path}", params=params, headers={"X-Api-Key": svc.key}, timeout=timeout)
    r.raise_for_status()
    return r.json()


def save(name: str, data) -> None:
    p = OUT / f"{name}.json"
    p.write_text(json.dumps(data, indent=2, ensure_ascii=False))
    size = len(data) if isinstance(data, list) else len(data.get("results", data.get("records", data)))
    print(f"  {p.relative_to(ROOT)}  ({size} items)")


def main() -> int:
    missing = [s.name for s in (SEERR, SONARR, RADARR) if not s.configured]
    if missing:
        print(f"Missing URL or API key for: {', '.join(missing)} (check .env.dev)")
        return 1
    OUT.mkdir(exist_ok=True)

    print("Seerr")
    reqs = get(SEERR, "/api/v1/request", take=100, skip=0, sort="added", filter="all")
    save("seerr_requests", reqs)
    results = reqs.get("results", [])
    tv = next((r for r in results if r.get("type") == "tv"), None)
    mv = next((r for r in results if r.get("type") == "movie"), None)
    for name, req, kind in (("seerr_tv_detail", tv, "tv"), ("seerr_movie_detail", mv, "movie")):
        if not req:
            continue
        try:  # Seerr hits TMDB for these; can be slow. Nice to have, not required.
            save(name, get(SEERR, f"/api/v1/{kind}/{req['media']['tmdbId']}", timeout=90))
        except httpx.HTTPError as e:
            print(f"  {name}: skipped ({type(e).__name__})")

    print("Sonarr")
    series = get(SONARR, "/api/v3/series")
    save("sonarr_series", series)
    save("sonarr_queue", get(SONARR, "/api/v3/queue", pageSize=500, includeEpisode="true", includeSeries="false"))
    # Episodes for every series Seerr has a request for (Sonarr id = media.externalServiceId)
    ids = {r["media"].get("externalServiceId") for r in results if r.get("type") == "tv"}
    ids = {i for i in ids if i} or {s["id"] for s in series[:3]}
    eps = {str(i): get(SONARR, "/api/v3/episode", seriesId=i) for i in sorted(ids)}
    save("sonarr_episodes_by_series", eps)

    print("Radarr")
    save("radarr_movies", get(RADARR, "/api/v3/movie"))
    save("radarr_queue", get(RADARR, "/api/v3/queue", pageSize=500, includeMovie="false"))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except httpx.HTTPStatusError as e:
        print(f"HTTP {e.response.status_code} from {e.request.url.copy_with(query=None)}")
        sys.exit(1)
