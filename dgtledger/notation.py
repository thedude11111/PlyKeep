"""Strict mainline PGN interchange for local games and LiveChess exports.

python-chess intentionally skips unrecognised tokens when reading PGN. For an
archive, consume every token and let chess.Board resolve SAN and legality.
Original text retains supplemental tags, clock comments and annotations.
See https://python-chess.readthedocs.io/en/v1.11.2/pgn.html#parsing and PGN
sections 7-8 at https://www.saremba.de/chessgml/standards/pgn/pgn-complete.htm
"""

from __future__ import annotations

import datetime as dt
import re

import chess
import chess.engine
import chess.pgn

from .notes import validate_notes

MAX_PGN_BYTES = 2 * 1024 * 1024
MAX_GAMES = 256
MAX_PLIES = 2_048
MAX_TOTAL_PLIES = 25_000

_RESULTS = {"1-0", "0-1", "1/2-1/2", "*"}
_TAGS = ("Event", "Site", "Round", "White", "Black")
_GAP_STATUS = "Sensor gap - verify moves"
_IMPORTED_GAP = "Imported PGN reports a sensor gap"
_GAP_FLAGS = ("Gap in sensor data", "Check opening after reconnect", _IMPORTED_GAP)
_CONTROLS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u2028\u2029]")
_GAP = re.compile(r"(?:[ \t\r\n]+|;[^\r\n]*|(?:^|(?<=[\r\n\ufeff]))%[^\r\n]*)*")
_HEADER = re.compile(
    r'\[[ \t]*([A-Za-z0-9_]{1,255})[ \t]+"((?:[^"\\\t\r\n]|\\["\\]){0,255})"[ \t]*\]'
)
# A nine-digit FEN counter can reach ten digits during play.
_TOKEN = re.compile(
    r"(?P<comment>\{[^{}]*\})|(?P<number>[0-9]{1,10}(?:\.[ \t\r\n]+\.{3}|\.{1,3}))"
    r"|(?P<nag>\$[0-9]{1,3}(?![0-9])|[!?]{1,2}(?![!?]))"
    r"|(?P<word>[^ \t\r\n{};()\[\]$!?*]{1,32}|\*)"
)


def _date(value: str) -> str:
    if not value or value == "?":
        return "????.??.??"
    value = value.replace("-", ".")
    if not re.fullmatch(r"([0-9]{4}|\?{4})\.([0-9]{2}|\?\?)\.([0-9]{2}|\?\?)", value):
        raise ValueError("Expected a PGN date such as 2026.12.26 or ????.??.??")
    year, month, day = value.split(".")
    dt.date(
        int(year.replace("????", "2000")),
        int(month.replace("??", "01")),
        int(day.replace("??", "01")),
    )
    return value


def _board(fen: str) -> chess.Board:
    # Board() also accepts partial FEN, variants and fullmove zero.
    if not re.fullmatch(
        r"[prnbqkPRNBQK1-8/]+ [wb] (?:-|(?=[KQkq])K?Q?k?q?) "
        r"(?:-|[a-h][36]) [0-9]{1,9} [1-9][0-9]{0,8}",
        fen,
    ):
        raise ValueError("Expected a six-field standard FEN")
    board = chess.Board(fen)
    if not board.is_valid():
        raise ValueError("Invalid starting position")
    return board


def _check_result(board: chess.Board, result: str) -> None:
    if result not in _RESULTS:
        raise ValueError("Invalid game result")
    if result != "*" and (outcome := board.outcome()) and outcome.result() != result:
        raise ValueError("Result disagrees with the final position")


def correction_move(board: chess.Board, token: str) -> chess.Move:
    """Validate a manually supplied move without accepting invented check marks."""
    if re.fullmatch(r"[a-h][1-8][a-h][1-8][nbrq]?", token):
        return board.parse_uci(token)
    return _san(board, token)


def _san(board: chess.Board, token: str, *, importing: bool = False) -> chess.Move:
    token = token.replace("0", "O") if token.startswith("0-0") else token
    if board.is_game_over():
        raise ValueError("Move after the game ended")
    move = board.parse_san(token)
    if not move:
        raise ValueError("Null moves cannot be archived")
    # Allow an omitted check indicator, but no invented capture, check or mate.
    canonical = board.san(move)
    if canonical in (token, token + "+", token + "#"):
        return move
    if importing and re.fullmatch(r"[NBRQ][a-h1-8]x?[a-h][1-8][+#]?", token):
        # LiveChess can include a redundant origin when the other piece is
        # pinned. parse_san must resolve the supplied origin first.
        # Strip one matching hint only for comparison with short canonical SAN.
        short = token[0] + token[2:]
        origin = chess.square_name(move.from_square)
        if token[1] in origin and canonical in (short, short + "+", short + "#"):
            return move
    raise ValueError(f"Expected standard algebraic notation at {token!r}")


