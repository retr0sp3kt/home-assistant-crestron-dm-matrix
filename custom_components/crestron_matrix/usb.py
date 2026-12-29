"""Automatic USB routing: an output's keyboard controls the computer that output is showing.

Each output can be paired with the card its keyboard is on (a wall plate on an input, or a receiver
on an output). Whenever a route changes, the keyboard is sent to the computer on the input being
shown, also when that comes through a looped receiver. Sources without "Use USB" disconnect it, so
nothing is typed into a computer that isn't on screen. If outputs share a keyboard, the one switched
last has it.

A wall plate can forget its route when the matrix restarts, while the RMC3 still holds it. So when a
card with a paired keyboard or its computer comes back, the route is taken off and sent again.
"""

from __future__ import annotations

from collections.abc import Callable

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_call_later

from .const import A_ROUTE, A_USB_IN, A_USB_OUT, D_CARD_IN, D_CARD_OUT, MAX_PORTS, loops, paired_usb, usb_computers
from .hardware import Hardware
from .hub import CrestronHub

SETTLE_SECONDS = 3.0  # after connecting, until the matrix has reported its routes
CHANGE_SECONDS = 0.3  # a room can switch several outputs at once
# After a card comes back. It reports itself within seconds, but its network (which carries USB) took 43 s
RESEND_SECONDS = (20, 60, 120)
RELEASE_SECONDS = 0.5  # how long a route is off before it is sent again


def usb_join(keyboard: str) -> int:
    """'in1' / 'out7' -> the join that says which input's computer it controls."""
    if keyboard.startswith("in"):
        return A_USB_IN + int(keyboard[2:])
    return A_USB_OUT + int(keyboard[3:])


def card_join(port: str) -> int:
    """'in1' / 'out7' -> the join that says its card is online."""
    return D_CARD_IN + int(port[2:]) if port.startswith("in") else D_CARD_OUT + int(port[3:])


class UsbRouter:
    def __init__(self, hass: HomeAssistant, hub: CrestronHub, entry, hw: Hardware) -> None:
        self._hass, self._hub = hass, hub
        self._keyboards = hw.usb_keyboards()
        self._pairs = paired_usb(entry)  # output -> keyboard
        self._computers = set(usb_computers(entry))
        self._loops = loops(entry)
        self._shown: dict[int, int] = {}  # paired output -> the input it showed last
        self._switched: list[int] = []  # paired outputs, the one switched last at the end
        self._sent: dict[str, int] = {}
        self._settled = False
        self._timer: Callable[[], None] | None = None
        self._cards = {card_join(k) for k in self._pairs.values()} | {card_join(f"in{n}") for n in self._computers}
        self._online: set[int] = set()  # those of these cards that are online
        self._returned: set[int] = set()  # came back; the routes through them are to be sent again
        self._resends: list[Callable[[], None]] = []

    @callback
    def stop(self) -> None:
        self._cancel_update()
        self._cancel_resends()

    @callback
    def _cancel_update(self) -> None:
        if self._timer:
            self._timer()
            self._timer = None

    @callback
    def _cancel_resends(self) -> None:
        while self._resends:
            self._resends.pop()()

    @callback
    def joins(self, kind: str | None, join: int, value: object) -> None:
        """Listener for the hub."""
        if not self._keyboards:
            return
        if kind is None:
            self.stop()
            self._settled = False
            self._sent.clear()
            self._online.clear()
            self._returned.clear()
            if self._hub.connected:
                self._timer = async_call_later(self._hass, SETTLE_SECONDS, self._update)
        elif kind == "a" and join - A_ROUTE <= MAX_PORTS and self._settled:
            self._note_changes()
            self._cancel_update()
            self._timer = async_call_later(self._hass, CHANGE_SECONDS, self._update)
        elif kind == "d" and join in self._cards:
            self._card(join, bool(value))

    @callback
    def _card(self, join: int, online: bool) -> None:
        if not online:
            self._online.discard(join)
        elif join not in self._online:
            self._online.add(join)
            if self._settled:  # before that, it's the matrix reporting what is there
                self._returned.add(join)
                self._cancel_resends()  # all cards come back at about the same time
                last = RESEND_SECONDS[-1]
                self._resends = [
                    async_call_later(self._hass, s, self._last_resend if s == last else self._resend)
                    for s in RESEND_SECONDS
                ]

    @callback
    def _last_resend(self, now) -> None:
        self._resend(now)
        self._returned.clear()

    @callback
    def _resend(self, _now) -> None:
        """Take the routes through the returned cards off, and shortly after send them again."""
        released = [
            k
            for k, target in self._sent.items()
            if target and self._returned & {card_join(k), card_join(f"in{target}")}
        ]
        if not released or not self._hub.connected:
            return

        @callback
        def again(_now) -> None:
            for keyboard in released:  # to where it belongs by now
                self._hub.route(usb_join(keyboard), self._sent.get(keyboard, 0), f"USB of {keyboard}")

        for keyboard in released:
            self._hub.route(usb_join(keyboard), 0, f"USB of {keyboard}")
        self._resends.append(async_call_later(self._hass, RELEASE_SECONDS, again))

    def _source(self, output: int) -> int:
        """The input whose picture an output shows, followed through looped receivers; 0 = none."""
        number = self._hub.analog.get(A_ROUTE + output, 0)
        for _ in self._loops:
            if number in self._loops:
                number = self._hub.analog.get(A_ROUTE + self._loops[number], 0)
        return 0 if number in self._loops else number

    def _note_changes(self) -> None:
        for output in self._pairs:
            source = self._source(output)
            if self._shown.get(output) != source:
                self._shown[output] = source
                if output in self._switched:
                    self._switched.remove(output)
                self._switched.append(output)

    def _computer(self, output: int) -> int:
        source = self._source(output)
        if self._pairs.get(output) == f"in{source}":
            return 0  # the keyboard's own wall plate is on screen
        return source if source in self._computers else 0

    def _target(self, keyboard: str) -> int:
        outputs = [o for o, k in self._pairs.items() if k == keyboard]
        if switched := [o for o in self._switched if o in outputs]:
            return self._computer(switched[-1])
        # Nothing switched since Home Assistant started: keep a connection that still fits
        computers = [c for o in outputs if (c := self._computer(o))]
        now = self._sent.get(keyboard) or self._hub.analog.get(usb_join(keyboard), 0)
        return now if now in computers else next(iter(computers), 0)

    @callback
    def _update(self, _now=None) -> None:
        self._timer = None
        if not self._hub.connected:
            return
        if not self._settled:
            # What the matrix reported on connecting is the starting point, not a switch
            self._settled = True
            before, self._shown = self._shown, {o: self._source(o) for o in self._pairs}
            if before and before != self._shown:
                self._switched.clear()
        for keyboard in self._keyboards:
            target = self._target(keyboard)
            if self._sent.get(keyboard) != target:
                self._sent[keyboard] = target
                self._hub.route(usb_join(keyboard), target, f"USB of {keyboard}")
