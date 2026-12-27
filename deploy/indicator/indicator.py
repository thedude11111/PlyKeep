"""Optional, unprivileged Zero 2 W lamp. Read the local recorder without touching USB."""

import http.client
import json
import os
import signal
import time
from contextlib import ExitStack, closing
from threading import Event

START = "rnbqkbnrpppppppp................................PPPPPPPPRNBQKBNR"
PINS = {"red": 26, "green": 20, "blue": 21}  # BCM numbers. Black is GND.
PERIOD = 2.0
MAX_AGE = 5.0  # Normal refresh at rest is every three seconds.
AGE_ROUNDING = 0.05  # The recorder reports dump_age to the nearest tenth of a second.
SHORT, GAP, LONG = 0.12, 0.28, 0.48


def read_state(port=8765):
    """Use one direct, bounded loopback request. Never redirect, log names or cache a success."""
    started = time.monotonic()
    try:
        with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=1)) as connection:
            connection.request("GET", "/api/state", headers={"Connection": "close"})
            with connection.getresponse() as response:
                if (
                    response.status != 200
                    or response.headers.get_content_type() != "application/json"
                ):
                    return None
                data = response.read(16385)
        if len(data) <= 16384 and time.monotonic() - started <= 1:
            return json.loads(data)
    except (OSError, ValueError, RecursionError, http.client.HTTPException):
        pass
    return None


class Indicator:
    def __init__(self):
        self.latest = None
        self.last_dump = 0

    def colour(self, state, now, latency=0.0):
        """Healthy pulses require recent sensor traffic and a matching committed layout."""
        try:
            age = state["dump_age"]
            chunks = state["counts"]["chunks"]
            session = state["session"]
            cells = state["cells"]
            if (
                state["link"] != "connected"
                or state["fixed"] is not True
                or state["device"] is not True
                or type(state["confirmed_layout"]) is not bool
                or state["error"] is not None
                or state["issue"] is not None
                or type(state["draft"]) is not int
                or state["draft"] != 0
                or state["draft_key"] is not None
                or type(state["free_mb"]) is not int
                or state["free_mb"] < 256
                or type(age) not in (int, float)
                or not 0 <= age <= MAX_AGE
                or type(chunks) is not int
                or chunks < 1
                or not isinstance(session, str)
                or not session.strip()
                or not isinstance(cells, str)
                or len(cells) != 64
                or not set(cells) <= set(".KQRBNPkqrbnp")
            ):
                return "red"
            # Even an unchanged response claiming a young dump must expire.
            if self.latest and self.latest[0] == session and chunks < self.latest[1]:
                return "red"
            if self.latest != (session, chunks):
                self.latest = (session, chunks)
                self.last_dump = now - age
            phase = state["phase"]
            # Leave enough freshness for the whole pattern, including the second flash.
            duration = 2 * SHORT + GAP if phase == "recording" else SHORT
            if max(now - self.last_dump, age) + latency + duration + AGE_ROUNDING > MAX_AGE:
                return "red"
            game = state["game_id"]
            # Field updates can reconstruct a match before a full dump confirms it.
            if (
                phase in ("setup", "result")
                or not state["confirmed_layout"]
                or cells != state["expected"]
            ):
                return None
            if phase == "ready" and cells == START and game is None and state["blocked"] is False:
                return "green"
            if (
                phase == "recording"
                and type(game) is int
                and game > 0
                and state["blocked"] is True
                and cells.count("K") == cells.count("k") == 1
            ):
                return "blue"
        except (KeyError, TypeError):
            pass
        return "red"


def pulse(leds, colour, stop):
    """Each pulse ends before the next poll. Never leave an autonomous blink running."""
    if not colour or stop.is_set():
        return
    led = leds[colour]
    for i in range(2 if colour == "blue" else 1):
        if i and stop.wait(GAP):
            return
        try:
            led.on()
            if stop.wait(LONG if colour == "red" else SHORT):
                return
        finally:
            led.off()


def run(factory, stop):
    from gpiozero import LED

    if factory.board_info.model != "Zero2W":
        raise SystemExit("This indicator wiring is for the Raspberry Pi Zero 2 W.")
    indicator = Indicator()
    with ExitStack() as stack:
        leds = {
            name: stack.enter_context(LED(pin, initial_value=False, pin_factory=factory))
            for name, pin in PINS.items()
        }
        while not stop.is_set():
            started = time.monotonic()
            state = read_state()
            colour = indicator.colour(state, started, time.monotonic() - started)
            pulse(leds, colour, stop)
            stop.wait(max(0, PERIOD - (time.monotonic() - started)))


def main():
    if os.geteuid() == 0:
        raise SystemExit("Run the unprivileged indicator service.")
    # The service's private working directory holds lgpio's notification pipes.
    from gpiozero.pins.lgpio import LGPIOFactory

    stop = Event()
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda *_: stop.set())
    with LGPIOFactory(chip=0) as factory:
        run(factory, stop)


if __name__ == "__main__":
    main()
