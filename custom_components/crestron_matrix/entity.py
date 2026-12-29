"""Shared entity base."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN, hardware


class CrestronEntity(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry, key: str, name: str) -> None:
        self.hub = entry.runtime_data
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_name = name
        self._port_id = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name="Crestron Matrix",
            manufacturer="Crestron",
            model=f"{hardware(entry).matrix or 'DM matrix'} / RMC3",
        )

    @property
    def suggested_object_id(self) -> str:
        """Entity IDs use the port number, whatever the port is called."""
        return self._port_id

    @property
    def available(self) -> bool:
        return self.hub.connected

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.hub.listen(self._join_changed))

    @callback
    def _join_changed(self, kind: str | None, join: int, value: object) -> None:
        """Connection changes refresh every entity; subclasses add their own joins."""
        if kind is None:
            self.async_write_ha_state()
