"""The picture each scaler output is really sending to its screen, as its card reports it."""

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import callback

from .const import A_OUT_HEIGHT, A_OUT_HZ, A_OUT_WIDTH, CONF_OUTPUTS, enabled_outputs, hardware
from .entity import CrestronEntity


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    hw = hardware(entry)
    outputs = entry.options.get(CONF_OUTPUTS, {})
    async_add_entities(
        OutputResolution(entry, n, outputs.get(str(n)) or f"Output {n}")
        for n in enabled_outputs(entry)
        if hw.outputs[n].has("scaler")
    )


class OutputResolution(CrestronEntity, SensorEntity):
    _attr_icon = "mdi:monitor-screenshot"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, entry, number: int, name: str) -> None:
        super().__init__(entry, f"output_{number}_resolution", f"{name} resolution")
        self._joins = (A_OUT_WIDTH + number, A_OUT_HEIGHT + number, A_OUT_HZ + number)

    @property
    def native_value(self) -> str:
        width, height, hz = (self.hub.analog.get(join, 0) for join in self._joins)
        if not width or not height:
            return "No picture"
        return f"{width}x{height}" + (f" @ {hz} Hz" if hz else "")

    @callback
    def _join_changed(self, kind, join, value) -> None:
        if kind is None or (kind == "a" and join in self._joins):
            self.async_write_ha_state()