class _Reader:
    def __init__(self, text: str):
        self.text = text
        self.offset = int(text.startswith("\ufeff"))
        self._skip()

    def _skip(self) -> None:
        self.offset = _GAP.match(self.text, self.offset).end()

    def _headers(self) -> dict[str, str]:
        tags = {}
        while match := _HEADER.match(self.text, self.offset):
            name, value = match.groups()
            if name in tags:
                raise ValueError(f"Duplicate {name} header")
            if len(tags) >= 256:
                raise ValueError("Oversized PGN header")
            tags[name] = re.sub(r'\\(["\\])', r"\1", value)
            self.offset = match.end()
            self._skip()
        if tags.get("Variant", "standard").casefold() not in ("standard", "chess", "normal"):
            raise ValueError("Only standard chess games can be imported")
        if "SetUp" in tags and tags["SetUp"] != ("1" if "FEN" in tags else "0"):
            raise ValueError("SetUp and FEN headers disagree")
        if "Result" in tags and tags["Result"] not in _RESULTS:
            raise ValueError("Invalid Result header")
        return tags

    def game(self, remaining: int) -> dict:
        tags = self._headers()
        date = _date(tags.get("Date", "?"))
        board = _board(tags.get("FEN", chess.STARTING_FEN))
        start_fen = board.fen(en_passant="fen")
        moves, notes = [], []
        numbered = False
        while match := _TOKEN.match(self.text, self.offset):
            token = match.group()
            if match.lastgroup == "comment":
                if not moves:
                    notes.append(re.sub(r"\[%[^\[\]]*\]", "", token[1:-1]).strip())
            elif match.lastgroup == "number":
                token = re.sub(r"\.[ \t\r\n]+\.\.\.$", "...", token)
                expected = (
                    f"{board.fullmove_number}." if board.turn else f"{board.fullmove_number}..."
                )
                if numbered or token != expected:
                    raise ValueError(f"Expected move number {expected}")
                numbered = True
            elif match.lastgroup == "nag":
                if not moves or numbered or (token.startswith("$") and int(token[1:]) > 255):
                    raise ValueError("Invalid move annotation")
            elif token in _RESULTS:
                if not moves or numbered:
                    raise ValueError("A game must have a move before the result")
                if tags.get("Result", token) != token:
                    raise ValueError("Result header and movetext disagree")
                if "PlyCount" in tags and tags["PlyCount"] != str(len(moves)):
                    raise ValueError("PlyCount header and movetext disagree")
                _check_result(board, token)
                self.offset = match.end()
                self._skip()
                record = {
                    **{key.lower(): tags.get(key, "?") for key in _TAGS},
                    "date": date,
                    "result": token,
                    "start_fen": start_fen,
                    "moves": moves,
                    "notes": " ".join(notes).strip(),
                }
                # An imported header is a report, never proof of a local USB event.
                if tags.get("DGTStatus") == _GAP_STATUS:
                    record["flags"] = [_IMPORTED_GAP]
                return record
            else:
                if len(moves) >= min(MAX_PLIES, remaining):
                    raise ValueError("Too many moves in this game or file")
                try:
                    move = _san(board, token, importing=True)
                except chess.IllegalMoveError as exc:
                    number = f"{board.fullmove_number}" + ("." if board.turn else "...")
                    raise ValueError(f"{number} {token} is illegal in this position.") from exc
                except chess.AmbiguousMoveError as exc:
                    raise ValueError(f"Move {token} needs a starting file or rank.") from exc
                moves.append(move.uci())
                board.push(move)
                numbered = False
            self.offset = match.end()
            self._skip()
        if self.offset == len(self.text):
            raise ValueError("Missing final result marker, use * for an unknown result")
        if self.text[self.offset] in "()":
            raise ValueError("Export the main line without variations before importing")
        raise ValueError("Malformed PGN or a game without a final result")


def parse_pgn(text: str) -> list[dict]:
    """Read the entire file or raise ValueError. No partial games are returned.

    Accept standard chess main lines, including headerless movetext, optional
    move numbers, comments and NAGs. Reject null moves, variations, empty games
    and missing or conflicting results. Concatenating 'original' preserves the
    source. Only opening comments are promoted to editable game notes.
    """
    if len(text) > MAX_PGN_BYTES or len(text.encode("utf-8")) > MAX_PGN_BYTES:
        raise ValueError("PGN file exceeds 2 MiB")
    if _CONTROLS.search(text):
        raise ValueError("PGN contains a control character")
    reader = _Reader(text)
    games = []
    start = 0
    remaining = MAX_TOTAL_PLIES
    while reader.offset < len(text):
        if len(games) >= MAX_GAMES:
            raise ValueError(f"Import at most {MAX_GAMES} games at once")
        try:
            game = reader.game(remaining)
        except ValueError as exc:
            line = text.count("\n", 0, reader.offset) + 1
            raise ValueError(f"Game {len(games) + 1}, line {line}: {exc}") from exc
        remaining -= len(game["moves"])
        game["original"] = text[start : reader.offset]
        games.append(game)
        start = reader.offset
    if not games:
        raise ValueError("No games in PGN")
    return games


