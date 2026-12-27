"""Run with python3 -B -m unittest discover -s deploy/indicator. No hardware required."""

import json
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Event, Thread
from unittest.mock import patch

import indicator as lamp

try:
    from gpiozero.pins.mock import MockFactory
except ModuleNotFoundError as exc:
    if exc.name != "gpiozero":
        raise
    MockFactory = None

READY = {
    "phase": "ready",
    "link": "connected",
    "fixed": True,
    "device": True,
    "error": None,
    "issue": None,
    "draft": 0,
    "draft_key": None,
    "free_mb": 500,
    "dump_age": 0.2,
    "counts": {"chunks": 1},
    "session": "test",
    "cells": lamp.START,
    "confirmed_layout": True,
    "expected": lamp.START,
    "game_id": None,
    "blocked": False,
}
LIVE = dict(READY, phase="recording", game_id=1, blocked=True, counts={"chunks": 2})


class IndicatorTests(unittest.TestCase):
    def test_motion_and_staleness(self):
        light = lamp.Indicator()
        self.assertEqual(light.colour(READY, 1), "green")
        self.assertIsNone(light.colour(dict(READY, confirmed_layout=False), 1.5))
        self.assertIsNone(light.colour(dict(READY, cells="." * 64), 2))
        self.assertEqual(light.colour(LIVE, 3), "blue")
        self.assertIsNone(light.colour(dict(LIVE, confirmed_layout=False), 4))
        self.assertEqual(light.colour(LIVE, 7), "blue")
        self.assertEqual(light.colour(LIVE, 8), "red")  # Frozen copy, nominally young dump.
        fresh = dict(LIVE, counts={"chunks": 3})
        self.assertEqual(light.colour(fresh, 9), "blue")
        self.assertEqual(light.colour(LIVE, 9.5), "red")  # Cannot rewind the same session.
        self.assertIsNone(light.colour(dict(fresh, phase="result"), 10))
        self.assertIsNone(light.colour(dict(fresh, phase="setup"), 11))
        self.assertEqual(light.colour(dict(LIVE, session="new"), 12), "blue")
        self.assertEqual(light.colour(dict(LIVE, session="new", dump_age=4.6), 13), "red")
        self.assertEqual(light.colour(dict(LIVE, dump_age=4.4), 14, latency=0.7), "red")
        # The server rounds to 0.1 s. Both nominally valid pulses could outlast 5 s.
        for state, age in ((READY, 4.8), (LIVE, 4.4)):
            self.assertEqual(
                lamp.Indicator().colour(dict(state, dump_age=age), 15, latency=0.06), "red"
            )

    def test_bad_or_missing_data_never_means_success(self):
        light = lamp.Indicator()
        for state in (READY, LIVE):
            for key in state:
                partial = state.copy()
                del partial[key]
                self.assertNotIn(light.colour(partial, 0), ("green", "blue"), key)
            for error in (
                {"link": "disconnected"},
                {"issue": {}},
                {"phase": "failed"},
                {"device": False},
                {"error": "storage"},
                {"draft": 1},
                {"draft": False},
                {"draft_key": "unverified"},
                {"session": "  "},
                {"free_mb": 255},
                {"counts": {}},
                {"dump_age": 5.1},
                {"dump_age": -1},
                {"dump_age": float("nan")},
                {"fixed": False},
                {"confirmed_layout": 1},
                {"confirmed_layout": None},
                {"counts": {"chunks": 0}},
                {"blocked": not state["blocked"]},
            ):
                self.assertEqual(light.colour(state | error, 0), "red", error)
        for bad in [None, {}, [], "bad"]:
            self.assertEqual(light.colour(bad, 0), "red")

    def test_local_reader(self):
        seen = []

        class Reply(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.path)
                self.send_response(self.server.status)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(self.server.body)

            def log_message(self, *_):
                pass

        with HTTPServer(("127.0.0.1", 0), Reply) as server:
            for status, payload, expected in (
                (200, json.dumps(READY).encode(), READY),
                (302, b"{}", None),
                (200, b"invalid", None),
                (200, b" " * 16385 + b"{}", None),
            ):
                server.status, server.body = status, payload
                worker = Thread(target=server.handle_request, daemon=True)
                worker.start()
                self.assertEqual(lamp.read_state(server.server_port), expected)
                worker.join(2)
                self.assertFalse(worker.is_alive())
        self.assertEqual(seen, ["/api/state"] * 4)


@unittest.skipIf(MockFactory is None, "Install python3-gpiozero to run the mock pin checks")
class MockPinTests(unittest.TestCase):
    def test_real_gpiozero_classes_on_mock_zero_2_w(self):
        with MockFactory(revision="902120") as factory:
            pins = [factory.pin(n) for n in (26, 20, 21)]
            self.assertEqual([pin.info.number for pin in pins], [37, 38, 40])
            stop = Event()
            pulses = []
            replies = iter([READY, LIVE, dict(LIVE, draft=1), None])

            def read():
                self.assertFalse(any(pin.state for pin in pins))
                state = next(replies)
                if state is None:
                    stop.set()
                return state

            def wait(seconds):
                for pin in pins:
                    if pin.state:
                        pulses.append((pin.info.number, seconds))
                return stop.is_set()

            with patch.object(lamp, "read_state", read), patch.object(stop, "wait", wait):
                lamp.run(factory, stop)

            self.assertEqual(pulses, [(38, 0.12), (40, 0.12), (40, 0.12), (37, 0.48)])
            self.assertFalse(any(pin.state for pin in pins))

    def test_stop_mid_pulse_goes_dark(self):
        with MockFactory(revision="902120") as factory:
            stop = Event()
            pin = factory.pin(21)

            def halt(_):
                if pin.state:
                    stop.set()
                return stop.is_set()

            with (
                patch.object(lamp, "read_state", return_value=LIVE),
                patch.object(stop, "wait", halt),
            ):
                lamp.run(factory, stop)
            self.assertFalse(pin.state)
            self.assertEqual(sum(bool(s.state) for s in pin.states), 1)

    def test_other_pi_fails_before_claiming_pins(self):
        with MockFactory(revision="a02082") as factory:
            with self.assertRaises(SystemExit):
                lamp.run(factory, Event())
            self.assertFalse(factory.pins)
