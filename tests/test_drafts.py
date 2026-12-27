"""Real SQLite and simulated DGT observations of missed or overlapping moves."""

import io
import json
from contextlib import closing

import chess
import chess.pgn
import pytest
from fastapi.testclient import TestClient

from dgtledger import transfer
from dgtledger.backup import snapshot
from dgtledger.drafts import choices_for
from dgtledger.library import corrected_copy
from dgtledger.recorder import Recorder, board_for
from dgtledger.runtime import Runtime
from dgtledger.store import Store
from dgtledger.web import create_app


def position(line):
    b = chess.Board()
    for san in line.split():
        b.push_san(san)
    return b


def dump(line="", rotated=False):
    symbols = "".join(str(position(line)).split())
    if rotated:
        symbols = symbols[::-1]
    return b"\x86\x00\x43" + bytes(".PRNBKQprnbkq".index(s) for s in symbols)


def sample(r, line, at, rotated=False, settle=1.4):
    r.feed(dump(line, rotated), now=at)
    r.tick(now=at + settle)


@pytest.fixture
def recorder(tmp_path):
    with closing(Store(tmp_path / "board.db")) as store:
        r = Recorder(store)
        r.status("connected", "Test", now=0)
        yield r


@pytest.mark.parametrize("rotated", [False, True])
@pytest.mark.parametrize("prefix", ["", "e4"])
def test_two_missed_moves_restart_reset_and_snapshot(recorder, tmp_path, rotated, prefix):
    r = recorder
    sample(r, "", 1, rotated)
    if prefix:
        sample(r, prefix, 3, rotated)
    line = "e4 c5" + (" Nf3" if prefix else "")
    sample(r, line, 5, rotated)
    assert r.draft["observations"] == 1 and r.issue
    r = Recorder(r.store)
    assert r.draft and not r.raw
    r.status("connected", "Restart", now=7)
    sample(r, "e4 c5 Nf3 d6", 8, rotated)
    assert r.issue
    sample(r, "e4 c5 Nf3 d6 d4 cxd4", 10, rotated)
    sample(r, "e4 c5 Nf3 d6 d4 cxd4 Nxd4", 12, rotated)
    sample(r, "", 15, rotated, 2)
    assert r.armed and not r.draft and not r.store.setting("draft")
    saved = r.store.get(r.last_game_id)
    assert saved["moves"] == (["e2e4"] if prefix else [])
    assert saved["flags"] and saved["result"] == "*" and not saved["live"]
    options = choices_for(board_for(saved), saved["draft"])
    assert [o["line"] for o in options] == [
        ["e2e4", "c7c5", "g1f3", "d7d6", "d2d4", "c5d4", "f3d4"]
    ]
    rows, active = transfer._inspect(snapshot(r.store.path, tmp_path / "test.db"))
    assert not active
    assert json.loads(rows[0])["draft"] == saved["draft"]
    sample(r, "d4", 18, rotated)
    assert r.game["moves"] == ["d2d4"] and r.game_id != r.last_game_id


@pytest.mark.parametrize("prefix", ["", "e4"])
def test_review_only_the_confirmed_prefix_of_a_draft(recorder, prefix):
    r = recorder
    sample(r, "", 1)
    if prefix:
        sample(r, prefix, 3)
    sample(r, "e4 c5" + (" Nf3" if prefix else ""), 5)
    sample(r, "", 8, settle=2)
    old = r.store.get(r.last_game_id)
    assert old["draft"]
    args = (r.store, old["id"], old["revision"], old["moves"], "*")
    if not prefix:
        with pytest.raises(ValueError, match="at least one"):
            corrected_copy(*args)
        return
    new = r.store.get(corrected_copy(*args))
    assert new["moves"] == ["e2e4"] and not new.get("draft")
    assert new["parent_uid"] == old["uid"] and r.store.get(old["id"]) == old
    with pytest.raises(ValueError, match="No moves changed"):
        corrected_copy(r.store, new["id"], new["revision"], new["moves"], "*")


def test_ambiguous_capture_with_common_suffix(recorder):
    r = recorder
    for k, line in enumerate(
        ["", "e4", "e4 a6", "e4 a6 e5", "e4 a6 e5 d5 exd6", "e4 a6 e5 d5 exd6 cxd6"]
    ):
        sample(r, line, k * 2 + 1)
    assert r.state()["draft"] == 2
    assert r.game["moves"] == ["e2e4", "a7a6", "e4e5"]
    verify = choices_for(r.board, r.draft)
    assert {tuple(v["moves"]) for v in verify} == {
        ("d7d5", "e5d6", "c7d6"),
        ("d7d6", "e5d6", "c7d6"),
    }
    for key in [None, "stale"]:
        with pytest.raises(ValueError):
            r.finish(r.game_id, "*", r.game["revision"], draft_key=key)
    saved = r.store.get(r.finish(r.game_id, "1/2-1/2", r.game["revision"], draft_key=r.draft_key()))
    assert saved["draft"]["reported_result"] == "1/2-1/2" and saved["result"] == "*"
    assert saved["draft"]["observations"] == 2


def test_require_full_frame_after_fields_even_if_same_timestamp(recorder):
    r = recorder
    sample(r, "", 1)
    fields = bytes.fromhex("8e00053400 8e00050c00 8e00052401 8e00051c07")
    r.feed(dump() + fields, now=3)
    r.tick(now=5)
    assert r.issue and not r.draft
    r.feed(dump("e4 e5"), now=5.1)
    r.tick(now=5.2)
    assert r.draft["observations"] == 1