def _clean(text: str) -> str:
    # Keep intentional spacing in names and notes, including Unicode spaces.
    return re.sub(r"[\t\r\n]+", " ", _CONTROLS.sub(" ", text)).strip()


def _escape(value: str) -> str:
    value = _clean(value or "?") or "?"
    if len(value) > 255:
        raise ValueError("Limit PGN header values to 255 characters")
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _comment(text: str) -> str:
    # User text must never end a PGN comment or supply an engine/clock directive.
    return _clean(text).replace("{", "(").replace("}", ")").replace("[%", "[ %")


def _position_note(node: chess.pgn.GameNode, entries: dict, ply: int) -> None:
    if entry := entries.get(str(ply)):
        marker = "Bookmarked. " if entry["starred"] else ""
        node.comment = (node.comment + " " + marker + _comment(entry["text"])).strip()


def _annotate(node: chess.pgn.GameNode, position: dict, ply: int) -> None:
    if position["ply"] != ply:
        raise ValueError("Analysis positions out of order")
    cp, mate = position.get("cp"), position.get("mate")
    if any(x is not None and type(x) is not int for x in (cp, mate, position.get("depth"))):
        raise ValueError("Analysis scores and depths must be integers")
    if cp is None and mate is None:
        return
    if cp is not None and mate is not None:
        raise ValueError("A score cannot be both centipawns and mate")
    if mate == 0:
        # python-chess 1.11.2 reads #0 but its set_eval() omits it.
        if not node.board().is_checkmate():
            raise ValueError("Mate in zero requires a checkmated board")
        depth = position.get("depth")
        suffix = f",{max(depth, 0)}" if depth is not None else ""
        node.comment = (node.comment + f" [%eval #0{suffix}]").strip()
        return
    score = chess.engine.Cp(cp) if cp is not None else chess.engine.Mate(mate)
    node.set_eval(chess.engine.PovScore(score, chess.WHITE), position.get("depth"))


def export_pgn(game: dict, analysis: dict | None = None) -> str:
    """Generate UTF-8-ready PGN with optional White-relative evaluations.

    Emit seven required tags, any sensor warning, canonical SAN and position notes.
    Engine suggestions stay in comments. Download the original source to
    preserve imported annotations.
    """
    validate_notes(game)
    entries = game.get("annotations", {})
    board = _board(game.get("start_fen", chess.STARTING_FEN))
    moves = game["moves"]
    if not moves:
        raise ValueError("Cannot export an empty game")
    pgn = chess.pgn.Game()
    # python-chess puts the seven required tags first. Insert supplemental
    # tags in ASCII order, ahead of FEN and SetUp from setup() (PGN 8.1.1).
    if analysis is not None:
        positions = analysis["positions"]
        if len(positions) != len(moves) + 1:
            raise ValueError("Analysis length disagrees with the game")
        pgn.headers["Annotator"] = _escape(analysis["engine"])
    # A legal score can omit a repetition during a disconnection. Keep a
    # portable warning without exporting arbitrary device or diagnostic text.
    if any(flag in _GAP_FLAGS for flag in game.get("flags", ())):
        pgn.headers["DGTStatus"] = _GAP_STATUS
    pgn.setup(board)
    if "FEN" in pgn.headers:
        # setup() otherwise omits en passant squares with no legal capture.
        pgn.headers["FEN"] = board.fen(en_passant="fen")
    for key in _TAGS:
        pgn.headers[key] = _escape(game.get(key.lower(), "?"))
    pgn.headers["Date"] = _date(game.get("date", "?"))
    pgn.headers["Result"] = game.get("result", "*")
    pgn.comment = _comment(game.get("notes") or "")
    _position_note(pgn, entries, 0)
    if analysis is not None:
        _annotate(pgn, positions[0], 0)
    node = pgn
    for ply, uci in enumerate(moves, 1):
        move = chess.Move.from_uci(uci)
        if board.is_game_over() or not board.is_legal(move):
            raise ValueError(f"Illegal UCI move at ply {ply}")
        node = node.add_variation(move)
        suggestion = None
        if analysis is not None:
            best = positions[ply - 1].get("best")
            if best and best != uci:
                alternative = chess.Move.from_uci(best)
                if not board.is_legal(alternative):
                    raise ValueError(f"Illegal engine suggestion at ply {ply}")
                suggestion = board.san(alternative)
        board.push(move)
        if suggestion:
            if not board.is_checkmate():
                node.comment = f"Engine preferred {suggestion}."
            elif suggestion.endswith("#"):
                node.comment = f"Another checkmate is {suggestion}."
        _position_note(node, entries, ply)
        if analysis is not None:
            _annotate(node, positions[ply], ply)
    _check_result(board, pgn.headers["Result"])
    return pgn.accept(chess.pgn.StringExporter(columns=79)) + "\n\n"
