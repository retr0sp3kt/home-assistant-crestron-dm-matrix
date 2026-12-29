"""What the matrix has, as the RMC3 program describes it.

The program holds one line per port that has a card, built from the cards it was compiled with:

    v=1;model=DMC-4K-HDO;card=33;online;cec;level

and one for the matrix itself:  v=1;matrix=DM-MD32x32;inputs=32;outputs=32

`card` is the matrix slot of the card; outputs sharing it are on one card. The words after it are
features the build script found on that port's pins. Home Assistant offers only what is listed.
The last description is kept in the config entry, so everything is set up before the RMC3 connects.
"""

from __future__ import annotations

from dataclasses import dataclass

# scaler: the output resolution can be set
# usbpc: a computer's USB plugs into the card; usbkeys: a wall plate or receiver here can have a keyboard
FEATURES = ("online", "cec", "level", "freerun", "scaler", "usbpc", "usbkeys")


@dataclass(frozen=True)
class Port:
    model: str
    card: int
    features: frozenset[str]

    def has(self, feature: str) -> bool:
        return feature in self.features

    @property
    def takes_computer(self) -> bool:
        """An input a computer's USB can be on: the card's own port, or a transmitter wired to the card."""
        return self.has("usbpc") or self.has("usbkeys")


def parse_line(text: str) -> dict[str, str | bool]:
    out: dict[str, str | bool] = {}
    for part in text.strip().split(";"):
        if not part:
            continue
        key, sep, value = part.partition("=")
        out[key.strip()] = value.strip() if sep else True
    return out


def parse_port(text: str) -> Port | None:
    f = parse_line(text)
    if f.get("v") != "1" or not isinstance(f.get("model"), str):
        return None
    try:
        card = int(f.get("card", 0))
    except ValueError:
        card = 0
    return Port(f["model"], card, frozenset(k for k, v in f.items() if v is True))


class Hardware:
    """Ports with cards, by number. Built from the stored description texts."""

    def __init__(self, data: dict | None) -> None:
        data = data or {}
        self.texts = {
            "system": data.get("system", ""),
            "in": {str(k): v for k, v in data.get("in", {}).items()},
            "out": {str(k): v for k, v in data.get("out", {}).items()},
        }
        system = parse_line(self.texts["system"])
        self.matrix = system.get("matrix") if isinstance(system.get("matrix"), str) else None
        self.num_inputs = _int(system.get("inputs"), 32)
        self.num_outputs = _int(system.get("outputs"), 32)
        self.inputs: dict[int, Port] = {}
        self.outputs: dict[int, Port] = {}
        for kind, ports in (("in", self.inputs), ("out", self.outputs)):
            for n, text in self.texts[kind].items():
                if (port := parse_port(text)) is not None:
                    ports[int(n)] = port
        self.inputs = dict(sorted(self.inputs.items()))
        self.outputs = dict(sorted(self.outputs.items()))

    @property
    def known(self) -> bool:
        """The program has described itself at least once."""
        return self.matrix is not None

    def output_cards(self) -> dict[int, list[int]]:
        """Card slot -> its outputs, in order."""
        cards: dict[int, list[int]] = {}
        for n, port in self.outputs.items():
            cards.setdefault(port.card, []).append(n)
        return dict(sorted(cards.items(), key=lambda c: c[1][0]))

    def usb_keyboards(self) -> list[str]:
        """Ports a keyboard can be on: 'in1' (a wall plate on input 1), 'out7' (a receiver on output 7)."""
        return [f"in{n}" for n, p in self.inputs.items() if p.has("usbkeys")] + [
            f"out{n}" for n, p in self.outputs.items() if p.has("usbkeys")
        ]

    def as_data(self) -> dict:
        return self.texts

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Hardware) and self.texts == other.texts


def _int(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default
