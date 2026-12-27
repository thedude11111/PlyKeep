"""Personal notes on positions, indexed from the game's starting position."""

import re

from .store import Store

MAX_NOTE_CHARS = 2048
# Leave space in a 2 MiB reimport for moves, tags, engine comments and game notes.
MAX_TOTAL_NOTE_BYTES = 1024 * 1024
_INVALID = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff]")


def _check_note(text: str, starred: bool) -> None:
    if not isinstance(text, str) or type(starred) is not bool:
        raise ValueError("Expected note text and a bookmark flag.")
    if len(text) > MAX_NOTE_CHARS:
        raise ValueError(f"Limit each position note to {MAX_NOTE_CHARS} characters.")
    if _INVALID.search(text):
        raise ValueError("Remove invalid characters from the note.")


def _entries(game: dict) -> dict:
    if game.get("live") or game.get("draft") or not game.get("moves"):
        raise ValueError("Choose a finished, confirmed score to add notes.")
    entries = game.get("annotations", {})
    if not isinstance(entries, dict) or len(entries) > len(game["moves"]) + 1:
        raise ValueError("Expected at most one note per position.")
    return entries


def validate_notes(game: dict) -> None:
    """Check optional annotations before saving, importing or exporting a game."""
    if "annotations" not in game:
        return
    entries = _entries(game)
    if not entries.keys() <= {str(ply) for ply in range(len(game["moves"]) + 1)}:
        raise ValueError("A note refers to an unknown position.")
    size = 0
    for entry in entries.values():
        if not isinstance(entry, dict) or entry.keys() != {"text", "starred"}:
            raise ValueError("Invalid position note.")
        text, starred = entry["text"], entry["starred"]
        _check_note(text, starred)
        if not text.strip() and not starred:
            raise ValueError("Empty position notes need a bookmark.")
        size += len(text.encode("utf-8"))
        if size > MAX_TOTAL_NOTE_BYTES:
            raise ValueError("Limit position notes to 1 MiB per game.")


def save_note(store: Store, game_id: int, revision: int, ply: int, text: str, starred: bool) -> int:
    """Update one position. Clearing both the note and the bookmark removes it."""
    _check_note(text, starred)
    text = text.strip()
    with store.transaction():
        game = store.get(game_id)
        if type(revision) is not int or revision != game["revision"]:
            raise ValueError("Game changed. Reopen the score to edit the latest version.")
        entries = _entries(game)
        if type(ply) is not int or not 0 <= ply <= len(game["moves"]):
            raise ValueError("Choose a position in this game.")
        key = str(ply)
        previous = entries.get(key)
        current = {"text": text, "starred": starred} if text or starred else None
        if previous == current:
            return revision
        if current is not None:
            entries[key] = current
            game["annotations"] = entries
        else:
            entries.pop(key)
            if not entries:
                del game["annotations"]
        validate_notes(game)
        store.save(game)
        store.event("note", game_id, ply=ply, previous=previous)
    return game["revision"]
