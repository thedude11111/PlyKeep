"""Exercise the local HTTP contract with a real journal and simulated USB input."""

import io
from contextlib import closing
from threading import Event

import chess
import chess.pgn
import pytest
from fastapi.testclient import TestClient
from serial.tools.list_ports_common import ListPortInfo

from dgtledger.runtime import Runtime
from dgtledger.store import Store
from dgtledger.web import create_app

# DGT sensor order a8 through h1. These packets deliberately avoid using the
# implementation's encoder or chess move classification.
START = (
    b"\x86\x00\x43"
    + bytes.fromhex("08 09 0a 0c 0b 0a 09 08")
    + b"\x07" * 8
    + b"\x00" * 32
    + b"\x01" * 8
    + bytes.fromhex("02 03 04 06 05 04 03 02")
)
E4 = bytes.fromhex("8e 00 05 34 00 8e 00 05 24 01")
E5 = bytes.fromhex("8e 00 05 0c 00 8e 00 05 1c 07")
NF3 = bytes.fromhex("8e 00 05 3e 00 8e 00 05 2d 03")
OVERLAP = E4[:5] + E5[:5] + E4[5:] + E5[5:]


class Review:
    """A controllable analysis boundary. The runtime owns the actual worker thread."""

    def __init__(self):
        self.entered = Event()
        self.release = Event()
        self.budgets = []
        self.crash = False

    def __call__(self, executable, start_fen, moves, *, seconds, progress):
        self.budgets.append(seconds)
        progress(1, 1 + len(moves))
        self.entered.set()
        if not self.release.wait(timeout=5):
            raise TimeoutError("Test did not release the worker")
        if self.crash:
            raise OSError("simulated engine failure")
        positions = [{"ply": n, "cp": 30, "depth": 8} for n in range(1 + len(moves))]
        progress(len(positions), len(positions))
        return {"engine": "Offline test engine", "seconds": seconds, "positions": positions}


@pytest.fixture
def service(tmp_path, monkeypatch):
    engine = Review()
    monkeypatch.setattr("dgtledger.runtime.analyse", engine)
    with closing(Store(tmp_path / "board.db")) as store:
        rt = Runtime(store, engine="test-engine")
        with TestClient(
            create_app(rt), base_url="http://127.0.0.1:8765", headers={"X-Ledger": "1"}
        ) as client:
            try:
                yield client, rt, engine
            finally:
                engine.release.set()


def capture(rt, data=E4):
    # Advance the simulated clock under the real recorder lock so the service's
    # ticking thread cannot settle one half of an interleaved observation.
    with rt.store.lock:
        rt.rec.status("connected", "Simulated board", now=0)
        rt.rec.feed(bytes.fromhex("93 00 05 04 02") + START, now=1)
        rt.rec.feed(data[:3], now=1.5)
        rt.rec.feed(data[3:], now=2)
        rt.rec.tick(now=4)


def done(client, rt, engine):
    engine.release.set()
    rt.worker.join(timeout=5)
    assert not rt.worker.is_alive()
    return client.get("/api/state").json()["job"]["state"]


def download(client, game_id, mode="plain"):
    response = client.get(f"/api/games/{game_id}/pgn?mode={mode}")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/x-chess-pgn")
    game = chess.pgn.read_game(io.StringIO(response.content.decode("utf-8")))
    assert game is not None and not game.errors
    return game


def test_select_only_the_device_shown_in_the_port_picker(service, monkeypatch):
    client, rt, _ = service
    info = ListPortInfo("COM38", skip_link_detection=True)
    info.description, info.vid, info.pid = "USB Serial Device", 0x045B, 0x8111
    info.serial_number = "PrivateID"
    monkeypatch.setattr("dgtledger.transport.list_ports.comports", lambda: [info])
    attempts = []

    def fake_reader(port, *args, selection, **kwargs):
        attempts.append((port, selection))

    monkeypatch.setattr("dgtledger.runtime.run_serial", fake_reader)
    listing = client.get("/api/ports")
    assert "PrivateID" not in listing.text
    choice = listing.json()[0]
    body = {"device": choice["device"], "selection": choice["selection"]}
    info.serial_number = "Unrelated"
    assert client.post("/api/connect", json={"device": "COM38"}).status_code == 422
    stale = client.post("/api/connect", json=body)
    assert stale.status_code == 400 and "Refresh" in stale.json()["detail"]
    assert rt.reader is None and not attempts
    info.serial_number = "PrivateID"
    assert client.post("/api/connect", json=body).status_code == 200
    rt.reader.join(timeout=3)
    assert attempts == [("COM38", choice["selection"])]


