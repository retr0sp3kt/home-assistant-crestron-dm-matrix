"""Media players: one per matrix output, and one per source that can be controlled over CEC."""

from __future__ import annotations

from datetime import timedelta
import time

from homeassistant.components.media_player import (
    MediaPlayerDeviceClass,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
)
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.event import async_call_later, async_track_time_interval

from . import cec
from .const import (
    A_ROUTE,
    CONF_INPUTS,
    CONF_LOOP,
    CONF_OUTPUTS,
    CONF_POLL,
    CONF_TV_ADDRESS,
    DEFAULT_POLL,
    MAX_PORTS,
    S_CEC_IN,
    S_CEC_OUT,
    cec_sources,
    enabled_inputs,
    enabled_outputs,
    hardware,
    loops,
    player_buttons,
    source_buttons,
)
from .entity import CrestronEntity
from .rooms import room_entities

NO_SOURCE = "None"
SHUTDOWN_SECONDS = 15  # TVs can still answer "on" while going to standby
REPLY_SECONDS = 6
REPLY_TRIES = 3  # a single reply can get lost
PLAYBACK_FEATURES = {
    "play": MediaPlayerEntityFeature.PLAY,
    "pause": MediaPlayerEntityFeature.PAUSE,
    "stop": MediaPlayerEntityFeature.STOP,
    "previous": MediaPlayerEntityFeature.PREVIOUS_TRACK,
    "next": MediaPlayerEntityFeature.NEXT_TRACK,
}


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    names = entry.options.get(CONF_OUTPUTS, {})
    hw = hardware(entry)
    async_add_entities(
        (MatrixOutput if hw.outputs[n].has("cec") else RouteOnlyOutput)(
            entry, n, names.get(str(n)) or f"Output {n}"
        )
        for n in enabled_outputs(entry)
    )
    inputs = entry.options.get(CONF_INPUTS, {})
    async_add_entities(
        MatrixSource(entry, n, inputs.get(str(n)) or f"Input {n}")
        for n in cec_sources(entry)
    )
    async_add_entities(room_entities(entry))


class CecPlayer(CrestronEntity, MediaPlayerEntity):
    """Power status and playback keys, shared by displays and sources."""

    _cec_join: int

    def __init__(self, entry, key: str, name: str, buttons: list[str]) -> None:
        super().__init__(entry, key, name)
        self._poll = entry.options.get(CONF_POLL, DEFAULT_POLL)
        self._power: bool | None = None
        self._recheck = None
        self._off_at = 0.0
        self._no_reply = None
        self._missed = 0
        self._playing = False  # last playback key sent; CEC doesn't report it
        for button in buttons:
            self._attr_supported_features |= PLAYBACK_FEATURES[button]
        # Makes the card show every button instead of guessing from play or pause
        self._attr_assumed_state = bool(buttons)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self._poll:
            self.async_on_remove(
                async_track_time_interval(
                    self.hass, self._ask_power, timedelta(seconds=self._poll)
                )
            )

    async def async_will_remove_from_hass(self) -> None:
        if self._recheck:
            self._recheck()
        self._cancel_no_reply()

    @callback
    def _expect_reply(self) -> None:
        if not self._no_reply:
            self._no_reply = async_call_later(
                self.hass, REPLY_SECONDS + self.hub.backlog, self._reply_missed
            )

    @callback
    def _reply_missed(self, _now) -> None:
        self._no_reply = None
        if not self.hub.connected:
            self._missed = 0
            return
        self._missed += 1
        if self._missed < REPLY_TRIES:
            self._ask_power()
        else:
            self._missed = 0
            self._silent()

    @callback
    def _silent(self) -> None:
        """Several polls in a row went unanswered."""
        raise NotImplementedError

    @callback
    def _cancel_no_reply(self) -> None:
        self._missed = 0
        if self._no_reply:
            self._no_reply()
            self._no_reply = None

    @callback
    def _ask_power(self, _now=None) -> None:
        raise NotImplementedError

    @callback
    def _recheck_power(self, _now) -> None:
        """Forced check after a power change; from here on the answer is believed."""
        self._recheck = None
        self._off_at = 0.0
        self._ask_power()

    def _set_power(self, status: int) -> bool:
        """Apply a Report Power Status; False if it can't be trusted yet."""
        on = status in (0, 2)  # on, or turning on
        if on and self._off_at and time.monotonic() - self._off_at < SHUTDOWN_SECONDS:
            return False
        self._power = on
        return True

    @property
    def state(self) -> MediaPlayerState | None:
        if self._power is None:
            return None  # the display has not answered over CEC
        return MediaPlayerState.ON if self._power else MediaPlayerState.OFF

    def _cec(self, frame: bytes) -> None:
        try:
            self.hub.send_serial(self._cec_join, frame)
        except ConnectionError as err:
            raise HomeAssistantError(str(err)) from err

    def _assume_power(self, on: bool) -> None:
        """Show the change now, then check it without waiting for the next poll."""
        self._power = on
        self._off_at = 0.0 if on else time.monotonic()
        self._cancel_no_reply()
        self.async_write_ha_state()
        if self._recheck:
            self._recheck()
        self._recheck = async_call_later(
            self.hass, 10 if on else SHUTDOWN_SECONDS, self._recheck_power
        )

    def _playback_join(self) -> int:
        """Where playback keys go."""
        return self._cec_join

    async def _playback(self, key: str) -> None:
        join = self._playback_join()
        press, release = cec.key_frames(cec.TO_SOURCE, key)
        try:
            self.hub.send_serial(join, press)
            self.hub.send_serial(join, release)
        except ConnectionError as err:
            raise HomeAssistantError(str(err)) from err
        if key in ("play", "pause", "stop"):
            self._playing = key == "play"

    async def async_media_play(self) -> None:
        await self._playback("play")

    async def async_media_pause(self) -> None:
        await self._playback("pause")

    async def async_media_play_pause(self) -> None:
        await self._playback("pause" if self._playing else "play")

    async def async_media_stop(self) -> None:
        await self._playback("stop")

    async def async_media_previous_track(self) -> None:
        await self._playback("previous")

    async def async_media_next_track(self) -> None:
        await self._playback("next")


