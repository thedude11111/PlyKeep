"""Synthetic event blocks only. Each write goes to a new disposable SQLite file."""

import hashlib
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

from dgtledger.library import edit_game, import_pgn
from dgtledger.notation import MAX_GAMES, MAX_PGN_BYTES, MAX_PLIES, parse_pgn
from dgtledger.partial import import_valid, preview_pgn
from dgtledger.runtime import Runtime
from dgtledger.store import Store

FIRST = (
    '\ufeff% Broadcast\r\n[Event "Café"]\r\n[White "Zoë"]\r\n[Black "نديم"]\r\n\r\n'
    '1.e4 {[%clk 0:04:59] (1... c5)\r\n[Event "Comment only"]\r\n} e5 *\r\n\r\n'
)
BAD = '[Event "Illegal"]\n[Result "1/2-1/2"]\n\n1. e4 Ke5+ 1/2-1/2\n\n'
LAST = '[Event "Final"]\n\n1. c4 *\n\n'
MIXED = FIRST + BAD + LAST
EPGN = '[ePGN "0.1;DGT LiveChess/2.2.7"]\n'


@pytest.fixture
def ledger(tmp_path):
    with closing(Store(tmp_path / "review.sqlite3")) as store:
        yield store


def test_only_after_explicit_review_and_same_source(ledger):
    before = ledger.counts()
    with pytest.raises(ValueError, match="Game 2"):
        import_pgn(ledger, MIXED)
    report = preview_pgn(MIXED)
    assert report["digest"] == hashlib.sha256(MIXED.encode("utf-8")).hexdigest()
    assert report["valid"] == [1, 3] and report["total"] == 3
    (bad,) = report["rejected"]
    assert (bad["index"], bad["line"]) == (2, 10)
    assert "Ke5" in bad["error"] and "Game 1," not in bad["error"]
    changed = MIXED.replace("Ke5+", "e5")
    for text, digest in [
        (changed, report["digest"]),
        (MIXED.lstrip("\ufeff"), report["digest"]),
        (MIXED.replace("\r\n", "\n"), report["digest"]),
        (MIXED, None),
        (MIXED, ""),
    ]:
        with pytest.raises(ValueError, match="changed"):
            import_valid(ledger, text, digest)
    assert ledger.counts() == before
    saved = import_valid(ledger, MIXED, report["digest"])
    assert saved["imported"] == 2 and not saved["skipped"]
    assert saved["rejected"] == report["rejected"]
    one, three = saved["ids"]
    assert ledger.get(one)["original"] == FIRST and ledger.get(three)["original"] == LAST
    assert ledger.get(one)["black"] == "نديم" and ledger.get(three)["moves"] == ["c2c4"]
    # Do not renumber after skipping the second game.
    assert ledger.find_origin(f"pgn:{report['digest']}:2")["id"] == three
    assert ledger.find_origin(f"pgn:{report['digest']}:1") is None
    edit_game(Runtime(ledger), three, 0, {"notes": "Edited after import"})
    before = ledger.counts()
    assert import_valid(ledger, MIXED, report["digest"]) == {**saved, "skipped": 2, "imported": 0}
    assert ledger.get(three)["notes"] == "Edited after import" and ledger.counts() == before


@pytest.mark.parametrize("strict_first", [True, False])
def test_same_file_identity_as_strict_import_and_distinct_occurrences(ledger, strict_first):
    text = FIRST + LAST + LAST
    report = preview_pgn(text)
    assert report["valid"] == [1, 2, 3] and not report["rejected"]
    if strict_first:
        first = import_pgn(ledger, text)
        second = import_valid(ledger, text, report["digest"])
    else:
        first = import_valid(ledger, text, report["digest"])
        second = import_pgn(ledger, text)
    assert first["ids"] == second["ids"] and len(set(first["ids"])) == 3
    assert first["imported"] == second["skipped"] == 3 and not second["imported"]
    assert [ledger.get(i)["original"] for i in first["ids"]] == [FIRST, LAST, LAST]


@pytest.mark.parametrize("newline", ["\n", "\r", "\r\n"])
def test_comment_lookalikes_ignored_and_line_numbers_preserved(newline):
    # Neither line comments nor strings in a tag can start a new game.
    prefix = (
        '% [Event "Ignore this"]\n; [Event "Ignore this too"]\n'
        '[Event "Contains \\"[Event example]\\""]\n\n'
        '1.e4 (; )\n { * [Event "Unrelated"] } 1.d4) e5 *\n'
    )
    text = (prefix + LAST + BAD).replace("\n", newline)
    review = preview_pgn(text)
    assert review["valid"] == [2]
    assert [(entry["index"], entry["line"]) for entry in review["rejected"]] == [(1, 3), (3, 11)]
    assert "variation" in review["rejected"][0]["error"]


