"""End-to-end API checks against private, empty SQLite files and no USB port."""

import hashlib
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from dgtledger.runtime import Runtime
from dgtledger.store import Store, new_game
from dgtledger.web import create_app


@pytest.fixture
def service(tmp_path):
    with closing(Store(tmp_path / "games.db")) as store:
        runtime = Runtime(store)
        with TestClient(
            create_app(runtime), base_url="http://localhost", headers={"X-Ledger": "1"}
        ) as client:
            yield client, runtime


def test_pgn_recovery_is_a_separate_reviewed_action(service):
    client, rt = service
    valid = '\ufeff[Event "Réunion"]\r\n\r\n1. e4 e5 *\r\n\r\n'.encode()
    data = valid + b'[Event "B"]\n\n1. e4 Ke5 *\n'
    before = rt.store.counts()
    assert client.post("/api/import", content=data).status_code == 400
    preview = client.post("/api/import/preview", content=data).json()
    assert preview["digest"] == hashlib.sha256(data).hexdigest()
    assert preview["valid"] == [1] and preview["total"] == 2
    assert preview["rejected"][0]["line"] == 5
    assert preview["rejected"][0]["error"] == "1... Ke5 is illegal in this position."
    url = "/api/import/valid?digest=" + preview["digest"]
    assert client.post(url, content=data[3:]).status_code == 400
    assert client.post(url, content=b"\xff").status_code == 400
    assert rt.store.counts() == before
    report = client.post(url, content=data).json()
    assert report["imported"] == 1 and report["rejected"] == preview["rejected"]
    assert client.post(url, content=data).json()["skipped"] == 1
    assert client.get("/api/games/1/pgn?mode=original").content == valid


def test_player_edits_leave_large_imported_comment_alone(service):
    client, rt = service
    note = "x" * 8193
    text = ('[Event "Club"]\n\n{' + note + "} 1. Nf3 *\n").encode()
    client.post("/api/import", content=text).raise_for_status()
    edit = {
        "white": "New player",
        "black": "?",
        "event": "Club",
        "date": "2026.12.26",
        "revision": 0,
        "result": "*",
    }
    client.post("/api/games/1/edit", json=edit).raise_for_status()
    assert rt.store.get(1)["notes"] == note
    assert client.get("/api/games/1/pgn?mode=original").content == text


def test_temporary_moves_preserve_game_and_require_offline_review(service):
    client, rt = service
    with rt.store.transaction():
        g = rt.store.insert(new_game(moves=["e2e4", "e7e5"]))
    original = rt.store.get(g["id"])
    request = {"ply": 1, "moves": ["c7c5", "g1f3"], "revision": g["revision"]}
    url = f"/api/games/{g['id']}/try"
    data = client.post(url, json=request).json()
    assert data["san"] == "1...c5 2. Nf3"
    assert data["positions"][1]["uci"] == "c7c5"
    assert "Sicilian" in data["opening"]["name"]
    assert "b8c6" in data["legal"]
    for bad in [{"revision": 999}, {"moves": ["c7c4"]}, {"ply": 11}]:
        assert client.post(url, json={**request, **bad}).status_code == 400
    assert client.post(url, json={**request, "moves": ["a2a3"] * 33}).status_code == 422
    assert rt.store.get(g["id"]) == original
    with rt.store.transaction():
        rt.store.insert(new_game(moves=["a2a4"]), live=True)
    assert client.post(url, json=request).status_code == 400


def test_keyset_activity_keeps_moves_after_idle_polling(service):
    client, rt = service
    with rt.store.transaction():
        g = rt.store.insert(new_game(moves=["e2e4"]))
        rt.store.event("started", g["id"])
        rt.store.event("move", g["id"], san="e4")
        for _ in range(220):
            rt.store.event("sent", g["id"], hex="42")
        rt.store.event("defaults")
    url = f"/api/events?game_id={g['id']}&limit=1"
    assert client.get(url + "&routine=true").json()[0]["kind"] == "sent"
    first = client.get(url).json()[0]
    assert first["detail"]["san"] == "e4"
    assert client.get(url + "&before=" + str(first["id"])).json()[0]["kind"] == "started"
    assert client.get("/api/events?before=0").status_code == 422
    assert client.get("/api/events?limit=501").status_code == 422


def test_one_position_review_respects_revision_and_game_history(service):
    client, rt = service
    with rt.store.transaction():
        g = rt.store.insert(new_game(moves=["f2f3", "e7e5"]))
    request = {"ply": 2, "moves": ["g2g4", "d8h4"], "revision": g["revision"]}
    url = f"/api/games/{g['id']}/evaluate"
    assert client.post(url, json=request).status_code == 400  # No engine installed
    rt.engine = "must-never-launch"
    assert client.post(url, json={**request, "revision": 999}).status_code == 400
    result = client.post(url, json=request).json()
    assert result["position"]["result"] == "0-1" and result["seconds"] == 0
    assert rt.store.analysis(g["id"]) is None


def test_session_export_omits_example_and_respects_played_date(service):
    client, rt = service
    client.post("/api/example", json={}).raise_for_status()
    assert client.get("/api/export").status_code == 400
    with rt.store.transaction():
        rt.store.insert(new_game(moves=["g1f3"], date="2026.11.01"))
        rt.store.insert(new_game(moves=["b2b4"], date="2026.11.02"))
    all_games = client.get("/api/export")
    assert all_games.headers["X-Included"] == "2"
    assert all_games.headers["X-Omitted"] == "1"
    pgn = client.get("/api/export?date=2026.11.02")
    assert pgn.headers["X-Included"] == "1"
    assert "1. b4" in pgn.text and "Nf3" not in pgn.text
    assert client.get("/api/export?date=2026.11.31").status_code == 400


def test_space_for_snapshot_includes_wal_and_releases_lock(service, monkeypatch):
    from types import SimpleNamespace

    client, rt = service
    before = client.get("/api/state").json()["ledger_bytes"]
    with rt.store.transaction():
        rt.store.chunk(b"x" * 65536, 1, 0)
    updated = client.get("/api/state").json()["ledger_bytes"]
    assert updated > before
    with monkeypatch.context() as m:
        m.setattr("dgtledger.web.shutil.disk_usage", lambda _: SimpleNamespace(free=before))
        assert client.get("/api/snapshot").status_code == 507
    assert len(client.get("/api/snapshot").content) == updated


@pytest.mark.parametrize("rotated", [False, True])
def test_hints_name_starting_squares_without_changing_sensor_state(service, rotated):
    client, rt = service
    raw = "rnbqkbnrpppppppp................................PPPPPPPP..BQKBNR"
    cells = raw[::-1] if rotated else raw
    with rt.store.lock:
        rt.rec.status("connected", "Simulator", now=0)
        rt.rec.feed(b"\x86\x00\x43" + bytes(".PRNBKQprnbkq".index(s) for s in cells), now=2)
        rt.rec.tick(now=4)
    state = client.get("/api/state").json()
    assert state["phase"] == "setup" and state["setup"]["cells"] == raw
    assert state["cells"] == rt.rec.physical
    assert [d["square"] for d in state["setup"]["differences"]] == ["a1", "b1"]