class MatrixOutput(CecPlayer):
    _attr_device_class = MediaPlayerDeviceClass.TV
    _attr_supported_features = (
        MediaPlayerEntityFeature.SELECT_SOURCE
        | MediaPlayerEntityFeature.TURN_ON
        | MediaPlayerEntityFeature.TURN_OFF
        | MediaPlayerEntityFeature.VOLUME_STEP
        | MediaPlayerEntityFeature.VOLUME_MUTE
    )

    def __init__(self, entry, number: int, name: str) -> None:
        super().__init__(entry, f"output_{number}", name, player_buttons(entry.options, number))
        self._number = number
        self._route_join = A_ROUTE + number
        self._cec_join = S_CEC_OUT + number
        self._loops = loops(entry)
        # Output feeds a receiver that comes back on this input (0 = no). The TV's own CEC
        # traffic is heard here too, so only the receiver's counts.
        self._loop = entry.options.get(CONF_LOOP, {}).get(str(number), 0)
        if self._loop:
            self._attr_device_class = MediaPlayerDeviceClass.RECEIVER
        self._receiver = bool(self._loop)  # or an AV receiver has answered on this output
        self._tv: int | None = None  # the TV's CEC address (0 or 14), once it has been heard
        self._address = cec.parse_physical_address(
            entry.options.get(CONF_TV_ADDRESS, {}).get(str(number), "1")
        )
        inputs = entry.options.get(CONF_INPUTS, {})
        self._sources = {n: inputs.get(str(n)) or f"Input {n}" for n in range(1, MAX_PORTS + 1)}
        self._selectable = {self._sources[n]: n for n in enabled_inputs(entry) if n != self._loop}
        self._no_cec = {n for n, port in hardware(entry).inputs.items() if not port.has("cec")}
        self._attr_source_list = [NO_SOURCE, *self._selectable]

    @callback
    def _silent(self) -> None:
        """A receiver that is off may not answer at all."""
        self._power = False
        self.async_write_ha_state()

    @callback
    def _ask_power(self, _now=None) -> None:
        if self.hub.connected and self._loop:
            self.hub.send_serial(self._cec_join, cec.FIND_RECEIVER, poll=True)
            self.hub.send_serial(self._cec_join, cec.GIVE_AUDIO_STATUS, poll=True)
            self._expect_reply()
        elif self.hub.connected:
            for frame in self._to_tv(cec.GIVE_POWER_STATUS):
                self.hub.send_serial(self._cec_join, frame, poll=True)
            self.hub.send_serial(
                self._cec_join,
                cec.GIVE_AUDIO_STATUS if self._receiver else cec.FIND_RECEIVER,
                poll=True,
            )

    @callback
    def _join_changed(self, kind, join, value) -> None:
        if kind is None:
            self._power = None
            self._off_at = 0.0
            self._ask_power()
        elif kind == "a" and join == self._route_join:
            pass
        elif kind != "s" or join != self._cec_join or len(value) < 2:
            return
        elif value[0] >> 4 == 5:
            found, self._receiver = not self._receiver, True
            self._cancel_no_reply()
            if value[1] == cec.OP_REPORT_AUDIO and len(value) >= 3:
                self._attr_is_volume_muted = bool(value[2] & 0x80)
                level = value[2] & 0x7F
                self._attr_volume_level = level / 100 if level <= 100 else None
            elif self._loop and value[1] == cec.OP_REPORT_POWER and len(value) >= 3:
                if not self._set_power(value[2]):
                    return
            elif found:
                self.hub.send_serial(self._cec_join, cec.GIVE_AUDIO_STATUS, poll=True)
            else:
                return
        elif value[0] >> 4 in cec.TV_ADDRESSES and not self._loop:
            self._tv = value[0] >> 4
            if value[1] == cec.OP_STANDBY:
                self._assume_power(False)
                return
            if value[1] != cec.OP_REPORT_POWER or len(value) < 3:
                return
            if not self._set_power(value[2]):
                return
        else:
            return
        self.async_write_ha_state()

    @property
    def source(self) -> str:
        return self._sources.get(self.hub.analog.get(self._route_join, 0), NO_SOURCE)

    def _attributes(self) -> dict[str, int | bool]:
        return {
            "matrix_output": self._number,
            "receiver_detected": self._receiver,
            "matrix_input": self.hub.analog.get(self._route_join, 0),
        }

    async def async_select_source(self, source: str) -> None:
        number = 0 if source == NO_SOURCE else self._selectable.get(source)
        if number is None:
            raise ServiceValidationError(f"Not a source for this output: {source}")
        try:
            self.hub.route(self._route_join, number)
        except ConnectionError as err:
            raise HomeAssistantError(str(err)) from err

    async def async_turn_on(self) -> None:
        if self._loop:
            press, release = cec.key_frames(cec.TO_RECEIVER, "power_on")
            self._cec(press)
            self._cec(release)
            self._cec(cec.SYSTEM_AUDIO_REQUEST + self._address.to_bytes(2, "big"))
        else:
            for frame in self._to_tv(cec.POWER_ON):
                self._cec(frame)
            self._cec(cec.ACTIVE_SOURCE)
        self._assume_power(True)

    def _to_tv(self, frame: bytes) -> list[bytes]:
        """To the TV's address, or to both TV addresses until the TV has been heard."""
        return [cec.to(a, frame) for a in ((self._tv,) if self._tv is not None else cec.TV_ADDRESSES)]

    @property
    def extra_state_attributes(self) -> dict[str, int | bool | None]:
        return {**self._attributes(), "tv_cec_address": self._tv}

    async def async_turn_off(self) -> None:
        if not self._loop:
            for frame in self._to_tv(cec.STANDBY):
                self._cec(frame)
        if self._receiver:
            self._cec(cec.RECEIVER_STANDBY)
        self._assume_power(False)

    async def _key(self, key: str) -> None:
        if self._receiver:
            frames = [cec.key_frames(cec.TO_RECEIVER, key)]
        else:
            frames = [(cec.to(a, p), cec.to(a, r)) for p, r in [cec.key_frames(cec.TO_TV, key)] for a in ((self._tv,) if self._tv is not None else cec.TV_ADDRESSES)]
        for press, release in frames:
            self._cec(press)
            self._cec(release)
        if self._receiver:
            self._cec(cec.GIVE_AUDIO_STATUS)

    async def async_volume_up(self) -> None:
        await self._key("volume_up")

    async def async_volume_down(self) -> None:
        await self._key("volume_down")

    async def async_mute_volume(self, mute: bool) -> None:
        # CEC mute is a toggle, so skip it when the receiver says it is already right
        if not self._receiver or self._attr_is_volume_muted is not mute:
            await self._key("mute")

    def _playback_join(self) -> int:
        """The source being shown, also when it comes through a looped receiver."""
        number = self.hub.analog.get(self._route_join, 0)
        for _ in self._loops:
            if number in self._loops:
                number = self.hub.analog.get(A_ROUTE + self._loops[number], 0)
        if not number or number in self._loops:
            raise ServiceValidationError("This output is not showing a source")
        if number in self._no_cec:
            raise ServiceValidationError(f"{self._sources[number]} can't be controlled over CEC")
        return S_CEC_IN + number