def test_archived_review_required_and_copy_preserves_source(recorder):
    store = recorder.store
    rt = Runtime(store, engine="not-started")
    r = rt.rec
    r.status("connected", "test", now=0)
    sample(r, "", 1)
    sample(r, "e4 e5", 3)
    old_key = r.draft_key()
    sample(r, "e4 e5 Nf3", 5)
    with TestClient(create_app(rt), base_url="http://localhost", headers={"X-Ledger": "1"}) as c:
        q = {"revision": 0, "result": "1-0", "draft_key": old_key}
        assert c.post("/api/games/0/finish", json=q).status_code == 400
        q["draft_key"] = c.get("/api/state").json()["draft_key"]
        saved = c.post("/api/games/0/finish", json=q).json()["id"]
        url = f"/api/games/{saved}"
        g = c.get(url).json()
        assert not g["moves"] and not g["live"]
        assert c.get("/api/games").json()[0]["draft"]
        assert c.get(url + "/pgn").status_code == 400
        assert c.post(url + "/analyse", json={}).status_code == 400
        item = g["choices"][0]
        assert item["san"] == ["e4", "e5", "Nf3"] and item["next"] == "Black"
        body = {"revision": g["revision"], "moves": item["line"], "result": "1-0"}
        new = c.post(url + "/copy", json=body).json()["id"]
        assert new != saved and c.get(url).json() == g
        assert c.post(url + "/copy", json=body).json()["id"] == new
        score = chess.pgn.read_game(io.StringIO(c.get(f"/api/games/{new}/pgn").text))
        assert not score.errors and score.headers["Result"] == "1-0"
        assert [m.uci() for m in score.mainline_moves()] == item["line"]


@pytest.mark.parametrize(
    "bad",
    [
        {"paths": []},
        {"paths": [{"moves": ["e2e4"], "rollback": 0}]},
        {"cells": "." * 64},
        {"observations": True},
        {"rotated": 1},
        {"reported_result": "none"},
        {"started": "unknown"},
        {"paths": [{"rollback": 0, "moves": ["e2e4", "e7e9"]}]},
    ],
)
def test_transfer_rejects_damaged_draft(recorder, bad):
    r = recorder
    sample(r, "", 1)
    sample(r, "e4 e5", 3)
    saved = r.store.get(r.finish(None, "*", 0, draft_key=r.draft_key()))
    saved["draft"].update(bad)
    with pytest.raises(ValueError):
        transfer._validate_game(saved["uid"], json.dumps(saved))


@pytest.mark.parametrize("rotated", [False, True])
def test_supply_known_score_when_connected_late(recorder, rotated):
    r = recorder
    sample(r, "d4 Nf6 c4", 1, rotated)
    assert not r.armed and r.state()["phase"] == "setup"
    held = r.physical
    for moves in [[], ["d4", "Nf6"], ["d4", "c4"], ["d4", "d5", "c4"]]:
        with pytest.raises(ValueError):
            r.resume(held, moves)
    assert not r.store.active()
    with pytest.raises(ValueError):
        r.resume("." * 64, ["d4", "Nf6", "c4"])
    game_id = r.resume(held, ["d4", "g8f6", "c4"])
    prior = r.store.get(game_id)
    assert all(item["at"] is None for item in prior["times"])
    assert prior["flags"] and r.rotated == rotated
    with pytest.raises(ValueError):
        r.resume(held, ["d4", "g8f6", "c4"])
    sample(r, "d4 Nf6 c4 e6", 4, rotated)
    assert r.game["moves"] == ["d2d4", "g8f6", "c2c4", "e7e6"]
    assert r.game["times"][-1]["at"]


def test_genuine_or_sliding_checkmate(recorder):
    r = recorder
    line = ""
    for n, token in enumerate(["", "h4", "e5", "f4", "Qf6", "fxe5", "Qf3", "a3"]):
        line = (line + " " + token).strip()
        sample(r, line, 1 + n * 2)
    sample(r, line + " Qg3#", 18, settle=0.46)
    assert r.game and r.candidate and not r.last_game_id
    sample(r, line + " Qh3", 18.55, settle=0.5)
    sample(r, line + " Qh3 gxh3", 20)
    assert r.game["moves"][-2:] == ["f3h3", "g2h3"]
    sample(r, "", 22, settle=2)
    last = r.last_game_id
    for n, token in enumerate(line.split()):
        sample(r, " ".join(line.split()[: n + 1]), 26 + n * 2)
    sample(r, line + " Qg3#", 42, settle=3.1)
    assert r.last_game_id != last and r.store.get(r.last_game_id)["result"] == "0-1"


def test_finish_on_reset_and_opposite_orientation(recorder):
    r = recorder
    sample(r, "", 1)
    sample(r, "e4", 3)
    r.feed(dump(), now=5)
    r.finish(r.game_id, "*", r.game["revision"])
    r.feed(dump(rotated=True), now=5.08)
    sample(r, "c4", 5.2, True)
    assert r.rotated and r.game["moves"] == ["c2c4"]


@pytest.mark.parametrize("rotated", [False, True])
def test_two_moves_then_a_third_while_starting_again(recorder, rotated):
    r = recorder
    sample(r, "", 1, rotated)
    r.feed(dump("e4 e5", rotated), now=3)
    assert not r.draft and not r.game
    r = Recorder(r.store)
    r.status("connected", "Restart", now=4)
    sample(r, "e4 e5 Nf3", 5, rotated)
    assert r.draft and not r.game
    sample(r, "e4 e5 Nf3 Nc6", 7, rotated)
    sample(r, "", 10, rotated, 2)
    saved = r.store.get(r.last_game_id)
    assert not saved["moves"] and saved["flags"]
    assert choices_for(board_for(saved), saved["draft"])[0]["san"] == ["e4", "e5", "Nf3", "Nc6"]
