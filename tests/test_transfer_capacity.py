"""Small recorder snapshots exercise transfer limits without large files or a tunnel."""

import hashlib
from contextlib import closing

import pytest

from dgtledger import backup, transfer
from dgtledger.store import Store, new_game


@pytest.fixture
def recorder(tmp_path, monkeypatch):
    with closing(Store(tmp_path / "pi" / "ledger.db")) as pi:
        with pi.transaction():
            pi.insert(new_game(moves=["d2d4"]))
            pi.insert(new_game(moves=["e2e4", "e7e5"]))
            # An active game counts towards game count and bytes, but not closed plies.
            pi.insert(new_game(moves=["c2c4"], notes="Private live notes" * 80), live=True)
        game_bytes = sum(len(row[0].encode()) for row in pi.db.execute("SELECT data FROM games"))
        data = backup.snapshot(pi.path, tmp_path / "fixture.db").read_bytes()

    def download(_port, path):
        path.write_bytes(data)
        return hashlib.sha256(data).hexdigest()

    monkeypatch.setattr(transfer, "_download", download)
    with closing(Store(tmp_path / "pc" / "ledger.db")) as desk:
        yield (
            desk,
            {
                "_MAX_BYTES": (len(data), "snapshot size"),
                "_MAX_GAMES": (3, "games"),
                "_MAX_GAME_BYTES": (game_bytes, "game data"),
                "_MAX_PLIES": (3, "half-moves in closed games"),
            },
        )


@pytest.mark.parametrize("key", ["_MAX_BYTES", "_MAX_GAMES", "_MAX_GAME_BYTES", "_MAX_PLIES"])
def test_warning_from_first_pull_or_repeat(recorder, monkeypatch, key):
    desk, usage = recorder
    used, name = usage[key]
    # One unit of capacity separates just below three quarters from the warning.
    monkeypatch.setattr(transfer, key, used * 4 // 3 + 1)
    first = transfer.pull(desk)
    assert first["imported"] == 2 and first["active"] == 1
    assert "capacity_warning" not in first
    monkeypatch.setattr(transfer, key, used * 4 // 3)
    repeat = transfer.pull(desk)
    assert repeat["imported"] == 0 and repeat["archive"] == first["archive"]
    assert f"({name} 75%)" in repeat["capacity_warning"]
    assert "Private live notes" not in repeat["capacity_warning"]


def test_all_limits_at_capacity_still_preserve_the_archive(recorder, monkeypatch):
    desk, usage = recorder
    for key, (used, _) in usage.items():
        monkeypatch.setattr(transfer, key, used)
    report = transfer.pull(desk)
    for _, name in usage.values():
        assert f"{name} 100%" in report["capacity_warning"]
    assert report["imported"] == 2 and report["active"] == 1
    assert desk.events()[0]["detail"]["capacity_warning"] == report["capacity_warning"]
    assert (desk.path.parent / "archives" / report["archive"]).is_file()