class RouteOnlyOutput(CrestronEntity, MediaPlayerEntity):
    """An output whose card has no CEC: routing only. On while a source is routed to it."""

    _attr_device_class = MediaPlayerDeviceClass.TV
    _attr_supported_features = MediaPlayerEntityFeature.SELECT_SOURCE

    def __init__(self, entry, number: int, name: str) -> None:
        super().__init__(entry, f"output_{number}", name)
        self._number = number
        self._route_join = A_ROUTE + number
        inputs = entry.options.get(CONF_INPUTS, {})
        self._sources = {n: inputs.get(str(n)) or f"Input {n}" for n in range(1, MAX_PORTS + 1)}
        self._selectable = {self._sources[n]: n for n in enabled_inputs(entry)}
        self._attr_source_list = [NO_SOURCE, *self._selectable]

    @property
    def state(self) -> MediaPlayerState:
        return MediaPlayerState.ON if self.hub.analog.get(self._route_join, 0) else MediaPlayerState.IDLE

    @property
    def source(self) -> str:
        return self._sources.get(self.hub.analog.get(self._route_join, 0), NO_SOURCE)

    @property
    def extra_state_attributes(self) -> dict[str, int]:
        return {"matrix_output": self._number}

    @callback
    def _join_changed(self, kind, join, value) -> None:
        if kind is None or (kind == "a" and join == self._route_join):
            self.async_write_ha_state()

    async def async_select_source(self, source: str) -> None:
        number = 0 if source == NO_SOURCE else self._selectable.get(source)
        if number is None:
            raise ServiceValidationError(f"Not a source for this output: {source}")
        try:
            self.hub.route(self._route_join, number)
        except ConnectionError as err:
            raise HomeAssistantError(str(err)) from err


