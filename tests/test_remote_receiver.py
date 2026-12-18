"""Checks that the scoreboard survives a corrupted ESP-NOW receive buffer."""
import types
import unittest
from unittest import mock

from tests import test_switch_sides  # noqa: F401  (installs the fake CircuitPython modules)
from tt_scoreboard import app
from tt_scoreboard.remote_link import LOST, PRESSED, RELEASED, encode

TIMEOUT_MS = 500
SESSION = 7


class _Radio:
    """Stands in for espnow: one receiver at a time, and a corrupted one stays so."""

    def __init__(self):
        self.opened = 0
        self.active = None

    def open(self):
        if self.active is not None:
            raise RuntimeError("Already running")
        self.opened += 1
        self.active = _Receiver(self)
        return self.active


class _Receiver:

    def __init__(self, radio):
        self._radio = radio
        self.messages = []
        self.corrupted = False

    def read(self):
        if self.messages:
            return types.SimpleNamespace(msg=self.messages.pop(0))
        if self.corrupted:
            raise ValueError("Invalid buffer")
        return None

    def deinit(self):
        self._radio.active = None


class RemoteReceiverTest(unittest.TestCase):

    def setUp(self):
        self.radio = _Radio()
        wifi = types.SimpleNamespace(radio=types.SimpleNamespace(enabled=False))
        espnow = types.SimpleNamespace(ESPNow=self.radio.open)
        for name, fake in (("wifi", wifi), ("espnow", espnow)):
            patcher = mock.patch.object(app, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch("builtins.print")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.receiver = app.RemoteReceiver(TIMEOUT_MS)

    def send(self, side, counter, pressed, battery=None):
        self.radio.active.messages.append(encode(side, SESSION, counter, pressed, battery))

    def corrupt(self):
        self.radio.active.corrupted = True

    def test_normal_reads_keep_the_same_receiver(self):
        self.send(1, 0, False)
        self.send(1, 1, True)
        self.assertEqual(self.receiver.poll(0), [(1, PRESSED)])
        self.assertEqual(self.radio.opened, 1)

    def test_corrupted_buffer_reopens_the_receiver(self):
        self.corrupt()
        self.assertEqual(self.receiver.poll(0), [])
        self.assertEqual(self.radio.opened, 2)
        self.send(2, 0, False)
        self.send(2, 1, True)
        self.assertEqual(self.receiver.poll(10), [(2, PRESSED)])
        self.assertEqual(self.radio.opened, 2)

    def test_messages_read_before_the_error_still_count(self):
        self.send(1, 0, False)
        self.send(1, 1, True)
        self.corrupt()
        self.assertEqual(self.receiver.poll(0), [(1, PRESSED)])

    def test_press_lost_with_the_buffer_is_recovered_from_a_repeat(self):
        self.send(1, 0, False, battery=80)
        self.receiver.poll(0)
        self.corrupt()  # The first packet of the press is lost here.
        self.receiver.poll(100)
        self.assertEqual(self.receiver.battery(1), 80)
        self.send(1, 1, True)
        self.assertEqual(self.receiver.poll(120), [(1, PRESSED)])
        self.send(1, 1, True)
        self.assertEqual(self.receiver.poll(140), [])  # Counted only once.
        self.send(1, 2, False)
        self.assertEqual(self.receiver.poll(200), [(1, RELEASED)])

    def test_timeouts_are_still_checked_when_the_buffer_is_corrupted(self):
        self.send(1, 0, False)
        self.send(1, 1, True)
        self.receiver.poll(0)
        self.corrupt()
        self.assertEqual(self.receiver.poll(TIMEOUT_MS + 1), [(1, LOST)])


if __name__ == "__main__":
    unittest.main()
