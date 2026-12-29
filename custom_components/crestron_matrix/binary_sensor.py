"""Video and USB computers on inputs, whether each port's card works on the Crestron side, and the
network check (health.py)."""

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.helpers.event import async_call_later

from .const import (
    CONF_INPUTS,
    CONF_MATRIX_ADDRESS,
    CONF_OUTPUTS,
    D_CARD_IN,
    D_CARD_OUT,
    D_USB_COMPUTER,
    D_VIDEO_DETECTED,
    enabled_inputs,
    enabled_outputs,
    hardware,
    usb_computers,
)
from .entity import CrestronEntity


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    names = entry.options.get(CONF_INPUTS, {})
    async_add_entities(
        VideoDetected(entry, n, names.get(str(n)) or f"Input {n}")
        for n in enabled_inputs(entry)
    )
    outputs = entry.options.get(CONF_OUTPUTS, {})
    async_add_entities(
        CardProblem(entry, "input", n, names.get(str(n)), D_CARD_IN + n)
        for n in enabled_inputs(entry)
    )
    async_add_entities(
        CardProblem(entry, "output", n, outputs.get(str(n)), D_CARD_OUT + n)
        for n in enabled_outputs(entry)
    )
    async_add_entities(
        UsbComputer(entry, n, names.get(str(n)) or f"Input {n}")
        for n in usb_computers(entry)
        if hardware(entry).inputs[n].has("usbpc")  # a transmitter's USB port isn't reported
    )
    if entry.options.get(CONF_MATRIX_ADDRESS):
        async_add_entities([NetworkProblem(entry)])


class VideoDetected(CrestronEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry, number: int, name: str) -> None:
        super().__init__(entry, f"input_{number}_video", f"{name} video")
        self._join = D_VIDEO_DETECTED + number

    @property
    def is_on(self) -> bool:
        return self.hub.digital.get(self._join, False)

    @callback
    def _join_changed(self, kind, join, value) -> None:
        if kind is None or (kind == "d" and join == self._join):
            self.async_write_ha_state()


class UsbComputer(VideoDetected):
    """A computer is plugged into the input card's USB port."""

    def __init__(self, entry, number: int, name: str) -> None:
        CrestronEntity.__init__(self, entry, f"input_{number}_usb", f"{name} USB")
        self._join = D_USB_COMPUTER + number


class NetworkProblem(CrestronEntity, BinarySensorEntity):
    """On when the matrix or one of its cards stopped answering on the network."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry) -> None:
        super().__init__(entry, "network", "Network")
        self._monitor = entry.runtime_data.monitor

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._monitor.listen(self.async_write_ha_state))

    @property
    def available(self) -> bool:
        return True  # it doesn't go through the RMC3

    @property
    def is_on(self) -> bool | None:
        return self._monitor.problem

    @property
    def extra_state_attributes(self) -> dict:
        cards = self._monitor.cards
        return {
            "matrix_answers": self._monitor.matrix,
            "answering": [name for name, ok in cards.items() if ok],
            "not_answering": [name for name, ok in cards.items() if not ok],
        }


class CardProblem(CrestronEntity, BinarySensorEntity):
    """On when the port's card is missing from the RMC3 program, not fitted, or offline."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry, kind: str, n: int, name: str | None, join: int) -> None:
        slot = f"{kind.capitalize()} {n}"
        label = f"{name} ({slot})" if name and name != slot else slot
        super().__init__(entry, f"{kind}_{n}_card", f"{label} Crestron card")
        self._join = join
        self._timer = None
        self._settled = False

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._wait()

    async def async_will_remove_from_hass(self) -> None:
        self._cancel()

    @callback
    def _cancel(self) -> None:
        if self._timer:
            self._timer()
            self._timer = None

    @callback
    def _wait(self) -> None:
        """Crestron only sends working cards, so give it a moment before calling one missing."""
        self._cancel()
        self._settled = False
        if self.hub.connected:
            self._timer = async_call_later(self.hass, 5, self._settle)

    @callback
    def _settle(self, _now) -> None:
        self._timer = None
        self._settled = True
        self.async_write_ha_state()

    @property
    def is_on(self) -> bool | None:
        if self.hub.digital.get(self._join, False):
            return False
        return True if self._settled else None

    @callback
    def _join_changed(self, kind, join, value) -> None:
        if kind is None:
            self._wait()
        elif kind != "d" or join != self._join:
            return
        self.async_write_ha_state()
