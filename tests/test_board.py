"""Rules tests on small synthetic fixtures shaped like real Seerr/Sonarr/Radarr responses."""

import itertools
from datetime import datetime, timedelta, timezone

from app.board import assemble, genuine_imports, plan_episode_fetch, queue_state

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)


def ts(days=0, minutes=0):
    return (NOW + timedelta(days=days, minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


def request(kind, media_id, ext_id, seasons=(), status=2, who="Alex", days=-1):
    return {"type": kind, "status": status, "is4k": False, "createdAt": ts(days),
            "requestedBy": {"displayName": who},
            "seasons": [{"seasonNumber": s} for s in seasons],
            "media": {"id": media_id, "externalServiceId": ext_id, "tvdbId": None, "tmdbId": None}}


def series(sid, seasons):
    return {"id": sid, "title": f"Show {sid}", "year": 2024, "tvdbId": 1000 + sid, "images": [],
            "seasons": [{"seasonNumber": n, "monitored": True,
                         "statistics": {"episodeCount": aired, "episodeFileCount": files}}
                        for n, aired, files in seasons]}


def ep(eid, sid, season, num, *, has_file=False, monitored=True, air_days=-30):
    return {"id": eid, "seriesId": sid, "seasonNumber": season, "episodeNumber": num,
            "title": f"Ep {num}", "hasFile": has_file, "monitored": monitored,
            "airDateUtc": ts(air_days) if air_days is not None else None}


_qid = itertools.count(1)


def qrec(**kw):
    base = {"id": next(_qid), "downloadId": f"dl{next(_qid)}", "status": "downloading", "trackedDownloadStatus": "ok", "trackedDownloadState": "downloading",
            "size": 1000, "sizeleft": 250, "estimatedCompletionTime": ts(minutes=10), "errorMessage": None}
    return {**base, **kw}


def run(**kw):
    args = dict(now=NOW, requests=[], series=[], sonarr_queue=[], episodes_by_series={},
                movies=[], radarr_queue=[], sonarr_history=[], radarr_history=[])
    args.update(kw)
    return assemble(**args)


# ── queue mapping ──

def test_qbittorrent_stall_is_stalled_with_note():
    st = queue_state(qrec(status="warning", errorMessage="The download is stalled with no connections",
                          sizeleft=1000), NOW)
    assert st["state"] == "stalled" and st["progress"] == 0 and "stalled" in st["note"]


def test_downloading_progress_and_eta():
    st = queue_state(qrec(), NOW)
    assert st == {"state": "downloading", "progress": 0.75, "eta_seconds": 600, "queued": False, "note": None}


def test_delay_profile_is_queued_without_eta():
    st = queue_state(qrec(status="delay", trackedDownloadStatus=None, trackedDownloadState=None), NOW)
    assert st["state"] == "downloading" and st["queued"] and st["eta_seconds"] is None


def test_blocked_import_counts_as_stuck():
    assert queue_state(qrec(trackedDownloadState="importBlocked", sizeleft=0), NOW)["state"] == "stalled"


# ── genuine imports ──

def test_upgrade_imports_are_ignored():
    hist = [
        {"eventType": "downloadFolderImported", "episodeId": 1, "date": ts(-3)},           # first download
        {"eventType": "episodeFileDeleted", "episodeId": 1, "date": ts(-1), "data": {"reason": "Upgrade"}},
        {"eventType": "downloadFolderImported", "episodeId": 1, "date": ts(-1, 1)},        # upgrade
        {"eventType": "episodeFileDeleted", "episodeId": 2, "date": ts(-1), "data": {"reason": "Upgrade"}},
        {"eventType": "downloadFolderImported", "episodeId": 2, "date": ts(-1, 1)},        # upgrade only
    ]
    got = genuine_imports(hist, "episodeId")
    assert got == {1: NOW - timedelta(days=3)}


# ── TV ──

def test_tv_states_and_requested_seasons_only():
    s = series(7, [(1, 5, 2), (2, 2, 0)])
    eps = [
        ep(1, 7, 1, 1, has_file=True), ep(2, 7, 1, 2, has_file=True),
        ep(3, 7, 1, 3), ep(4, 7, 1, 4), ep(5, 7, 1, 5),
        ep(6, 7, 1, 6, air_days=7), ep(7, 7, 1, 7, air_days=None),
        ep(8, 7, 1, 8, monitored=False),          # unmonitored, no file → left out
        ep(20, 7, 2, 1),                          # season 2 not requested → left out
    ]
    q = [qrec(episodeId=3), qrec(episodeId=4, status="warning", errorMessage="stalled")]
    b = run(requests=[request("tv", 1, 7, seasons=[1])], series=[s], sonarr_queue=q,
            episodes_by_series={7: eps})
    [item] = b["in_progress"]
    assert item["seasons"] == [1]
    assert item["counts"] == {"downloaded": 2, "downloading": 1, "stalled": 1, "missing": 1,
                              "unaired": 2, "total": 7}
    assert item["stuck"] and item["next_air"] == ts(7)


def test_caught_up_airing_show_is_completed_with_next_ep():
    s = series(8, [(1, 2, 2)])
    eps = [ep(1, 8, 1, 1, has_file=True), ep(2, 8, 1, 2, has_file=True), ep(3, 8, 1, 3, air_days=3)]
    hist = [{"eventType": "downloadFolderImported", "episodeId": 2, "date": ts(-2)}]
    b = run(requests=[request("tv", 1, 8, seasons=[1], status=5)], series=[s],
            episodes_by_series={8: eps}, sonarr_history=hist)
    [item] = b["completed"]
    assert item["completed_at"] == ts(-2) and item["next_air"] == ts(3)


def test_finished_long_ago_is_hidden():
    s = series(9, [(1, 1, 1)])
    b = run(requests=[request("tv", 1, 9, seasons=[1], status=5)], series=[s],
            episodes_by_series={9: [ep(1, 9, 1, 1, has_file=True)]})
    assert b["in_progress"] == [] and b["completed"] == []


def test_declined_and_unmapped_requests_are_skipped():
    s = series(7, [(1, 1, 0)])
    reqs = [request("tv", 1, 7, seasons=[1], status=3), request("tv", 2, 999, seasons=[1])]
    b = run(requests=reqs, series=[s], episodes_by_series={7: [ep(1, 7, 1, 1)]})
    assert b["in_progress"] == []


def test_requests_for_same_show_merge():
    s = series(7, [(1, 1, 0), (2, 1, 0)])
    reqs = [request("tv", 1, 7, seasons=[1], who="Alex", days=-5),
            request("tv", 1, 7, seasons=[2], who="Sam", days=-1)]
    b = run(requests=reqs, series=[s], episodes_by_series={7: [ep(1, 7, 1, 1), ep(2, 7, 2, 1)]})
    [item] = b["in_progress"]
    assert item["seasons"] == [1, 2] and item["requested_by"] == "Alex & Sam"
    assert item["requested_at"] == ts(-1)


def test_name_map_renames_requesters():
    s = series(7, [(1, 1, 0)])
    reqs = [request("tv", 1, 7, seasons=[1], who="admin"), request("tv", 1, 7, seasons=[1], who="Sam")]
    b = run(requests=reqs, series=[s], episodes_by_series={7: [ep(1, 7, 1, 1)]}, names={"admin": "Jane"})
    assert b["in_progress"][0]["requested_by"] == "Jane & Sam"


def test_episode_fetch_plan_skips_complete_quiet_shows():
    done, busy, upcoming = series(1, [(1, 3, 3)]), series(2, [(1, 3, 1)]), series(3, [(1, 0, 0)])
    reqs = [request("tv", i, i, seasons=[1]) for i in (1, 2, 3)]
    assert plan_episode_fetch(reqs, [done, busy, upcoming], hot=set()) == [2, 3]
    assert plan_episode_fetch(reqs, [done, busy, upcoming], hot={1}) == [1, 2, 3]


# ── movies ──

def movie(mid, **kw):
    return {"id": mid, "title": f"Movie {mid}", "year": 2025, "images": [], "monitored": True,
            "hasFile": False, "isAvailable": True, **kw}


def test_unreleased_movie_is_waiting_not_missing():
    m = movie(5, isAvailable=False, digitalRelease=ts(20), physicalRelease=ts(40))
    b = run(requests=[request("movie", 1, 5)], movies=[m])
    [item] = b["in_progress"]
    assert item["episodes"][0]["state"] == "unaired" and item["next_air"] == ts(20)
    assert not item["stuck"]


def test_movie_states():
    reqs = [request("movie", i, i) for i in (1, 2, 3)]
    movies = [movie(1), movie(2), movie(3, hasFile=True)]
    hist = [{"eventType": "downloadFolderImported", "movieId": 3, "date": ts(-1)}]
    b = run(requests=reqs, movies=movies, radarr_queue=[qrec(movieId=2)], radarr_history=hist)
    states = {i["id"]: i["episodes"][0]["state"] for i in b["in_progress"] + b["completed"]}
    assert states == {"movie:1": "missing", "movie:2": "downloading", "movie:3": "downloaded"}