def test_offline_licence_and_credits_are_plain_text(service):
    client, _, _ = service
    for path, expected in (("/licence", "GNU GENERAL PUBLIC LICENSE"), ("/notices", "PlyKeep")):
        response = client.get(path)
        assert response.status_code == 200 and expected in response.text
        assert response.headers["content-type"].startswith("text/plain")
    assert client.get("/notices/.data").status_code == 404


def test_table_card_works_through_the_dashboard(service):
    client, _, _ = service
    page = client.get("/table-card")
    assert page.status_code == 200
    assert "script-src 'self'" in page.headers["Content-Security-Policy"]
    for filename, path in (("bench.html", "/bench"), ("sidecar.html", "/guide")):
        assert f'href="{filename}"' in page.text
        linked = client.get("/" + filename, follow_redirects=True)
        assert linked.status_code == 200 and linked.url.path == path


def test_full_reading_must_confirm_the_current_layout(service):
    client, rt, _ = service
    rt.rec.status("connected", "Simulated board", now=0)
    assert client.get("/api/state").json()["confirmed_layout"] is False
    # A final h1 rook update can complete setup before any full reading of it.
    rt.rec.feed(START[:-1] + b"\x00")
    rt.rec.feed(bytes.fromhex("8e 00 05 3f 02"))
    state = client.get("/api/state").json()
    assert state["phase"] == "ready" and state["cells"] == state["expected"]
    assert state["confirmed_layout"] is False
    rt.rec.feed(START)
    assert client.get("/api/state").json()["confirmed_layout"] is True
    rt.rec.feed(E4)
    rt.rec.feed(bytes.fromhex("8d 00 0a 21 23 45 02 34 56 0d"))
    assert client.get("/api/state").json()["confirmed_layout"] is False
    e4 = bytearray(START)
    e4[3 + 52], e4[3 + 36] = 0, 1
    rt.rec.feed(bytes(e4))
    assert client.get("/api/state").json()["confirmed_layout"] is True
    rt.rec.status("disconnected", "Unplugged")
    assert client.get("/api/state").json()["confirmed_layout"] is False


def test_opening_repair_requires_current_cells_and_exact_agreement(service):
    client, rt, _ = service
    capture(rt, OVERLAP)
    state = client.get("/api/state").json()
    assert state["phase"] == "attention" and state["game_id"] is None
    repair = client.get("/api/options").json()
    choices = repair.pop("options")
    assert len(choices) == 1
    choice = choices[0]
    assert choice["san"] == ["e4", "e5"] and choice["next"] == "White"
    repair.update(moves=choice["moves"], rollback=choice["rollback"])
    for change in [{"cells": "." * 64}, {"moves": ["e2e4"]}, {"revision": 1}]:
        assert client.post("/api/repair", json=repair | change).status_code == 400
    assert client.get("/api/games").json() == []
    game_id = client.post("/api/repair", json=repair).json()["id"]
    assert client.post("/api/repair", json=repair).status_code == 400
    assert client.get("/api/options").status_code == 400
    game = client.get(f"/api/games/{game_id}").json()
    assert game["moves"] == ["e2e4", "e7e5"] and game["live"]
    assert game["positions"][-1]["cells"] == state["cells"]


def test_stale_recorder_session_cannot_write_to_a_different_ledger(service):
    client, rt, _ = service
    current = {"X-DGT-Session": client.get("/api/state").json()["session"]}
    previous = {"X-DGT-Session": "previous-recorder"}
    assert client.post("/api/example", headers=current, json={}).is_success
    before = rt.store.get(1)
    payload = {"revision": before["revision"], "ply": 1, "text": "Wrong game", "starred": True}
    denied = client.post("/api/games/1/note", headers=previous, json=payload)
    assert denied.status_code == 409
    assert "recorder changed" in denied.json()["detail"]
    assert rt.store.get(1) == before
    assert client.get("/api/snapshot", headers=previous).status_code == 409
    assert client.post("/api/games/1/note", headers=current, json=payload).is_success
    assert rt.store.get(1)["annotations"]["1"]["text"] == "Wrong game"


