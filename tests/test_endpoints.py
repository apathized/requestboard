"""Endpoint behaviour in mock mode (no real services touched)."""

import pytest
from fastapi.testclient import TestClient

from app import actions, config, main


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(config, "SOURCE", "mock")
    monkeypatch.setattr(main, "pings", actions.Cooldown(actions.PING_COOLDOWN))
    monkeypatch.setattr(main, "searches", actions.Cooldown(actions.SEARCH_TITLE_COOLDOWN))
    monkeypatch.setattr(main, "search_budget", actions.Budget(3, 3600))
    return TestClient(main.app)


def stuck_ids(client):
    board = client.get("/api/board").json()
    return [i["id"] for i in board["in_progress"] if i["stuck"]], board


def test_board_has_search_state_and_no_private_keys(client):
    ids, board = stuck_ids(client)
    assert board["search_budget"] == {"limit": 3, "remaining": 3, "next_slot_at": None}
    for i in board["in_progress"]:
        assert i["search"]["state"] == "ready"
        assert not any(k.startswith("_") for k in i)


def test_search_limits(client):
    ids, _ = stuck_ids(client)
    assert len(ids) >= 4
    r = client.post(f"/api/search/{ids[0]}")
    assert r.status_code == 200 and r.json()["search"]["state"] == "cooldown"
    again = client.post(f"/api/search/{ids[0]}")
    assert again.status_code == 429 and again.json()["detail"]["reason"] == "title"
    assert client.post(f"/api/search/{ids[1]}").status_code == 200
    third = client.post(f"/api/search/{ids[2]}")
    assert third.json()["search_budget"]["remaining"] == 0
    assert third.json()["search_budget"]["next_slot_at"]
    blocked = client.post(f"/api/search/{ids[3]}")
    assert blocked.status_code == 429 and blocked.json()["detail"]["reason"] == "budget"


def test_search_and_ping_reject_items_that_arent_stuck(client):
    board = client.get("/api/board").json()
    done_id = board["completed"][0]["id"]
    assert client.post(f"/api/search/{done_id}").status_code == 404
    assert client.post(f"/api/ping/{done_id}").status_code == 404


def test_ping_once_per_day(client):
    ids, _ = stuck_ids(client)
    assert client.post(f"/api/ping/{ids[0]}").json() == {"id": ids[0], "pinged": True}
    board = client.get("/api/board").json()
    assert next(i for i in board["in_progress"] if i["id"] == ids[0])["pinged"] is True
