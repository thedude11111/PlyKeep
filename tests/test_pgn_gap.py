"""A legal continuation cannot rule out a repetition during missing USB reads."""

from contextlib import closing
from io import StringIO

import chess
import chess.pgn
import pytest

from dgtledger.batch import export_games
from dgtledger.library import corrected_copy, import_pgn
from dgtledger.notation import export_pgn, parse_pgn
from dgtledger.partial import import_valid, preview_pgn
from dgtledger.recorder import Recorder
from dgtledger.store import Store, new_game

STATUS = '[DGTStatus "Sensor gap - verify moves"]'
IMPORTED = "Imported PGN reports a sensor gap"


def dump(score):
    board = chess.Board()
    for token in score.split():
        board.push_san(token)
    codes = bytes(".PRNBKQprnbkq".index(piece) for piece in "".join(str(board).split()))
    return b"\x86\x00\x43" + codes


def test_unseen_repetition_marks_plain_annotated_and_batch_scores(tmp_path):
    with closing(Store(tmp_path / "games.db")) as store:
        rec = Recorder(store)
        rec.status("connected", "Fixture", now=0)
        for n, score in enumerate(("", "e4", "e4 e5", "e4 e5 Nf3"), 1):
            rec.feed(dump(score), now=n)
            rec.tick(now=n + 0.6)
        rec.feed(dump("e4 e5 Nf3 Nc6"), now=5)
        rec.status("disconnected", "Private USB details", now=5.1)
        rec.status("connected", "Fixture", now=19)
        played = "e4 e5 Nf3 Nc6 Ng1 Nb8 Nf3 Nc6"
        assert dump(played) == dump("e4 e5 Nf3 Nc6")
        rec.feed(dump(played), now=20)
        rec.tick(now=21)
        rec.feed(dump(played + " Bc4"), now=22)
        rec.tick(now=23)
        gid = rec.finish(rec.game_id, "*", rec.game["revision"])
        game = store.get(gid)
        assert len(game["moves"]) == 5 and "Gap in sensor data" in game["flags"]
        analysis = {
            "engine": "Fixture",
            "positions": [{"ply": n, "cp": n} for n in range(6)],
        }
        plain = export_pgn(game)
        annotated = export_pgn(game, analysis)
        for text in (plain, annotated):
            assert text.count(STATUS) == 1 and "Private USB details" not in text
            parsed = chess.pgn.read_game(StringIO(text))
            assert not parsed.errors
            assert parsed.headers["DGTStatus"] == "Sensor gap - verify moves"
            assert [m.uci() for m in parsed.mainline_moves()] == game["moves"]
        assert "[%eval " in annotated
        copy = corrected_copy(store, gid, game["revision"], played.split() + ["Bc4"], "*")
        reviewed = export_pgn(store.get(copy))
        assert STATUS not in reviewed
        assert export_games(store, game["date"]) == (plain + reviewed, 2, 0)
        assert store.get(gid) == game


@pytest.mark.parametrize("flag", ["Gap in sensor data", "Check opening after reconnect"])
def test_wireless_and_reimport_keep_gap_without_trusting_imported_text(tmp_path, flag):
    with closing(Store(tmp_path / "games.db")) as store:
        with store.transaction():
            store.insert(new_game("bridge", moves=["d2d4"], flags=[flag, "Private details"]))
        generated, included, omitted = export_games(store)
        assert (included, omitted) == (1, 0)
        assert STATUS in generated and "Private details" not in generated
        original = "\ufeff" + generated.replace("\n", "\r\n")
        (gid,) = import_pgn(store, original)["ids"]
        assert import_pgn(store, original)["skipped"] == 1
        saved = store.get(gid)
        assert saved["original"].encode() == original.encode()
        assert saved["flags"] == [IMPORTED]
        assert saved["source"] == "import" and not saved["notes"]
        assert export_pgn(saved) == generated
        assert export_games(store) == (generated * 2, 2, 0)


def test_only_the_exact_known_status_becomes_an_advisory(tmp_path):
    for status in ("Verified", "Sensor gap - verify moves!", "Device 12345"):
        text = f'[DGTStatus "{status}"]\n\n1. c4 *'
        (game,) = parse_pgn(text)
        assert game["original"] == text and not game.get("flags")
        assert "DGTStatus" not in export_pgn(game)
    clean = new_game(moves=["e2e4"], flags=["Verify adjusted move"])
    assert "DGTStatus" not in export_pgn(clean)
    assert "DGTStatus" not in export_pgn(new_game(moves=["e2e4"]))

    # The selective importer must not leak a warning across game boundaries.
    text = f'[Event "A"]\n{STATUS}\n\n1. e4 *\n[Event "B"]\n\n1. e5 *\n[Event "C"]\n\n1. c4 *'
    with closing(Store(tmp_path / "review.db")) as store:
        report = preview_pgn(text)
        assert report["valid"] == [1, 3]
        marked, clean = import_valid(store, text, report["digest"])["ids"]
        assert store.get(marked)["flags"] == [IMPORTED]
        assert store.get(clean)["flags"] == []


def test_supplemental_headers_have_standard_order_for_an_annotated_custom_position():
    raw = f'{STATUS}\n[FEN "7k/P7/8/8/8/8/8/7K w - - 0 10"]\n\n10. a8=N *'
    (game,) = parse_pgn(raw)
    engine = {"engine": "Fixture", "positions": [{"ply": 0}, {"ply": 1}]}
    text = export_pgn(game, engine)
    tags = [line.split(" ", 1)[0][1:] for line in text.splitlines() if line.startswith("[")]
    assert tags[:7] == ["Event", "Site", "Date", "Round", "White", "Black", "Result"]
    assert tags[7:] == ["Annotator", "DGTStatus", "FEN", "SetUp"]
    assert parse_pgn(text)[0]["moves"] == ["a7a8n"]
