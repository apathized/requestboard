"""Turn Seerr + Sonarr + Radarr data into the board JSON (shape documented in mock.py).

`assemble()` is pure (no I/O) so the rules can be tested against fixtures.
`Board` does the fetching, with a short cache so many open phones don't
multiply API calls.

Rules, worked out from real responses:
- Seerr's requests decide which titles appear. Requests are merged per media item.
  Pending (1) and declined (3) requests are ignored. Anything that doesn't map to an
  existing Sonarr series / Radarr movie is skipped (deleted media, failed sends).
- Mapping: media.externalServiceId is the Sonarr/Radarr id; fall back to tvdbId/tmdbId.
- Only the requested seasons count. Unmonitored episodes without a file are left out
  (they'll never download, so they'd pin a card to "in progress" forever).
- Episode state: hasFile → downloaded; in queue → downloading / stalled;
  no air date or airs in the future → unaired; otherwise → missing ("can't find").
- Stalled: qBittorrent stalls arrive as queue status "warning" with errorMessage
  "The download is stalled with no connections". Other warnings/errors and
  blocked/failed imports are treated as stalled too (stuck, needs a human).
- Season packs show up as one queue record per episode, all sharing the pack's
  size/sizeleft, so per-episode progress is the pack's progress.
- Queue status "delay" (delay profile) / "queued" / "paused" → downloading with queued=True.
- In progress: any aired episode not downloaded, or nothing downloaded yet but
  episodes coming. Completed: every counted aired episode downloaded and the newest
  *genuine* import landed within RECENT_DAYS.
- Genuine import: a downloadFolderImported history event NOT immediately preceded by
  an "Upgrade" file deletion for the same episode/movie. Quality upgrades (e.g. after
  a Profilarr change) replace files and reset episodeFile.dateAdded, so file dates
  can't be used for "completed" — a mass upgrade would flood the completed list.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone

import httpx

from . import config
from .clients import Radarr, Seerr, ServiceError, Sonarr

RECENT_DAYS = 14
CACHE_SECONDS = 30
SERVE_STALE_SECONDS = 10 * 60
INCLUDED_REQUEST_STATUSES = {2, 4, 5}  # approved, failed, completed (1 pending, 3 declined)
QUEUED_STATUSES = {"delay", "queued", "paused"}
STUCK_TRACKED_STATES = {"importBlocked", "importFailed", "failedPending", "failed"}
UPGRADE_PAIR_WINDOW = timedelta(minutes=5)


# ───────────────────────── helpers ─────────────────────────

def parse_dt(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def iso(dt: datetime | None) -> str | None:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


def poster_url(images: list[dict]) -> str | None:
    img = next((i for i in images or [] if i.get("coverType") == "poster"), None)
    url = (img or {}).get("remoteUrl")
    if not url:
        return None
    # TMDB serves any size from the same path; originals are multi-MB.
    return url.replace("image.tmdb.org/t/p/original/", "image.tmdb.org/t/p/w342/")


def queue_state(rec: dict, now: datetime) -> dict:
    """Map one Sonarr/Radarr queue record to an episode state patch."""
    status = (rec.get("status") or "").lower()
    tracked_status = (rec.get("trackedDownloadStatus") or "").lower()
    tracked_state = rec.get("trackedDownloadState") or ""
    size = rec.get("size") or 0
    left = rec.get("sizeleft") or 0
    progress = round(max(0.0, min(1.0, 1 - left / size)), 3) if size else 0.0

    stuck = (
        status in {"warning", "failed"}
        or tracked_status in {"warning", "error"}
        or tracked_state in STUCK_TRACKED_STATES
    )
    if stuck:
        msgs = [m for sm in rec.get("statusMessages") or [] for m in sm.get("messages") or []]
        note = rec.get("errorMessage") or (msgs[0] if msgs else None)
        return {"state": "stalled", "progress": progress, "eta_seconds": None, "queued": False, "note": note}

    queued = status in QUEUED_STATUSES
    eta = None
    ect = parse_dt(rec.get("estimatedCompletionTime"))
    if ect and not queued:
        eta = max(0, int((ect - now).total_seconds()))
    return {"state": "downloading", "progress": progress, "eta_seconds": eta, "queued": queued, "note": None}


def genuine_imports(history: list[dict], id_key: str) -> dict[int, datetime]:
    """Latest non-upgrade import time per episodeId / movieId (see module docstring)."""
    upgrades: dict[int, list[datetime]] = {}
    for h in history:
        if h.get("eventType", "").endswith("FileDeleted") and (h.get("data") or {}).get("reason") == "Upgrade":
            dt = parse_dt(h.get("date"))
            if dt and h.get(id_key):
                upgrades.setdefault(h[id_key], []).append(dt)
    out: dict[int, datetime] = {}
    for h in history:
        if h.get("eventType") != "downloadFolderImported" or not h.get(id_key):
            continue
        dt = parse_dt(h.get("date"))
        if not dt:
            continue
        if any(timedelta(0) <= dt - d <= UPGRADE_PAIR_WINDOW for d in upgrades.get(h[id_key], [])):
            continue  # an upgrade replacing a file it already had
        if h[id_key] not in out or dt > out[h[id_key]]:
            out[h[id_key]] = dt
    return out


def _better(a: dict | None, b: dict) -> dict:
    """When several queue records point at one episode, prefer an active one."""
    if a is None:
        return b
    return a if a["state"] == "downloading" and b["state"] != "downloading" else b


def merge_requests(requests: list[dict], names: dict[str, str] | None = None) -> dict[tuple[str, int], dict]:
    """Group requests per media item: union of seasons, requesters, latest date.
    `names` maps casefolded Seerr display names to the names to show."""
    names = names or {}
    merged: dict[tuple[str, int], dict] = {}
    for r in requests:
        if r.get("status") not in INCLUDED_REQUEST_STATUSES or r.get("is4k"):
            continue
        media = r.get("media") or {}
        key = (r.get("type"), media.get("id"))
        m = merged.setdefault(key, {"type": r.get("type"), "media": media, "seasons": set(),
                                    "requesters": [], "requested_at": None})
        m["seasons"].update(s["seasonNumber"] for s in r.get("seasons") or [])
        who = ((r.get("requestedBy") or {}).get("displayName") or "Someone").strip()
        who = names.get(who.casefold(), who)
        if who not in m["requesters"]:
            m["requesters"].append(who)
        created = parse_dt(r.get("createdAt"))
        if created and (m["requested_at"] is None or created > m["requested_at"]):
            m["requested_at"] = created
    return merged


def _finish(item: dict) -> dict:
    counts = {k: 0 for k in ("downloaded", "downloading", "stalled", "missing", "unaired")}
    for e in item["episodes"]:
        counts[e["state"]] += 1
    counts["total"] = len(item["episodes"])
    item["counts"] = counts
    item["stuck"] = counts["stalled"] + counts["missing"] > 0
    item.setdefault("pinged", False)
    return item


def classify(item: dict, now: datetime) -> str | None:
    """'in_progress', 'completed' or None (don't show)."""
    c = item["counts"]
    if c["total"] == 0:
        return None
    if c["downloading"] + c["stalled"] + c["missing"] > 0:
        return "in_progress"
    if c["downloaded"] == 0:
        return "in_progress" if c["unaired"] else None
    done = parse_dt(item.get("completed_at"))
    if done and now - done <= timedelta(days=RECENT_DAYS):
        return "completed"
    return None


# ───────────────────────── TV ─────────────────────────

def series_needs_episodes(series: dict, seasons: set[int], hot: set[int]) -> bool:
    """Cheap pre-check from series statistics so we only fetch episode lists
    for shows that could end up on the board."""
    if series["id"] in hot:  # in the queue or imported recently
        return True
    for s in series.get("seasons") or []:
        if s.get("seasonNumber") not in seasons:
            continue
        st = s.get("statistics") or {}
        aired = st.get("episodeCount", 0)
        if aired == 0 or st.get("episodeFileCount", 0) < aired:
            return True
    return False


def _one_per_download(recs: list[tuple[int, str]]) -> list[int]:
    """Season packs are one queue record per episode; removing one removes the
    whole download, so keep a single queue id per downloadId."""
    seen, out = set(), []
    for qid, dl in recs:
        key = dl or qid
        if key not in seen:
            seen.add(key)
            out.append(qid)
    return out


def tv_search_plan(series_id: int, rows: list[tuple[dict, int]],
                   queue_recs: dict[int, list[tuple[int, str]]]) -> dict:
    """What "Search again" does for a show:
    - stalled episodes: replace their downloads (blocklist + search for another)
    - a season whose aired episodes are ALL missing (2+): one SeasonSearch
      (one query per indexer instead of one per episode)
    - other missing episodes: one EpisodeSearch for just those."""
    replace: list[tuple[int, str]] = []
    by_season: dict[int, list[int]] = {}
    aired: dict[int, int] = {}
    for row, eid in rows:
        if row["state"] != "unaired":
            aired[row["season"]] = aired.get(row["season"], 0) + 1
        if row["state"] == "stalled":
            replace += queue_recs.get(eid, [])
        elif row["state"] == "missing":
            by_season.setdefault(row["season"], []).append(eid)
    season_searches, episode_ids = [], []
    for season, eids in sorted(by_season.items()):
        if len(eids) >= 2 and len(eids) == aired.get(season):
            season_searches.append(season)
        else:
            episode_ids += eids
    return {"service": "sonarr", "series_id": series_id,
            "replace_queue_ids": _one_per_download(replace),
            "season_searches": season_searches, "episode_ids": episode_ids}


def build_tv_item(req: dict, series: dict, episodes: list[dict], queue_by_episode: dict[int, dict],
                  imports: dict[int, datetime], now: datetime,
                  queue_recs: dict[int, list[tuple[int, str]]] | None = None) -> dict:
    seasons = req["seasons"] or {
        s["seasonNumber"] for s in series.get("seasons") or [] if s.get("monitored") and s["seasonNumber"] > 0
    }
    eps_out = []
    row_ids: list[tuple[dict, int]] = []
    newest_file = None
    for ep in sorted(episodes, key=lambda e: (e["seasonNumber"], e["episodeNumber"])):
        if ep["seasonNumber"] not in seasons:
            continue
        if not ep.get("monitored") and not ep.get("hasFile"):
            continue
        air = parse_dt(ep.get("airDateUtc"))
        row = {"season": ep["seasonNumber"], "episode": ep["episodeNumber"],
               "title": ep.get("title") or f"Episode {ep['episodeNumber']}",
               "air_date": iso(air), "progress": None, "eta_seconds": None,
               "queued": False, "note": None}
        if ep.get("hasFile"):
            row["state"] = "downloaded"
            added = imports.get(ep["id"])
            if added and (newest_file is None or added > newest_file):
                newest_file = added
        elif ep["id"] in queue_by_episode:
            row.update(queue_by_episode[ep["id"]])
        elif air is None or air > now:
            row["state"] = "unaired"
        else:
            row["state"] = "missing"
        eps_out.append(row)
        row_ids.append((row, ep["id"]))

    upcoming = [e["air_date"] for e in eps_out if e["state"] == "unaired" and e["air_date"]]
    item = {
        "id": f"tv:{series['id']}",
        "kind": "tv",
        "title": series.get("title"),
        "year": series.get("year"),
        "poster": poster_url(series.get("images")),
        "requested_by": " & ".join(req["requesters"]),
        "requested_at": iso(req["requested_at"]),
        "seasons": sorted({e["season"] for e in eps_out} or seasons),
        "next_air": min(upcoming) if upcoming else None,
        "completed_at": None,
        "episodes": eps_out,
    }
    _finish(item)
    if item["stuck"]:
        item["_actions"] = tv_search_plan(series["id"], row_ids, queue_recs or {})
    if item["counts"]["downloaded"] and not (item["counts"]["downloading"] + item["counts"]["stalled"] + item["counts"]["missing"]):
        item["completed_at"] = iso(newest_file)
    return item


# ───────────────────────── Movies ─────────────────────────

def movie_release(movie: dict, now: datetime) -> datetime | None:
    """Best guess at when it becomes downloadable: earliest future home release."""
    dates = [parse_dt(movie.get(k)) for k in ("digitalRelease", "physicalRelease")]
    future = [d for d in dates if d and d > now]
    if future:
        return min(future)
    cinema = parse_dt(movie.get("inCinemas"))
    return cinema if cinema and cinema > now else None


def build_movie_item(req: dict, movie: dict, queue_rec: dict | None,
                     imports: dict[int, datetime], now: datetime,
                     queue_recs: list[tuple[int, str]] | None = None) -> dict | None:
    row = {"season": None, "episode": None, "title": movie.get("title"), "air_date": None,
           "progress": None, "eta_seconds": None, "queued": False, "note": None}
    item = {
        "id": f"movie:{movie['id']}",
        "kind": "movie",
        "title": movie.get("title"),
        "year": movie.get("year"),
        "poster": poster_url(movie.get("images")),
        "requested_by": " & ".join(req["requesters"]),
        "requested_at": iso(req["requested_at"]),
        "seasons": [],
        "next_air": None,
        "completed_at": None,
        "episodes": [row],
    }
    if movie.get("hasFile"):
        row["state"] = "downloaded"
        item["completed_at"] = iso(imports.get(movie["id"]))
    elif queue_rec is not None:
        row.update(queue_rec)
    elif not movie.get("monitored"):
        return None
    elif not movie.get("isAvailable"):
        row["state"] = "unaired"
        rel = movie_release(movie, now)
        row["air_date"] = item["next_air"] = iso(rel)
    else:
        row["state"] = "missing"
    _finish(item)
    if item["stuck"]:
        item["_actions"] = {"service": "radarr", "movie_id": movie["id"],
                            "replace_queue_ids": _one_per_download(queue_recs or []) if row["state"] == "stalled" else [],
                            "movie_search": row["state"] == "missing"}
    return item


# ───────────────────────── assemble ─────────────────────────

def plan_episode_fetch(requests: list[dict], series: list[dict], hot: set[int]) -> list[int]:
    """Which Sonarr series need an episode list fetched."""
    by_id = {s["id"]: s for s in series}
    by_tvdb = {s.get("tvdbId"): s for s in series if s.get("tvdbId")}
    out = set()
    for (kind, _), req in merge_requests(requests).items():
        if kind != "tv":
            continue
        s = _match(req["media"], by_id, by_tvdb, "tvdbId")
        if s and series_needs_episodes(s, req["seasons"], hot):
            out.add(s["id"])
    return sorted(out)


def _match(media: dict, by_id: dict, by_ext: dict, ext_key: str):
    return by_id.get(media.get("externalServiceId")) or by_ext.get(media.get(ext_key))


def assemble(*, now: datetime, requests: list[dict], series: list[dict], sonarr_queue: list[dict],
             episodes_by_series: dict[int, list[dict]], movies: list[dict], radarr_queue: list[dict],
             sonarr_history: list[dict], radarr_history: list[dict],
             names: dict[str, str] | None = None) -> dict:
    s_by_id = {s["id"]: s for s in series}
    s_by_tvdb = {s.get("tvdbId"): s for s in series if s.get("tvdbId")}
    m_by_id = {m["id"]: m for m in movies}
    m_by_tmdb = {m.get("tmdbId"): m for m in movies if m.get("tmdbId")}

    q_ep: dict[int, dict] = {}
    q_ep_recs: dict[int, list[tuple[int, str]]] = {}
    for rec in sonarr_queue:
        if rec.get("episodeId"):
            q_ep[rec["episodeId"]] = _better(q_ep.get(rec["episodeId"]), queue_state(rec, now))
            q_ep_recs.setdefault(rec["episodeId"], []).append((rec["id"], rec.get("downloadId") or ""))
    q_movie: dict[int, dict] = {}
    q_movie_recs: dict[int, list[tuple[int, str]]] = {}
    for rec in radarr_queue:
        if rec.get("movieId"):
            q_movie[rec["movieId"]] = _better(q_movie.get(rec["movieId"]), queue_state(rec, now))
            q_movie_recs.setdefault(rec["movieId"], []).append((rec["id"], rec.get("downloadId") or ""))

    ep_imports = genuine_imports(sonarr_history, "episodeId")
    movie_imports = genuine_imports(radarr_history, "movieId")

    in_progress, completed, seen = [], [], set()
    for (kind, _), req in merge_requests(requests, names).items():
        if kind == "tv":
            s = _match(req["media"], s_by_id, s_by_tvdb, "tvdbId")
            if not s or s["id"] not in episodes_by_series:
                continue
            item = build_tv_item(req, s, episodes_by_series[s["id"]], q_ep, ep_imports, now, q_ep_recs)
        elif kind == "movie":
            m = _match(req["media"], m_by_id, m_by_tmdb, "tmdbId")
            if not m:
                continue
            item = build_movie_item(req, m, q_movie.get(m["id"]), movie_imports, now,
                                    q_movie_recs.get(m["id"]))
        else:
            continue
        if not item or item["id"] in seen:
            continue
        seen.add(item["id"])
        bucket = classify(item, now)
        if bucket == "in_progress":
            in_progress.append(item)
        elif bucket == "completed":
            completed.append(item)

    in_progress.sort(key=lambda i: i["requested_at"] or "", reverse=True)
    completed.sort(key=lambda i: i["completed_at"] or "", reverse=True)
    return {"generated_at": iso(now), "refresh_seconds": 60,
            "in_progress": in_progress, "completed": completed}


def public_item(item: dict) -> dict:
    """Drop server-only keys (leading underscore) before sending to the browser."""
    return {k: v for k, v in item.items() if not k.startswith("_")}


# ───────────────────────── fetching ─────────────────────────

class Board:
    """Fetches everything, assembles and caches it.

    - Younger than CACHE_SECONDS: served as is.
    - Younger than SERVE_STALE_SECONDS: served immediately while a background
      refresh runs, so phones never wait on a ~4s fetch.
    - Older (or nothing cached): the request waits for a fresh fetch.
    If a refresh fails, the last good board is served with `stale: true` and the error.
    """

    def __init__(self):
        self._cache: dict | None = None
        self._at = 0.0
        self._error: str | None = None
        self._lock = asyncio.Lock()
        self._task: asyncio.Task | None = None

    @staticmethod
    def missing_config() -> list[str]:
        return [s.name for s in (config.SEERR, config.SONARR, config.RADARR) if not s.configured]

    async def fetch(self) -> dict:
        now = datetime.now(timezone.utc)
        async with httpx.AsyncClient() as http:
            seerr, sonarr, radarr = (Seerr(config.SEERR, http), Sonarr(config.SONARR, http),
                                     Radarr(config.RADARR, http))
            since = now - timedelta(days=RECENT_DAYS + 1)
            requests, series, s_queue, s_hist, movies, r_queue, r_hist = await asyncio.gather(
                seerr.requests(), sonarr.series(), sonarr.sonarr_queue(), sonarr.history_since(since),
                radarr.movies(), radarr.radarr_queue(), radarr.history_since(since),
            )
            imported = {h["seriesId"] for h in s_hist
                        if h.get("eventType") == "downloadFolderImported" and h.get("seriesId")}
            hot = imported | {r["seriesId"] for r in s_queue if r.get("seriesId")}
            wanted = plan_episode_fetch(requests, series, hot)
            episodes = await sonarr.episodes_for(wanted)
        return assemble(now=now, requests=requests, series=series, sonarr_queue=s_queue,
                        episodes_by_series=episodes, movies=movies, radarr_queue=r_queue,
                        sonarr_history=s_hist, radarr_history=r_hist, names=config.NAME_MAP)

    def invalidate(self) -> None:
        """Data changed under us (e.g. a download was replaced): refresh on next read."""
        self._at = 0.0

    async def refresh(self) -> None:
        async with self._lock:
            try:
                board = await self.fetch()
            except ServiceError as e:
                self._error = str(e)
                if not self._cache:
                    raise
                return
            self._cache, self._at, self._error = board, time.monotonic(), None

    def _refresh_in_background(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._quiet_refresh())

    async def _quiet_refresh(self) -> None:
        try:
            await self.refresh()
        except ServiceError:
            pass

    def _view(self) -> dict:
        assert self._cache is not None
        return {**self._cache, "stale": self._error is not None,
                "errors": [self._error] if self._error else []}

    async def get(self) -> dict:
        age = time.monotonic() - self._at
        if self._cache and age < CACHE_SECONDS and not self._error:
            return self._view()
        if self._cache and age < SERVE_STALE_SECONDS:
            self._refresh_in_background()
            return self._view()
        if self._lock.locked() and self._cache:
            return self._view()
        await self.refresh()
        return self._view()
