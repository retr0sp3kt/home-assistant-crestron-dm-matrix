"""Checks that the matrix and each of its cards really answer on the network.

USB travels between the cards over the network, but video and the cards' own status don't, so a card
can drop off it while everything still looks fine. The matrix's own list doesn't notice either (it
keeps saying UP), so this reads the addresses from that list and connects to each one.
Read-only: one display command on the matrix's console, and a connection to each card's console port
that is closed again without sending anything.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable
from dataclasses import dataclass
import logging
import re

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_call_later

from .const import CONF_MATRIX_ADDRESS, DOMAIN, hardware, paired_usb, usb_computers, usb_name

_LOGGER = logging.getLogger(__name__)

CONSOLE_PORT = 41795
FIRST_SECONDS = 30  # after start-up
CHECK_SECONDS = 300
RETRY_SECONDS = 120  # sooner while something doesn't answer
MISSES = 3  # in a row before it's a problem: restarting the matrix takes a few minutes
REPLY_SECONDS = 10
CONNECT_SECONDS = 5

MATRIX = "matrix"
ISSUE_MATRIX = "matrix_offline"
ISSUE_CARDS = "cards_offline"

PROMPT = re.compile(rb"DM-MD[^\r\n>]*>\s*$")
ROW = re.compile(r"^[ \t]*(\d+(?:\.\d+)?)[ \t]*\|([^|\r\n]+)\|[^|\r\n]*\|[ \t]*(\d+\.\d+\.\d+\.\d+)[ \t]*\|[ \t]*(\d+)", re.M)


@dataclass(frozen=True)
class Card:
    slot: str  # "10", or "1.1" for the wall plate on input 1
    model: str
    address: str
    port: int

    def name(self, entry) -> str:
        """'Input 10 · Media PC', with the names from the settings."""
        ports = " and ".join(usb_name(entry, p) for p in self.ports(entry)) or f"Slot {self.slot}"
        return f"{self.model} on {ports}" if "." in self.slot else ports

    def ports(self, entry) -> list[str]:
        """The ports it serves ("in10", "out3"), from the matrix's own description of its cards."""
        hw, slot = hardware(entry), int(self.slot.split(".")[0])
        for kind, ports in (("in", hw.inputs), ("out", hw.outputs)):
            for card in {p.card for p in ports.values()}:
                mine = sorted(n for n, p in ports.items() if p.card == card)
                if 0 <= slot - card < len(mine):  # a card with two outputs takes two slots
                    whole = slot == card and "." not in self.slot
                    return [f"{kind}{n}" for n in (mine if whole else [mine[slot - card]])]
        return []


def parse_table(text: str) -> list[Card]:
    """The matrix's `dumpdmipconfig`; cards without an address have no network port."""
    return [Card(s, m.strip(), a, int(p)) for s, m, a, p in ROW.findall(text) if a != "0.0.0.0" and int(p)]


async def read_cards(host: str) -> list[Card]:
    """Ask the matrix console for its cards. Raises OSError if it doesn't answer properly."""

    async def until_prompt(marker: bytes) -> bytes:
        """Read up to the prompt that follows the marker."""
        out = b""
        while True:
            if not (data := await reader.read(8192)):
                raise ConnectionError("The matrix closed the connection")
            out += data
            if marker in out and PROMPT.search(out[out.index(marker) :]):
                return out

    writer = None
    try:
        async with asyncio.timeout(REPLY_SECONDS):
            reader, writer = await asyncio.open_connection(host, CONSOLE_PORT)
            await until_prompt(b"")  # past the welcome text
            writer.write(b"dumpdmipconfig\r\n")  # only sometimes echoed, so wait for the list itself
            text = await until_prompt(b"TableStart")
            writer.write(b"bye\r\n")  # end the console session, and let the matrix finish doing so
            with contextlib.suppress(OSError):
                async with asyncio.timeout(3):
                    while await reader.read(8192):
                        pass
    finally:
        if writer:
            writer.close()
    if not (cards := parse_table(text.decode("latin1"))):
        raise ConnectionError("The matrix didn't list its cards")
    return cards


