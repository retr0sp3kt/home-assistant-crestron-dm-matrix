"""Remote-control buttons for each source, over CEC."""

from homeassistant.components.button import ButtonEntity
from homeassistant.exceptions import HomeAssistantError

from . import cec
from .const import CONF_INPUTS, REMOTE, S_CEC_IN, cec_sources, source_buttons
from .entity import CrestronEntity

ICONS = {
    "up": "mdi:chevron-up",
    "down": "mdi:chevron-down",
    "left": "mdi:chevron-left",
    "right": "mdi:chevron-right",
    "select": "mdi:checkbox-blank-circle-outline",
    "back": "mdi:arrow-left",
    "root_menu": "mdi:home",
    "contents_menu": "mdi:menu",
    "setup_menu": "mdi:cog",
    "info": "mdi:information-outline",
    "guide": "mdi:television-guide",
    "rewind": "mdi:rewind",
    "fast_forward": "mdi:fast-forward",
    "channel_up": "mdi:arrow-up-box",
    "channel_down": "mdi:arrow-down-box",
}


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    names = entry.options.get(CONF_INPUTS, {})
    async_add_entities(
        SourceButton(entry, n, names.get(str(n)) or f"Input {n}", key)
        for n in cec_sources(entry)
        for key in source_buttons(entry.options, n)
        if key in REMOTE
    )


class SourceButton(CrestronEntity, ButtonEntity):
    def __init__(self, entry, number: int, name: str, key: str) -> None:
        super().__init__(entry, f"input_{number}_{key}", f"{name} {REMOTE[key]}")
        self._attr_icon = ICONS[key]
        self._cec_join = S_CEC_IN + number
        self._frames = cec.key_frames(cec.TO_SOURCE, key)

    async def async_press(self) -> None:
        press, release = self._frames
        try:
            self.hub.send_serial(self._cec_join, press)
            self.hub.send_serial(self._cec_join, release)
        except ConnectionError as err:
            raise HomeAssistantError(str(err)) from err