def test_resume_and_save_a_bookmark_after_game(service):
    client, rt, _ = service
    assert client.get("/api/health").headers["X-DGT-Session"] == rt.store.run
    with rt.store.lock:
        rt.rec.status("connected", "Synthetic board", now=0)
        board = chess.Board()
        board.push_san("d4")
        board.push_san("d5")
        data = bytes(".PRNBKQprnbkq".index(s) for s in "".join(str(board).split()))
        rt.rec.feed(START[:3] + data, now=1)
    cells = client.get("/api/state").json()["cells"]
    resume = {"cells": cells, "moves": ["d4", "d5"]}
    assert client.post("/api/resume", json=resume | {"moves": ["e4", "e5"]}).status_code == 400
    game = client.post("/api/resume", json=resume).json()["id"]
    url = f"/api/games/{game}"
    version = client.get(url).json()["revision"]
    edit = {"revision": version, "ply": 1, "text": "Try c4 next", "starred": True}
    assert client.post(url + "/note", json=edit).status_code == 400
    assert client.post(url + "/finish", json={"revision": version, "result": "*"}).is_success
    edit["revision"] = client.get(url).json()["revision"]
    assert client.post(url + "/note", json=edit).is_success
    assert client.post(url + "/note", json=edit).status_code == 400
    assert "Try c4" in download(client, game).next().comment
    assert client.get(url).json()["annotations"]["1"]["starred"]


def test_readings_show_lift_before_placement_only_after_finishing(service):
    client, rt, _ = service
    capture(rt)
    url = f"/api/games/{rt.rec.game_id}"
    assert client.get(url + "/readings").status_code == 400
    assert not client.get(url).json()["has_readings"]
    revision = client.get(url).json()["revision"]
    client.post(url + "/finish", json={"result": "*", "revision": revision}).raise_for_status()
    before = rt.store.counts()
    assert client.get(url).json()["has_readings"]
    trace = client.get(url + "/readings").json()
    kinds = [s["kind"] for s in trace["steps"]]
    assert kinds.index("lift") < kinds.index("place") < kinds.index("move")
    lift = trace["steps"][kinds.index("lift")]
    assert lift["squares"] == ["e2"] and lift["cells"].count("P") == 7
    assert rt.store.counts() == before


def test_branch_is_independent_and_hidden_while_playing(service):
    client, rt, _ = service
    game = client.post("/api/example", json={}).json()["id"]
    url = f"/api/games/{game}"
    initial = client.get(url).json()
    line = {"positions": [{"line": ["c5", "Nf3", "d6"]} for _ in initial["positions"]]}
    with rt.store.transaction():
        rt.store.put_analysis(game, line)
    steps = client.get(url + "/line/1").json()["positions"]
    assert [s["uci"] for s in steps] == ["", "c7c5", "g1f3", "d7d6"]
    assert steps[0]["fen"] == initial["positions"][1]["fen"]
    assert client.get(url).json()["positions"] == initial["positions"]
    capture(rt)
    assert client.get(url + "/line/1").status_code == 400


def test_players_move_captions_live_edit_stale_finish_and_plain_pgn(service):
    client, rt, _ = service
    names = {"white": "Zoë", "black": "سليم", "event": "Home match"}
    assert client.post("/api/players", json=names).status_code == 200
    capture(rt, E4 + E5)
    state = client.get("/api/state").json()
    assert state["phase"] == "recording"
    game_id = state["game_id"]
    url = f"/api/games/{game_id}"
    game = client.get(url).json()
    assert all(game[key] == value for key, value in names.items())
    assert [p["san"] for p in game["positions"]] == ["", "e4", "e5"]
    edit = {**names, "revision": game["revision"], "date": game["date"], "notes": "Round one"}
    assert client.post(url + "/edit", json=edit | {"result": "1-0"}).status_code == 400
    assert client.post(url + "/edit", json=edit | {"result": "*"}).status_code == 200
    with rt.store.lock:
        rt.rec.feed(NF3, now=5)
        rt.rec.tick(now=6)
    current = client.get(url).json()
    assert current["notes"] == "Round one" and current["moves"][-1] == "g1f3"
    assert client.post(url + "/edit", json=edit | {"result": "*"}).status_code == 400
    finish = {"revision": current["revision"], "result": "1/2-1/2"}
    assert client.post(url + "/finish", json=finish | {"result": "2-0"}).status_code == 422
    stale = finish | {"revision": game["revision"]}
    assert client.post(url + "/finish", json=stale).status_code == 400
    assert client.get(url).json()["live"]
    assert client.post(url + "/finish", json=finish).status_code == 200
    assert client.post(url + "/finish", json=finish).status_code == 400
    assert not client.get(url).json()["live"]
    saved = download(client, game_id)
    assert saved.headers["Black"] == names["black"]
    assert saved.headers["Result"] == "1/2-1/2" and saved.comment == "Round one"
    assert [m.uci() for m in saved.mainline_moves()] == ["e2e4", "e7e5", "g1f3"]
    log = client.get("/api/events", params={"game_id": game_id}).json()
    assert [x["detail"]["san"] for x in reversed(log) if x["kind"] == "move"] == ["e4", "e5", "Nf3"]


