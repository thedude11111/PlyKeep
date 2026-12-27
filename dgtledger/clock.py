"""Read physical display times from a DGT 0x8d (BWTIME) payload.

DGT 72002 e-Board protocol P1.0, sections 21.3.1–3, pp. 83–84
https://github.com/sakya/corechess/blob/53236ba5df3f05572b7c59ab4282169ec6631ac7/Documentation/72002%20e-Board%20protocol%20description_P1.0.pdf#page=83
"""


def _seconds(hours: int, minutes: int, seconds: int) -> int | None:
    # Only the low nibble of the hour carries time. Bits 4–6 are clock flags.
    hours &= 0x0F
    mt, mu = divmod(minutes, 16)
    st, su = divmod(seconds, 16)
    # Invalid BCD includes the 0xA units nibble used for clock acknowledgements.
    if hours > 9 or mt > 5 or st > 5 or mu > 9 or su > 9:
        return None
    return hours * 3600 + (mt * 10 + mu) * 60 + st * 10 + su


def read_clock(payload: bytes) -> dict | None:
    """Return times in seconds, or None for an ack, absent clock or invalid sample.

    A true lever means the right side is raised. Active is the side indicated by
    the clock, even if paused. Neither field identifies a player colour or proves
    a chess move happened.
    """
    if len(payload) != 7 or not any(payload) or any(byte & 0x80 for byte in payload):
        return None
    status = payload[6]
    if status & 0x60:  # Disconnected or reserved bit set.
        return None
    right = _seconds(*payload[:3])
    left = _seconds(*payload[3:6])
    if right is None or left is None:
        return None
    return {
        "left": left,
        "right": right,
        "status": status,
        "running": bool(status & 1),
        "lever": bool(status & 2),
        "active": {0x08: "left", 0x10: "right"}.get(status & 0x18),
    }
