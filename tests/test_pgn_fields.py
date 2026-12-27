"""Synthetic PGN fields across the phone bridge and Windows library."""

import json
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from android.app.src.main.python.mobile import Ledger
from dgtledger.notation import export_pgn, parse_pgn
from dgtledger.runtime import Runtime
from dgtledger.store import Store, new_game
from dgtledger.web import create_app


def test_phone_and_windows_preserve_spacing_in_names_and_comments(tmp_path):
    fields = {
        "white": 'Zoë\u00a0de "Lune" \\ A',
        "black": "山田\u3000花子",
        "event": "Équipe  A",
        "site": "نادي الشطرنج",
        "round": "?",
        "date": "2024.02.??",
        "notes": "Étude\u202f!  対局",
        "moves": ["e2e4", "c7c5"],
        "result": "1/2-1/2",
    }
    with closing(Ledger(tmp_path / "phone.db")) as phone:
        with phone.store.transaction():
            game = phone.store.insert(new_game(**fields))
        request = json.dumps({"op": "pgn", "id": game["id"]})
        score = json.loads(phone.command(request))["value"]

    # An external recorder can add supplemental tags and clock annotations.
    source = score.replace("\n\n{", '\n[Board "17"]\n\n{').replace("e4 ", "e4 {[%clk 0:05:00]} ")
    assert '[Board "17"]' in source and "[%clk 0:05:00]" in source
    with (
        closing(Store(tmp_path / "desktop.db")) as store,
        TestClient(
            create_app(Runtime(store)), base_url="http://127.0.0.1", headers={"X-Ledger": "1"}
        ) as client,
    ):
        (ident,) = client.post("/api/import", content=source.encode()).json()["ids"]
        url = f"/api/games/{ident}/pgn"
        assert client.get(url + "?mode=original").content == source.encode()
        plain = client.get(url).content.decode()
    assert plain == score
    (saved,) = parse_pgn(plain)
    assert {key: saved[key] for key in fields} == fields


def test_custom_start_can_cross_to_ten_digit_move_number():
    fen = "rnbqkbnr/ppp1pppp/8/8/3pP3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 999999999"
    (game,) = parse_pgn(f'[FEN "{fen}"]\n\n999999999... dxe3 fxe3 *')
    score = export_pgn(game)
    assert "999999999... dxe3 1000000000. fxe3 *" in score
    assert parse_pgn(score) == [dict(game, original=score)]
    with pytest.raises(ValueError, match="Expected move number"):
        parse_pgn(score.replace("1000000000.", "1000000001."))