def test_sample_replay_is_separate_from_the_journal_and_untimed(service):
    client, rt, _ = service
    game_id = client.post("/api/example", json={}).json()["id"]
    before = rt.store.counts()
    report = client.get(f"/api/games/{game_id}/readings").json()
    assert report["source"] == "sample"
    assert not report["gaps"] and all(s["at"] is None for s in report["steps"])
    assert [s["kind"] for s in report["steps"][:4]] == ["dump", "lift", "place", "move"]
    assert [s["ply"] for s in report["steps"] if s["kind"] == "move"] == list(range(1, 14))
    assert rt.store.counts() == before and before["chunks"] == 0


def test_sample_review_pgn_and_live_analysis_lock(service):
    client, rt, engine = service
    game_id = client.post("/api/example").json()["id"]
    url = f"/api/games/{game_id}"
    assert client.post("/api/example").json()["id"] == game_id
    assert client.get("/api/state").json()["counts"]["chunks"] == 0
    game = client.get(url).json()
    assert game["source"] == "sample" and game["result"] == "1-0"
    assert chess.Board(game["positions"][-1]["fen"]).is_checkmate()
    assert client.get(url + "/pgn?mode=annotated").status_code == 400
    assert client.post(url + "/analyse", json={"preset": "quick"}).status_code == 200
    assert engine.entered.wait(5)
    assert client.get("/api/state").json()["job"]["done"] == 1
    assert client.post(url + "/analyse", json={}).status_code == 400
    assert done(client, rt, engine) == "done"
    annotated = download(client, game_id, "annotated")
    plain = download(client, game_id)
    assert list(annotated.mainline_moves()) == list(plain.mainline_moves())
    assert annotated.headers["Annotator"] == "Offline test engine"
    assert annotated.next().eval().white().score() == 30
    assert plain.next().eval() is None
    assert client.get(url).json()["analysis"]["engine"] == "Offline test engine"

    capture(rt)
    live = client.get("/api/state").json()["game_id"]
    assert live != game_id
    for target in [live, game_id]:
        assert client.post(f"/api/games/{target}/analyse", json={}).status_code == 400
        assert not client.get(f"/api/games/{target}").json().get("analysis")
    assert client.get(url + "/pgn?mode=annotated").status_code == 400
    assert engine.budgets == [0.15]
    # A USB gap must not release the lock while the game remains live.
    rt.rec.status("disconnected", "Unplugged", now=5)
    assert client.get("/api/state").json()["blocked"]
    revision = client.get(f"/api/games/{live}").json()["revision"]
    finish = {"revision": revision, "result": "*"}
    assert client.post(f"/api/games/{live}/finish", json=finish).status_code == 200
    assert client.get(url).json()["analysis"]["engine"] == "Offline test engine"


def test_phone_play_stops_an_existing_review_and_blocks_new_analysis(service):
    client, rt, engine = service
    game_id = client.post("/api/example").json()["id"]
    url = f"/api/games/{game_id}"
    assert client.post(url + "/analyse", json={"preset": "quick"}).status_code == 200
    assert engine.entered.wait(5)
    snapshot = {
        "stream": "a" * 32,
        "seq": 1,
        "moves": ["e2e4"],
        "phase": "recording",
        "result": "*",
    }
    rt.phone_live.update(snapshot)
    status = client.get("/api/state").json()
    assert status["blocked"] and status["phone_live"]["san"] == ["e4"]
    assert status["game_id"] is None and status["counts"]["games"] == 1
    assert done(client, rt, engine) == "cancelled"
    assert rt.store.analysis(game_id) is None
    assert client.post(url + "/analyse", json={}).status_code == 400
    body = {"revision": client.get(url).json()["revision"], "moves": [], "ply": 0}
    assert client.post(url + "/evaluate", json=body).status_code == 400
    assert client.post(url + "/try", json=body).status_code == 400
    rt.phone_live.update(snapshot | {"seq": 2, "phase": "saved"})
    assert client.post(url + "/analyse", json={}).status_code == 200
    assert done(client, rt, engine) == "done"
    assert client.get(url).json()["analysis"]["engine"] == "Offline test engine"
    rt.phone_live.update(snapshot | {"seq": 3})
    assert not client.get(url).json().get("analysis")
    assert client.get(url + "/pgn?mode=annotated").status_code == 400


