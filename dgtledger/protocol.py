"""Decode the single-board USB stream without I/O, timing or orientation policy.

Wire reference: DGT's low-level e-Board header, framing, field indices, piece
codes and response sizes (lines 458–718), mirrored at
https://github.com/jromang/picochess/blob/87d792edc547a59f88e5f7551fe25e016471efcb/test/dgtbrd-ruud.h#L458-L718
"""

from dataclasses import dataclass
from typing import Literal

Kind = Literal["dump", "field", "clock", "version", "unknown", "invalid"]
_MESSAGES: dict[int, tuple[Kind, int]] = {
    0x86: ("dump", 67),
    0x8D: ("clock", 10),  # Includes clock acknowledgments.
    0x8E: ("field", 5),
    0x93: ("version", 5),
}
# Limit unrequested traffic. EEPROM transfers require a separate decoder.
_MAX_SIZE = 512
_PIECES = ".PRNBKQprnbkq"


@dataclass(frozen=True, slots=True)
class Frame:
    """A framed response. A damaged fragment has only raw bytes and an error."""

    raw: bytes
    kind: Kind
    payload: bytes
    error: str | None = None


class Decoder:
    """Incremental framing for one connection. Validate piece data separately.

    The high bit occurs only at message boundaries, so a new header always
    takes precedence over a corrupt length. Partial frames survive short reads.
    """

    def __init__(self) -> None:
        self._buffer = bytearray()
        self._size = 0

    @property
    def incomplete(self) -> bool:
        """A message has started but its remaining bytes are still outstanding."""
        return bool(self._buffer)

    def _take(self, error: str | None = None) -> Frame:
        raw = bytes(self._buffer)
        self._buffer.clear()
        self._size = 0
        if error:
            return Frame(raw, "invalid", b"", error)
        kind, _ = _MESSAGES.get(raw[0], ("unknown", 0))
        return Frame(raw, kind, raw[3:])

    def _check_header(self) -> str | None:
        msg, high, low = self._buffer
        self._size = (high << 7) | low  # Total, including this header.
        if not 3 <= self._size <= _MAX_SIZE:
            return f"Unsupported message size {self._size}"
        if msg in _MESSAGES:
            name, expected = _MESSAGES[msg]
            if self._size != expected:
                return f"Expected {expected} bytes for {name}, got {self._size}"
        return None

    def feed(self, chunk: bytes) -> list[Frame]:
        """Consume one read. Concatenated raw outputs plus the pending tail are lossless."""
        frames: list[Frame] = []
        noise = bytearray()

        def flush_noise() -> None:
            if noise:
                frames.append(Frame(bytes(noise), "invalid", b"", "Unframed bytes"))
                noise.clear()

        for byte in chunk:
            if byte & 0x80:
                flush_noise()
                if self._buffer:
                    frames.append(self._take("New message before end of frame"))
            elif not self._buffer:
                noise.append(byte)
                if len(noise) == _MAX_SIZE:
                    flush_noise()
                continue

            self._buffer.append(byte)
            if len(self._buffer) == 3 and (error := self._check_header()):
                frames.append(self._take(error))
                continue
            if len(self._buffer) == self._size:
                frames.append(self._take())

        flush_noise()
        return frames

    def finish(self) -> list[Frame]:
        """Report any unfinished frame at disconnect. Never join two connections."""
        return [self._take("Connection ended mid-frame")] if self._buffer else []


def _symbol(code: int) -> str:
    if code >= len(_PIECES):
        # 0x0d through 0x0f are special game-result markers. Neither these nor
        # unrecognised sensor values should turn into empty squares.
        raise ValueError(f"Unsupported DGT piece code 0x{code:02x}")
    return _PIECES[code]


def dump_to_cells(payload: bytes) -> str:
    """Return all 64 squares in sensor order (a8 to h1 for the normal orientation)."""
    if len(payload) != 64:
        raise ValueError("A DGT board dump requires 64 squares")
    return "".join(_symbol(code) for code in payload)


def update_cells(cells: str, payload: bytes) -> str:
    """Apply one replacement or lift to a previously validated board snapshot."""
    if len(cells) != 64 or not set(cells).issubset(_PIECES):
        raise ValueError("A field update requires a valid 64-square snapshot")
    if len(payload) != 2 or payload[0] >= 64:
        raise ValueError("A field update requires a square from 0 to 63 and a piece code")
    index, code = payload
    return cells[:index] + _symbol(code) + cells[index + 1 :]
