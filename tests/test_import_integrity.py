"""Adversarial archive retries with disposable ledgers and in-memory uploads only."""

import hashlib
import io
import sqlite3
from contextlib import ExitStack, closing

import pytest

from dgtledger import backup, transfer
from dgtledger.store import Store, new_game


def snapshot(store, path):
    return backup.snapshot(store.path, path).read_bytes()


def receive(store, payload):
    return transfer.receive(
        store,
        io.BytesIO(payload),
        size=len(payload),
        digest=hashlib.sha256(payload).hexdigest(),
    )


def archive(store, receipt):
    return store.path.parent / "archives" / receipt["archive"]


@pytest.fixture
def ledgers(tmp_path):
    with ExitStack() as stack:
        yield tuple(
            stack.enter_context(closing(Store(tmp_path / name / "ledger.sqlite3")))
            for name in ("phone", "desktop")
        )


def test_stale_active_snapshot_cannot_hide_a_later_finished_game(ledgers, tmp_path):
    phone, desktop = ledgers
    with phone.transaction():
        live = phone.insert(new_game(moves=["e2e4"]), live=True)
    stale = snapshot(phone, tmp_path / "before-finish.sqlite3")
    with phone.transaction():
        live.update(live=False, moves=["e2e4", "e7e5"], result="1/2-1/2")
        phone.save(live)
    finished = snapshot(phone, tmp_path / "after-finish.sqlite3")

    saved = receive(desktop, finished)
    original = desktop.get(saved["ids"][0])
    retry = receive(desktop, stale)
    assert retry["active"] == 1
    assert retry["imported"] == retry["skipped"] == retry["conflicts"] == 0
    assert desktop.get(original["id"]) == original
    assert archive(desktop, saved).read_bytes() == finished
    assert archive(desktop, retry).read_bytes() == stale
    assert receive(desktop, finished)["skipped"] == 1
    assert len(desktop.listing()) == 1


def test_same_score_on_two_recorders_keeps_both_game_identities(ledgers, tmp_path):
    phone, desktop = ledgers
    with closing(Store(tmp_path / "second-phone" / "ledger.sqlite3")) as second:
        # Identical names, timestamps and score do not establish game identity.
        shared = {
            "started": "2026-01-01T12:00:00+00:00",
            "ended": "2026-01-01T12:01:00+00:00",
            "moves": ["d2d4", "d7d5"],
            "result": "1/2-1/2",
        }
        for recorder in (phone, second):
            with recorder.transaction():
                recorder.insert(new_game(**shared))
        first_data = snapshot(phone, tmp_path / "first-phone.sqlite3")
        second_data = snapshot(second, tmp_path / "second-phone.sqlite3")
    first = receive(desktop, first_data)
    other = receive(desktop, second_data)
    assert first["imported"] == other["imported"] == 1
    assert first["ids"] != other["ids"]
    assert len({item["uid"] for item in desktop.listing()}) == 2
    assert receive(desktop, first_data)["skipped"] == 1
    assert receive(desktop, second_data)["skipped"] == 1
    assert len(desktop.listing()) == 2


def test_failed_batch_merge_retries_without_partial_games_or_duplicate_receipts(
    ledgers, tmp_path, monkeypatch
):
    phone, desktop = ledgers
    with phone.transaction():
        phone.insert(new_game(moves=["e2e4"]))
        phone.insert(new_game(moves=["d2d4"]))
    payload = snapshot(phone, tmp_path / "two-games.sqlite3")
    with desktop.transaction():
        existing = desktop.insert(new_game(moves=["c2c4"], notes="Saved review"))
        desktop.put_analysis(existing["id"], {"engine": "Fixture", "positions": []})
        desktop.set_setting("phone_address", "192.0.2.10")
    before = desktop.get(existing["id"])
    revision = desktop.setting("library_revision")
    original_event = desktop.event

    def fail_second_receipt(kind, game_id=None, **details):
        if kind == "imported" and game_id == 3:
            raise sqlite3.OperationalError("Fixture storage interruption")
        return original_event(kind, game_id, **details)

    with monkeypatch.context() as patch:
        patch.setattr(desktop, "event", fail_second_receipt)
        with pytest.raises(sqlite3.OperationalError, match="Fixture storage interruption"):
            receive(desktop, payload)
    assert desktop.get(existing["id"]) == before
    assert len(desktop.listing()) == 1 and not desktop.events()
    assert desktop.setting("library_revision") == revision
    folder = desktop.path.parent / "archives"
    (saved_archive,) = folder.iterdir()
    assert saved_archive.read_bytes() == payload
    modified = saved_archive.stat().st_mtime_ns

    retried = receive(desktop, payload)
    assert retried["ids"] == [2, 3] and retried["conflicts"] == 0
    assert archive(desktop, retried) == saved_archive
    assert saved_archive.stat().st_mtime_ns == modified
    assert saved_archive.read_bytes() == payload
    assert desktop.get(existing["id"]) == before
    assert desktop.analysis(existing["id"])["engine"] == "Fixture"
    assert desktop.setting("phone_address") == "192.0.2.10"
    assert [item["kind"] for item in desktop.events()] == ["pull", "imported", "imported"]
    assert receive(desktop, payload)["skipped"] == 2
    for ident in retried["ids"]:
        assert len(desktop.events(ident)) == 1


def test_old_conflicting_retry_keeps_current_score_review_and_original_archive(ledgers, tmp_path):
    phone, desktop = ledgers
    with phone.transaction():
        recorded = phone.insert(new_game(moves=["g1f3"], notes="Original note"))
    stale = snapshot(phone, tmp_path / "stale.sqlite3")
    with phone.transaction():
        recorded.update(moves=["g1f3", "d7d5"], result="0-1", notes="Final note")
        phone.save(recorded)
    current = snapshot(phone, tmp_path / "current.sqlite3")
    saved = receive(desktop, current)
    (ident,) = saved["ids"]
    with desktop.transaction():
        review = desktop.get(ident)
        review["annotations"] = {"1": {"text": "Local review", "starred": True}}
        desktop.save(review)
        desktop.put_analysis(ident, {"engine": "Fixture", "positions": []})
    review = desktop.get(ident)
    (original_receipt,) = desktop.events(ident)

    retry = receive(desktop, stale)
    assert retry["imported"] == retry["skipped"] == 0 and retry["conflicts"] == 1
    assert retry["differences"] == [
        {"id": ident, "categories": ["moves", "result", "notes and bookmarks"]}
    ]
    assert desktop.get(ident) == review
    assert desktop.analysis(ident)["engine"] == "Fixture"
    assert desktop.events(ident) == [original_receipt]
    assert archive(desktop, saved).read_bytes() == current
    assert archive(desktop, retry).read_bytes() == stale
    assert "Local review" not in str(retry)