def test_unresolved_opening_blocks_review_before_a_game_row_exists(service):
    client, rt, engine = service
    game_id = client.post("/api/example").json()["id"]
    capture(rt, OVERLAP)
    assert client.get("/api/state").json()["phase"] == "attention"
    assert client.post(f"/api/games/{game_id}/analyse", json={}).status_code == 400
    assert client.get("/api/state").json()["blocked"]
    assert not engine.entered.is_set()


@pytest.mark.parametrize("stop", ["user", "new_game", "engine_failure"])
def test_review_aborts_cleanly_without_partial_annotations(service, stop):
    client, rt, engine = service
    game_id = client.post("/api/example").json()["id"]
    url = f"/api/games/{game_id}"
    assert client.post(url + "/analyse", json={"preset": "deep"}).status_code == 200
    assert engine.entered.wait(5)
    assert engine.budgets == [0.6]
    if stop == "user":
        assert client.post("/api/cancel").status_code == 200
    elif stop == "new_game":
        capture(rt)
    else:
        engine.crash = True
    assert done(client, rt, engine) == ("error" if stop == "engine_failure" else "cancelled")
    assert not client.get(url).json()["analysed"]
    assert rt.store.analysis(game_id) is None
    assert client.get(url + "/pgn?mode=annotated").status_code == 400


def test_repair_alternatives_label_side_to_move_and_reject_stale_choices(service):
    client, rt, _ = service
    e3 = bytes.fromhex("8e 00 05 34 00 8e 00 05 2c 01")
    capture(rt, e3)
    with rt.store.lock:
        rt.rec.feed(E5[:5] + bytes.fromhex("8e 00 05 2c 00") + E5[5:] + E4[5:], now=9)
        rt.rec.tick(now=11)
    issue = client.get("/api/options").json()
    choices = issue.pop("options")
    assert {(c["rollback"], tuple(c["san"]), c["next"]) for c in choices} == {
        (0, ("e5", "e4"), "Black"),
        (1, ("e4", "e5"), "White"),
    }
    url = f"/api/games/{issue['id']}"
    chosen = next(c for c in choices if c["rollback"])
    repair = issue | {"rollback": chosen["rollback"], "moves": chosen["moves"]}
    game = client.get(url).json()
    edit = {k: game[k] for k in ("white", "black", "date", "result", "revision")}
    edit["notes"] = "Verify score"
    assert client.post(url + "/edit", json=edit).status_code == 200
    assert client.post("/api/repair", json=repair).status_code == 400
    assert client.get(url).json()["moves"] == ["e2e3"]
    repair["revision"] = client.get("/api/options").json()["revision"]
    assert client.post("/api/repair", json=repair).status_code == 200
    corrected = client.get(url).json()
    assert corrected["moves"] == ["e2e4", "e7e5"] and corrected["notes"] == "Verify score"
    assert chess.Board(corrected["positions"][-1]["fen"]).turn == chess.WHITE


def test_closed_game_rejects_impossible_result_and_works_without_engine(service):
    client, rt, engine = service
    rt.engine = None
    game_id = client.post("/api/example").json()["id"]
    url = f"/api/games/{game_id}"
    game = client.get(url).json()
    edit = {k: game[k] for k in ("white", "black", "date", "revision")}
    assert client.post(url + "/edit", json=edit | {"result": "0-1"}).status_code == 400
    assert client.get(url).json()["revision"] == game["revision"]
    assert not client.get("/api/state").json()["engine"]
    assert client.post(url + "/analyse", json={}).status_code == 400
    assert not engine.entered.is_set()
    assert download(client, game_id).headers["Result"] == "1-0"