async def answers(card: Card) -> bool:
    try:
        async with asyncio.timeout(CONNECT_SECONDS):
            _, writer = await asyncio.open_connection(card.address, card.port)
    except OSError:  # includes TimeoutError
        return False
    writer.close()
    return True


class HealthMonitor:
    """Runs the check now and then, keeps the result, and raises or clears the Repairs notices."""

    def __init__(self, hass: HomeAssistant, entry) -> None:
        self._hass, self._entry = hass, entry
        self.address: str = entry.options.get(CONF_MATRIX_ADDRESS, "")
        self.matrix: bool | None = None  # answers; None = not checked yet
        self.cards: dict[str, bool] = {}  # name -> answers, at the last check
        self._misses: dict[str, int] = {}  # slot (or MATRIX) -> checks in a row without an answer
        self._listeners: set[Callable[[], None]] = set()
        self._timer: Callable[[], None] | None = None

    def listen(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.add(listener)
        return lambda: self._listeners.discard(listener)

    @property
    def problem(self) -> bool | None:
        """Something hasn't answered several times in a row."""
        if self.matrix is None:
            return None
        return any(n >= MISSES for n in self._misses.values())

    @callback
    def start(self) -> None:
        if self.address:
            self._timer = async_call_later(self._hass, FIRST_SECONDS, self._run)

    @callback
    def stop(self) -> None:
        if self._timer:
            self._timer()
            self._timer = None
        for issue in (ISSUE_MATRIX, ISSUE_CARDS):
            ir.async_delete_issue(self._hass, DOMAIN, issue)

    async def _run(self, _now=None) -> None:
        self._timer = None
        self._entry.async_create_background_task(self._hass, self._check(), "crestron_matrix health check")

    async def _check(self) -> None:
        cards: list[Card] = []
        try:
            cards = await read_cards(self.address)
            self.matrix = True
        except OSError as err:
            _LOGGER.debug("The matrix console at %s didn't answer: %s", self.address, err or type(err).__name__)
            self.matrix = False
        # One at a time would take minutes if many are gone; these are only connections
        results = dict(zip(cards, await asyncio.gather(*(answers(c) for c in cards)), strict=True))
        if self.matrix:
            before = self._misses
            self._misses = {c.slot: before.get(c.slot, 0) + 1 for c, ok in results.items() if not ok}
            self.cards = {c.name(self._entry): ok for c, ok in results.items()}
        else:  # nothing is known about the cards now
            self._misses = {MATRIX: self._misses.get(MATRIX, 0) + 1}
            self.cards = {}
        self._notices([c for c in results if self._misses.get(c.slot, 0) >= MISSES])
        for listener in list(self._listeners):
            listener()
        self._timer = async_call_later(
            self._hass, RETRY_SECONDS if self._misses else CHECK_SECONDS, self._run
        )

    def _notices(self, missing: list[Card]) -> None:
        self._notice(ISSUE_MATRIX, self._misses.get(MATRIX, 0) >= MISSES, {"address": self.address})
        usb = {f"in{n}" for n in usb_computers(self._entry)} | set(paired_usb(self._entry).values())
        affected = any(usb & set(c.ports(self._entry)) for c in missing)
        self._notice(
            ISSUE_CARDS,
            bool(missing),
            {
                "cards": "\n".join(f"- {c.name(self._entry)} ({c.address})" for c in missing),
                "effect": "Keyboard and mouse (USB) won't reach computers through these."
                if affected
                else "None of them carry a paired keyboard or a computer with Use USB, so nothing you've set up should stop working.",
            },
        )

    def _notice(self, issue: str, on: bool, placeholders: dict[str, str]) -> None:
        if on:
            ir.async_create_issue(
                self._hass, DOMAIN, issue, is_fixable=False, severity=ir.IssueSeverity.WARNING,
                translation_key=issue, translation_placeholders=placeholders,
            )
        else:
            ir.async_delete_issue(self._hass, DOMAIN, issue)
