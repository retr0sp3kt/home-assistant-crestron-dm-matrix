"""CEC passthrough on/off per output (on by default)."""

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import STATE_OFF, EntityCategory
from homeassistant.core import callback
from homeassistant.helpers.restore_state import RestoreEntity

from .const import CONF_OUTPUTS, D_PASSTHROUGH_DISABLE, enabled_outputs, hardware
from .entity import CrestronEntity


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    names = entry.options.get(CONF_OUTPUTS, {})
    async_add_entities(
        CecPassthrough(entry, n, names.get(str(n)) or f"Output {n}")
        for n in enabled_outputs(entry)
        if hardware(entry).outputs[n].has("cec")
    )


class CecPassthrough(CrestronEntity, SwitchEntity, RestoreEntity):
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:swap-horizontal"

    def __init__(self, entry, number: int, name: str) -> None:
        super().__init__(entry, f"output_{number}_cec_passthrough", f"{name} CEC passthrough")
        self._join = D_PASSTHROUGH_DISABLE + number
        self._attr_is_on = True

    async def async_added_to_hass(self) -> None:
        if (last := await self.async_get_last_state()) and last.state == STATE_OFF:
            self._attr_is_on = False
        await super().async_added_to_hass()
        self._push()

    def _push(self) -> None:
        if self.hub.connected:
            self.hub.set_digital(self._join, not self._attr_is_on)

    @callback
    def _join_changed(self, kind, join, value) -> None:
        if kind is None:
            self._push()
            self.async_write_ha_state()

    async def async_turn_on(self, **kwargs) -> None:
        self._attr_is_on = True
        self._push()
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs) -> None:
        self._attr_is_on = False
        self._push()
        self.async_write_ha_state()
