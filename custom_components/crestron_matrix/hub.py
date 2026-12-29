"""TCP server speaking Crestron's XSIG (Intersystem Communications) protocol."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable
import logging

_LOGGER = logging.getLogger(__name__)

SEND_STATUS = b"\xfd"
NOT_CONNECTED = (
    "The RMC3 isn't connected to Home Assistant. Check that it is powered and on the network and that "
    "its program is running; it reconnects by itself."
)
ROUTE_CONFIRM_SECONDS = 2.0
# The matrix drops a CEC frame that follows another too closely, even on a different port
SAME_PORT_GAP = 0.2
OTHER_PORT_GAP = 0.4


def encode_digital(join: int, value: bool) -> bytes:
    i = join - 1
    return bytes((0x80 | (0 if value else 0x20) | i >> 7, i & 0x7F))


def encode_analog(join: int, value: int) -> bytes:
    i = join - 1
    return bytes((0xC0 | (value >> 14) << 4 | i >> 7, i & 0x7F, value >> 7 & 0x7F, value & 0x7F))


def encode_serial(join: int, data: bytes) -> bytes:
    if 0xFF in data or len(data) > 252:
        raise ValueError("serial data must be at most 252 bytes without 0xFF")
    i = join - 1
    return bytes((0xC8 | i >> 7, i & 0x7F)) + data + b"\xff"


class XsigDecoder:
    """Incremental decoder; returns ('d'|'a'|'s', join, value) tuples."""

    def __init__(self) -> None:
        self._buf = bytearray()

    def feed(self, data: bytes) -> list[tuple[str, int, bool | int | bytes]]:
        buf = self._buf
        buf += data
        out: list[tuple[str, int, bool | int | bytes]] = []
        while len(buf) >= 2:
            b0, b1 = buf[0], buf[1]
            if b1 & 0x80 or b0 & 0x80 == 0:
                del buf[0]  # command byte or lost framing: resynchronise
            elif b0 & 0xC0 == 0x80:
                out.append(("d", ((b0 & 0x1F) << 7 | b1) + 1, not b0 & 0x20))
                del buf[:2]
            elif b0 & 0xC8 == 0xC0:
                if len(buf) < 4:
                    break
                join = ((b0 & 0x07) << 7 | b1) + 1
                out.append(("a", join, (b0 & 0x30) << 10 | buf[2] << 7 | buf[3]))
                del buf[:4]
            elif b0 & 0xF8 == 0xC8:
                end = buf.find(0xFF, 2)
                if end < 0:
                    if len(buf) > 260:
                        del buf[0]
                        continue
                    break
                out.append(("s", ((b0 & 0x07) << 7 | b1) + 1, bytes(buf[2:end])))
                del buf[: end + 1]
            else:
                del buf[0]
        return out


class CrestronHub:
    """One control system connection plus the last known state of every join."""

    def __init__(self, port: int) -> None:
        self.port = port
        self.digital: dict[int, bool] = {}
        self.analog: dict[int, int] = {}
        self.on_connect: Callable[[], None] | None = None
        self._listeners: set[Callable[[str | None, int, object], None]] = set()
        self._server: asyncio.Server | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._route_checks: dict[int, asyncio.TimerHandle] = {}
        self._commands: deque[tuple[int, bytes]] = deque()
        self._polls: deque[tuple[int, bytes]] = deque()  # sent when no commands are waiting
        self._last_join = 0
        self._last_sent = float("-inf")
        self._pace: asyncio.TimerHandle | None = None
        # Whether the matrix behind the RMC3 answers: None until known. A route that isn't
        # confirmed even after forcing it means no; any route feedback or CEC reply means yes.
        self.matrix_ok: bool | None = None

    @property
    def connected(self) -> bool:
        return self._writer is not None

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._handle, port=self.port)

    async def stop(self) -> None:
        for timer in self._route_checks.values():
            timer.cancel()
        self._route_checks.clear()
        self._clear_queue()
        if self._server:
            self._server.close()
            self._server = None
        if self._writer:
            self._writer.close()

    def listen(self, callback: Callable[[str | None, int, object], None]) -> Callable[[], None]:
        """Call back with (kind, join, value); kind None means connection changed."""
        self._listeners.add(callback)
        return lambda: self._listeners.discard(callback)

    def _notify(self, kind: str | None, join: int = 0, value: object = None) -> None:
        for callback in list(self._listeners):
            callback(kind, join, value)

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if self._writer:
            self._writer.close()  # processor restarted; the old socket is dead
        self._writer = writer
        self._clear_queue()
        _LOGGER.info("Crestron connected from %s", writer.get_extra_info("peername"))
        # Crestron only reports joins that are not 0, so forget everything first
        self.digital.clear()
        self.analog.clear()
        writer.write(SEND_STATUS)
        if self.on_connect:
            self.on_connect()
        self.matrix_ok = None
        self._notify(None)
        decoder = XsigDecoder()
        try:
            while data := await reader.read(4096):
                for kind, join, value in decoder.feed(data):
                    _LOGGER.debug("RX %s%d = %r", kind, join, value)
                    if (kind == "a" and join <= 32) or (kind == "s" and 32 < join <= 96 and value):
                        self._matrix(True)
                    if kind == "d":
                        self.digital[join] = value
                    elif kind == "a":
                        self.analog[join] = value
                    self._notify(kind, join, value)
        except OSError as err:
            _LOGGER.debug("Connection lost: %s", err)
        finally:
            writer.close()
            if self._writer is writer:
                self._writer = None
                self._clear_queue()
                _LOGGER.info("Crestron disconnected")
                self._notify(None)

    def _send(self, data: bytes) -> None:
        if not self._writer:
            raise ConnectionError(NOT_CONNECTED)
        _LOGGER.debug("TX %s", data.hex(" "))
        self._writer.write(data)

    def set_digital(self, join: int, value: bool) -> None:
        self._send(encode_digital(join, value))

    def set_analog(self, join: int, value: int) -> None:
        self._send(encode_analog(join, value))

    def send_serial(self, join: int, data: bytes, poll: bool = False) -> None:
        """Queue a CEC frame. Status polls wait for commands and are not queued twice."""
        if not self._writer:
            raise ConnectionError(NOT_CONNECTED)
        item = (join, encode_serial(join, data))
        if not poll:
            self._commands.append(item)
        elif item not in self._polls:
            self._polls.append(item)
        self._send_next()

    @property
    def backlog(self) -> float:
        """Longest time the queued frames can take, in seconds."""
        return (len(self._commands) + len(self._polls)) * OTHER_PORT_GAP

    def _clear_queue(self) -> None:
        self._commands.clear()
        self._polls.clear()
        if self._pace:
            self._pace.cancel()
            self._pace = None

    def _send_next(self) -> None:
        """Send what is due, then come back when the next frame is."""
        if self._pace:
            self._pace.cancel()
            self._pace = None
        loop = asyncio.get_running_loop()
        while queue := self._commands or self._polls:
            join, frame = queue[0]
            gap = SAME_PORT_GAP if join == self._last_join else OTHER_PORT_GAP
            wait = self._last_sent + gap - loop.time()
            if wait > 0:
                self._pace = loop.call_later(wait, self._send_next)
                return
            queue.popleft()
            self._last_join, self._last_sent = join, loop.time()
            self._send(frame)

    def route(self, join: int, source: int, usb: str | None = None) -> None:
        """Route, then confirm.

        If the route was changed at the front panel the Crestron signal may already
        hold this value, so setting it again does nothing. Going through 0 forces it.
        usb names a USB route; one that isn't confirmed doesn't mean the matrix is down.
        """
        if timer := self._route_checks.pop(join, None):
            timer.cancel()
        self.set_analog(join, source)

        def check(forced: bool = False) -> None:
            self._route_checks.pop(join, None)
            if not self.connected or self.analog.get(join, 0) == source:
                return
            if forced:
                _LOGGER.warning("The matrix did not confirm %s -> input %d, even after forcing it", usb or f"output {join}", source)
                if not usb:
                    self._matrix(False)
                return
            _LOGGER.debug("Route %d -> %d not confirmed, forcing", source, join)
            self.set_analog(join, 0)
            self.set_analog(join, source)
            self._route_checks[join] = asyncio.get_running_loop().call_later(ROUTE_CONFIRM_SECONDS, check, True)

        self._route_checks[join] = asyncio.get_running_loop().call_later(ROUTE_CONFIRM_SECONDS, check)

    async def confirm(self, join: int, source: int) -> bool:
        """Wait until the matrix reports the route (including the forced retry)."""
        loop = asyncio.get_running_loop()
        end = loop.time() + ROUTE_CONFIRM_SECONDS * 2 + 0.5
        while self.analog.get(join, 0) != source:
            if loop.time() > end or not self.connected:
                return False
            await asyncio.sleep(0.1)
        return True

    def _matrix(self, ok: bool) -> None:
        if self.matrix_ok != ok:
            self.matrix_ok = ok
            self._notify("health")