class MatrixSource(CecPlayer):
    """The device plugged into an input."""

    _attr_icon = "mdi:video-input-hdmi"
    _attr_supported_features = MediaPlayerEntityFeature.TURN_ON | MediaPlayerEntityFeature.TURN_OFF

    def __init__(self, entry, number: int, name: str) -> None:
        buttons = [b for b in source_buttons(entry.options, number) if b in PLAYBACK_FEATURES]
        super().__init__(entry, f"input_{number}", name, buttons)
        self._number = number
        self._cec_join = S_CEC_IN + number

    @property
    def extra_state_attributes(self) -> dict[str, int]:
        return {"matrix_input": self._number}

    @callback
    def _ask_power(self, _now=None) -> None:
        if self.hub.connected:
            self.hub.send_serial(self._cec_join, cec.GIVE_SOURCE_POWER, poll=True)
            self._expect_reply()

    @callback
    def _silent(self) -> None:
        """Unplugged, or CEC is switched off on it: the status isn't known."""
        self._power = None
        self.async_write_ha_state()

    @callback
    def _join_changed(self, kind, join, value) -> None:
        if kind is None:
            self._power = None
            self._off_at = 0.0
            self._ask_power()
        elif kind != "s" or join != self._cec_join or len(value) < 2:
            return
        elif value[1] == cec.OP_STANDBY:
            self._assume_power(False)
            return
        elif value[1] == cec.OP_ACTIVE_SOURCE:
            self._set_power(0)
        elif value[1] == cec.OP_REPORT_POWER and len(value) >= 3:
            self._cancel_no_reply()
            if not self._set_power(value[2]):
                return
        else:
            return
        self.async_write_ha_state()

    async def async_turn_on(self) -> None:
        press, release = cec.key_frames(cec.TO_SOURCE, "power_on")
        self._cec(press)
        self._cec(release)
        self._assume_power(True)

    async def async_turn_off(self) -> None:
        self._cec(cec.SOURCE_STANDBY)
        self._assume_power(False)
