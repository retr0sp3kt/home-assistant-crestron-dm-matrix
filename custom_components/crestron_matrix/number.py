"""Output analog audio level.

Level: the card's DAC_Out_Volume, shown as 0-100 %. The card uses the full 0-65535 range (it reports
65535 at its default, full level). The spec sheet's -80 to 0 dB isn't mapped: how the card spreads
dB over the range isn't documented. Only sent when changed here, never at start-up.
"""

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError

from .const import (
    A_LEVEL,
    CONF_OUTPUTS,
    enabled_outputs,
    hardware,
)
from .entity import CrestronEntity


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    hw = hardware(entry)
    outputs = entry.options.get(CONF_OUTPUTS, {})
    async_add_entities(
        OutputLevel(entry, n, outputs.get(str(n)) or f"Output {n}")
        for n in enabled_outputs(entry)
        if hw.outputs[n].has("level")
    )


class AnalogJoin(CrestronEntity, NumberEntity):
    """A setting that is sent on one join and reported back on the same one."""

    _join: int

    def _to_wire(self, value: float) -> int:
        return int(value)

    def _from_wire(self, raw: int) -> float:
        return raw

    @property
    def native_value(self) -> float | None:
        if not self.hub.connected:
            return None
        return self._from_wire(self.hub.analog.get(self._join, 0))

    @callback
    def _join_changed(self, kind, join, value) -> None:
        if kind is None or (kind == "a" and join == self._join):
            self.async_write_ha_state()

    async def async_set_native_value(self, value: float) -> None:
        try:
            self.hub.set_analog(self._join, self._to_wire(value))
        except ConnectionError as err:
            raise HomeAssistantError(str(err)) from err


class OutputLevel(AnalogJoin):
    _attr_icon = "mdi:volume-high"
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = "%"
    _attr_mode = NumberMode.SLIDER
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, entry, number: int, name: str) -> None:
        super().__init__(entry, f"output_{number}_level", f"{name} analog level")
        self._join = A_LEVEL + number

    def _to_wire(self, value: float) -> int:
        return round(value * 65535 / 100)

    def _from_wire(self, raw: int) -> float:
        return round(raw * 100 / 65535, 1)

    @property
    def extra_state_attributes(self) -> dict[str, int]:
        # The number the card reports, 0-65535
        return {"raw": self.hub.analog.get(self._join, 0)}