@pytest.mark.parametrize("repeat,version", [(True, "2.2.6"), (False, "2.2.7"), (True, "2.1")])
def test_livechess_preamble_once_or_before_every_game(ledger, repeat, version):
    # Public 2.2.6 exports repeat the prefix, and a 2.2.7 export includes it once.
    header = EPGN.replace("2.2.7", version)
    first = "\ufeff" + header + LAST
    prefix = header if repeat else ""
    last = prefix + LAST
    text = first + prefix + BAD + last
    review = preview_pgn(text)
    assert review["total"] == 3 and review["valid"] == [1, 3]
    assert review["rejected"][0]["line"] == (7 if repeat else 6)
    one, three = import_valid(ledger, text, review["digest"])["ids"]
    assert ledger.get(one)["original"] == first and ledger.get(three)["original"] == last
    # Check the same boundaries as strict import when every game is legal.
    complete = first + last + last
    expected = [record["original"] for record in parse_pgn(complete)]
    ids = import_valid(ledger, complete, preview_pgn(complete)["digest"])["ids"]
    assert [ledger.get(i)["original"] for i in ids] == expected


@pytest.mark.parametrize(
    "invalid",
    [
        "",
        LAST,
        "1.e4 *\n" + LAST + LAST,
        "junk\n" + LAST + LAST,
        '[Site "No opening Event"]\n' + LAST + LAST,
        '[Event "Joined"] [Round "1"]\n1.e4 *\n' + LAST,
        LAST.rstrip() + " " + LAST,
        LAST + "1.e4 *\n" + LAST,
        LAST + LAST + "junk",
        LAST + LAST + "(1.d4)",
        LAST + '[Event "Missing result"]\n1.e4\n' + LAST,
        LAST + '[Event "Bad header]\n\n1.e4 *\n' + LAST,
        LAST + '[Event "Repeated"]\n' + LAST,
        LAST + '[Event "Truncated"]\n\n1.e4 { *\n' + LAST,
        LAST + '[Event "Still nested"]\n\n1.e4 (1.d4 *\n' + LAST + ") e5 *",
        LAST + '[Event "Broken variation"]\n\n1.e4 ) e5 *\n' + LAST,
        LAST + '[Event "Duplicate result"]\n\n1.e4 * *\n' + LAST,
        LAST + '[Event "Open tail"]\n\n1. e4 e5',
        EPGN + EPGN + LAST + LAST,
        EPGN + LAST + LAST + EPGN,
        LAST + EPGN + '[Site "Prose"]\n' + LAST,
        '[ePGN "Unknown source"]\n' + LAST + LAST,
        '[ePGN "0.1;DGT LiveChess/2.2.7"] ' + LAST + LAST,
        LAST + LAST + "\x00",
        LAST.lstrip() + LAST + "\u2028",
    ],
)
def test_ambiguous_inputs_never_write(ledger, invalid):
    with pytest.raises(ValueError):
        preview_pgn(invalid)
    with pytest.raises(ValueError):
        import_valid(ledger, invalid, hashlib.sha256(invalid.encode()).hexdigest())
    assert not ledger.listing() and not ledger.events()


def test_no_valid_games_and_untrusted_preview_edits(ledger):
    text = BAD + BAD
    report = preview_pgn(text)
    assert report["valid"] == [] and len(report["rejected"]) == 2
    report["valid"].append(1)
    report["rejected"].clear()
    with pytest.raises(ValueError, match="No valid"):
        import_valid(ledger, text, report["digest"])
    assert not ledger.listing()


def test_limits_apply_before_skipping_bad_scores():
    with pytest.raises(ValueError, match="256"):
        preview_pgn(BAD * (MAX_GAMES + 1))
    assert len(preview_pgn(LAST * MAX_GAMES)["valid"]) == MAX_GAMES
    oversized = LAST + LAST + ";" + ("é" * (MAX_PGN_BYTES // 2))
    assert len(oversized) < MAX_PGN_BYTES
    with pytest.raises(ValueError, match="2 MiB"):
        preview_pgn(oversized)
    excessive = BAD.replace("Ke5+", "Ke5+ " * MAX_PLIES)
    with pytest.raises(ValueError, match="Too many"):
        preview_pgn(excessive + LAST)
    many = BAD.replace("Ke5+", "Ke5+ " * 2000)
    with pytest.raises(ValueError, match="Too many"):
        preview_pgn(many * 13 + LAST)


def test_insertion_failure_rolls_back_all_scores_and_events(ledger):
    ledger.db.execute(
        "CREATE TRIGGER abort_second BEFORE INSERT ON events WHEN NEW.game_id=2 "
        "BEGIN SELECT RAISE(ABORT, 'synthetic fault'); END"
    )
    report = preview_pgn(MIXED)
    with pytest.raises(sqlite3.IntegrityError, match="synthetic fault"):
        import_valid(ledger, MIXED, report["digest"])
    assert not ledger.listing() and not ledger.events()


def test_simultaneous_confirmation_deduplicates(ledger):
    report = preview_pgn(MIXED)
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(import_valid, ledger, MIXED, report["digest"]) for _ in range(2)]
        a, b = (job.result() for job in jobs)
    assert sorted([a["imported"], b["imported"]]) == [0, 2]
    assert a["ids"] == b["ids"] and len(ledger.events()) == 2
    assert all(parse_pgn(ledger.get(i)["original"]) for i in a["ids"])
