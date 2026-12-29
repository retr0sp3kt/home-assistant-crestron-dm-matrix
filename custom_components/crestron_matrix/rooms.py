"""Room players: one media player per room, built from the matrix and the room's other devices.

A room is set up on the Rooms settings page:
- output: the matrix output its sources are routed to (office: 6, living room: 1);
- receiver (optional): the player that powers the room's sound and sets its volume, such as a
  Denon zone, and the input to switch it to ("DM Analog");
- displays (optional): other outputs to turn on with the room, each fed a fixed input (the
  living room TV on output 2, fed the Denon's own HDMI output on input 12).

Sources are the matrix inputs, by name. An input can be linked to the source's own player (the
Sonos's, the Google TV's): the room then shows what it plays and sends play and pause to it.
Without a link, play and pause go over CEC through the input's own matrix player, if it has one.

AV bypass, automatic: when the room's receiver is wired back into the matrix (a loop), every extra
output that shows that loop input (the TV) can take the source directly instead. Each video source
is then offered twice: "Google TV (via receiver)", and
"Google TV (direct video)", which goes to the receiver for sound and straight to the TV for the
picture. Audio-only sources are offered once. The plain name ("Google TV") still works: via receiver.
Which one is on is read from the routes, so a change made elsewhere shows correctly.

Sound modes (optional): the room offers the receiver's sound modes that were ticked for it.

Volume trim, per input (Inputs page): evens out sources that are louder or quieter. Switching
source moves the receiver volume by the difference between the two trims; on a Denon one step in
Home Assistant (0.01) is 1 dB.
"""

from __future__ import annotations

import asyncio

from homeassistant.components.media_player import (
    DOMAIN as MEDIA_PLAYER_DOMAIN,
    MediaPlayerEntity,
    MediaPlayerEntityFeature as F,
    MediaPlayerState,
)
from homeassistant.const import ATTR_ENTITY_ID, ATTR_SUPPORTED_FEATURES, STATE_OFF, STATE_UNAVAILABLE
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.event import async_track_state_change_event

from .summary import how
from .const import (
    A_ROUTE,
    CONF_OUTPUTS,
    CONF_AUDIO_ONLY,
    CONF_INFO_PLAYER,
    CONF_INPUTS,
    CONF_ROOMS,
    CONF_SOURCE_PLAYER,
    CONF_TRIM,
    DOMAIN,
    enabled_inputs,
    enabled_outputs,
    loops,
)

MEDIA_PLAYERS = MEDIA_PLAYER_DOMAIN  # hass.data key of the media player entity component
NO_SOURCE = "None"
KNOWS_PLAYBACK = (MediaPlayerState.PLAYING, MediaPlayerState.PAUSED, MediaPlayerState.BUFFERING)
VIA = " (via receiver)"
DIRECT = " (direct video)"
PLAYBACK = F.PLAY | F.PAUSE | F.STOP | F.NEXT_TRACK | F.PREVIOUS_TRACK
# Everything else the source's own player can do, offered by the room while that source is on
FROM_SOURCE = PLAYBACK | F.SEEK | F.SHUFFLE_SET | F.REPEAT_SET | F.PLAY_MEDIA | F.BROWSE_MEDIA
VOLUME = F.VOLUME_SET | F.VOLUME_STEP | F.VOLUME_MUTE
# How a failed step is described: "<device> couldn't <verb>"
VERBS = {
    "turn_on": "turn on", "turn_off": "turn off", "select_source": "switch input", "volume_set": "change volume",
    "volume_up": "turn up", "volume_down": "turn down", "volume_mute": "mute", "select_sound_mode": "change sound mode",
}
# What the room copies from the source's own player while that source is on
MEDIA = ("media_title", "media_artist", "media_album_name", "media_content_type", "app_name")


def room_entities(entry) -> list["RoomPlayer"]:
    outputs = enabled_outputs(entry)
    return [RoomPlayer(entry, room) for room in entry.options.get(CONF_ROOMS, []) if room.get("output") in outputs]


def player_for(hass: HomeAssistant, entry, kind: str, number: int) -> str | None:
    """The entity ID of this integration's player for a port, whatever it was renamed to."""
    return er.async_get(hass).async_get_entity_id("media_player", DOMAIN, f"{entry.entry_id}_{kind}_{number}")


class RoomPlayer(MediaPlayerEntity):
    _attr_has_entity_name = True
    _attr_name = None  # the entity is named after its device, the room
    _attr_should_poll = False

    def __init__(self, entry, room: dict) -> None:
        self._entry = entry
        self.hub = entry.runtime_data
        self._room = room
        self._output = room["output"]
        self._route_join = A_ROUTE + self._output
        self._receiver = room.get("receiver") or None
        self._receiver_source = room.get("receiver_source") or None
        self._displays = {int(out): inp for out, inp in room.get("displays", {}).items()}
        self._sound_modes = list(room.get("sound_modes", [])) if self._receiver else []
        self._attr_sound_mode_list = self._sound_modes or None
        self._attr_unique_id = f"{entry.entry_id}_room_{room['id']}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{entry.entry_id}_room_{room['id']}")},
            name=room["name"],
            manufacturer="Crestron",
            model="Room",
        )
        names = entry.options.get(CONF_INPUTS, {})
        own_loop = {i for i, o in loops(entry).items() if o == self._output}  # the receiver's own output
        # Screens that normally show the receiver's output can take a source directly instead
        self._bypass = [o for o, i in self._displays.items() if i in own_loop]
        self._names = {n: names.get(str(n)) or f"Input {n}" for n in enabled_inputs(entry)}
        self._sources = {self._names[n]: n for n in enabled_inputs(entry) if n not in own_loop}
        self._attr_source_list = list(self._sources)
        self._direct, self._via = {}, {}
        if self._bypass:
            audio_only = {int(n) for n, on in entry.options.get(CONF_AUDIO_ONLY, {}).items() if on}
            video = {name: n for name, n in self._sources.items() if n not in audio_only}
            self._via = {name + VIA: n for name, n in video.items()}
            self._direct = {name + DIRECT: n for name, n in video.items()}
            self._attr_source_list = [
                x for name, n in self._sources.items() for x in ((name + VIA, name + DIRECT) if name in video else (name,))
            ]
        self._linked = {int(n): e for n, e in entry.options.get(CONF_SOURCE_PLAYER, {}).items() if e}
        # "Now playing from": what's playing comes from here instead (the Google TV's Cast player)
        self._info = {int(n): e for n, e in entry.options.get(CONF_INFO_PLAYER, {}).items() if e}
        self._trim = {int(n): int(v) for n, v in entry.options.get(CONF_TRIM, {}).items()}
        self._output_names = entry.options.get(CONF_OUTPUTS, {})
        self._problems: list[str] | None = None  # collected during turn on / off / source changes
        self._routed: dict[int, int] = {}

    # ---- keeping up with the matrix and the room's devices ----

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.hub.listen(self._join_changed))
        watched = {e for e in (self._receiver, *self._linked.values(), *self._info.values()) if e}
        if watched:
            self.async_on_remove(async_track_state_change_event(self.hass, list(watched), self._changed))

    @callback
    def _join_changed(self, kind, join, value) -> None:
        if kind is None or (kind == "a" and join in (self._route_join, *(A_ROUTE + o for o in self._bypass))):
            self.async_write_ha_state()

    @callback
    def _changed(self, event: Event) -> None:
        self.async_write_ha_state()

    def _state(self, entity_id: str | None):
        return self.hass.states.get(entity_id) if entity_id else None

    @property
    def available(self) -> bool:
        return self.hub.connected

    @property
    def _input(self) -> int:
        return self.hub.analog.get(self._route_join, 0)

    @property
    def _source_player(self):
        """Where what's playing comes from: the input's "now playing from" player, else its own player."""
        return self._state(self._info.get(self._input) or self._linked.get(self._input))

    @property
    def _control(self) -> str | None:
        """Where play and pause go: the source's own player, else its CEC player here."""
        return self._linked.get(self._input) or player_for(self.hass, self._entry, "input", self._input)

    # ---- what the room shows ----

    @property
    def state(self) -> MediaPlayerState:
        receiver = self._state(self._receiver)
        if self._receiver:
            if receiver is None or receiver.state in (STATE_OFF, STATE_UNAVAILABLE):
                return MediaPlayerState.OFF
        elif not self._input:
            return MediaPlayerState.OFF
        source = self._source_player
        if source is not None and source.state in (MediaPlayerState.PLAYING, MediaPlayerState.PAUSED, MediaPlayerState.BUFFERING):
            return MediaPlayerState(source.state)
        return MediaPlayerState.ON

    @property
    def bypassed(self) -> bool:
        return bool(self._bypass and self._input) and all(
            self.hub.analog.get(A_ROUTE + o, 0) == self._input for o in self._bypass
        )

    @property
    def source(self) -> str | None:
        name = self._names.get(self._input, NO_SOURCE if not self._input else f"Input {self._input}")
        if name + VIA in self._via:
            return name + (DIRECT if self.bypassed else VIA)
        return name

    @property
    def sound_mode(self) -> str | None:
        receiver = self._state(self._receiver)
        return receiver.attributes.get("sound_mode") if receiver and self._sound_modes else None

    @property
    def volume_level(self) -> float | None:
        receiver = self._state(self._receiver)
        return receiver.attributes.get("volume_level") if receiver else None

    @property
    def is_volume_muted(self) -> bool | None:
        receiver = self._state(self._receiver)
        return receiver.attributes.get("is_volume_muted") if receiver else None

    def _media(self, key: str):
        source = self._source_player
        return source.attributes.get(key) if source is not None and self.state != MediaPlayerState.OFF else None

    @property
    def media_title(self):
        return self._media("media_title")

    @property
    def media_artist(self):
        return self._media("media_artist")

    @property
    def media_album_name(self):
        return self._media("media_album_name")

    @property
    def media_content_type(self):
        return self._media("media_content_type")

    @property
    def app_name(self):
        return self._media("app_name")

    @property
    def entity_picture(self) -> str | None:
        return self._media("entity_picture")

    @property
    def media_duration(self):
        return self._media("media_duration")

    @property
    def media_position(self):
        return self._media("media_position")

    @property
    def media_position_updated_at(self):
        return self._media("media_position_updated_at")

    @property
    def shuffle(self):
        return self._media("shuffle")

    @property
    def repeat(self):
        return self._media("repeat")

    @property
    def supported_features(self) -> F:
        features = F.TURN_ON | F.TURN_OFF | F.SELECT_SOURCE
        if self._receiver:
            features |= VOLUME
        if self._sound_modes:
            features |= F.SELECT_SOUND_MODE
        control = self._state(self._control)
        if control is not None:
            features |= F(control.attributes.get(ATTR_SUPPORTED_FEATURES, 0)) & FROM_SOURCE
        return features

    @property
    def assumed_state(self) -> bool:
        """Copied from the source's player: a player that can't tell whether it is playing (the
        Google TV's) says so, and Home Assistant's card then shows separate play and pause
        buttons instead of guessing one from the state."""
        source = self._source_player
        if source is not None and self._input in self._info and source.state in KNOWS_PLAYBACK:
            return False  # the now-playing player knows, so the card can show the right button
        control = self._state(self._control)
        return bool(control and control.attributes.get("assumed_state"))

    @property
    def extra_state_attributes(self) -> dict:
        return {
            "matrix_output": self._output,
            "receiver": self._receiver,
            "source_player": self._linked.get(self._input),
            "now_playing_from": self._info.get(self._input),
            "bypass": self.bypassed,
        }

    # ---- what the room does ----

    def _out(self, n: int) -> str:
        name = self._output_names.get(str(n))
        return f"output {n} ({name})" if name else f"output {n}"

    def _problem(self, text: str, err: Exception | None = None) -> None:
        """During a room action, note it and carry on with the other devices; otherwise fail now."""
        if self._problems is not None:
            self._problems.append(text)
            return
        raise HomeAssistantError(f"{self._room['name']}: {text}") from err

    async def _call(self, service: str, entity_id: str | None, **data) -> None:
        if not entity_id:
            return
        verb = VERBS.get(service, service.replace("_", " "))
        state = self._state(entity_id)
        if state is None:
            return self._problem(f"{entity_id} doesn't exist any more, so it couldn't {verb}. Pick it again in "
                                 "the room's settings.")
        if state.state == STATE_UNAVAILABLE:
            return self._problem(f"{state.name} is unavailable, so it couldn't {verb}. Check the "
                                 f"{how(self.hass, entity_id)}.")
        try:
            await self.hass.services.async_call(
                "media_player", service, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True, context=self._context
            )
        except HomeAssistantError as err:
            self._problem(f"{state.name} couldn't {verb}: {err}", err)

    def _route(self, output: int, source: int) -> None:
        try:
            self.hub.route(A_ROUTE + output, source)
        except ConnectionError as err:
            return self._problem(str(err), err)
        if self._problems is not None:
            self._routed[output] = source

    async def _run(self, steps) -> None:
        """Do every step, check the matrix took the routes, then report what failed in one message."""
        self._problems, self._routed = [], {}
        try:
            await steps()
            routed = list(self._routed.items())
            done = await asyncio.gather(*(self.hub.confirm(A_ROUTE + o, i) for o, i in routed))
            missed = [f"{self._out(o)} to {self._names.get(i, 'nothing' if not i else f'input {i}')}"
                      for (o, i), ok in zip(routed, done) if not ok]
            if missed and self.hub.connected:
                self._problems.append(
                    f"the matrix didn't switch {', '.join(missed)}. The RMC3 is connected, but the matrix isn't "
                    "answering it: check that the matrix is powered and on the network."
                )
        finally:
            problems, self._problems, self._routed = self._problems, None, {}
        if problems:
            raise HomeAssistantError(f"{self._room['name']}: " + " ".join(
                p[0].upper() + p[1:] + ("" if p.endswith(".") else ".") for p in dict.fromkeys(problems)
            ))

    async def async_turn_on(self) -> None:
        async def steps():
            await self._power_on()
            await self._wake(self._input)  # the source that's already selected (the streamer)

        await self._run(steps)

    async def _power_on(self) -> None:
        bypassed = self.bypassed
        await self._call("turn_on", self._receiver)
        if self._receiver and self._receiver_source:
            await self._call("select_source", self._receiver, source=self._receiver_source)
        for output, source in self._displays.items():
            if not (output in self._bypass and bypassed):  # a bypassed TV keeps its source
                self._route(output, source)
            await self._call("turn_on", player_for(self.hass, self._entry, "output", output))

    async def async_turn_off(self) -> None:
        async def steps():
            # The route is left alone: another room may be playing the same source
            await self._call("turn_off", self._receiver)
            for output in self._displays:
                await self._call("turn_off", player_for(self.hass, self._entry, "output", output))
            if not self._receiver and not self._displays:
                self._route(self._output, 0)

        await self._run(steps)

    async def async_select_source(self, source: str) -> None:
        direct = source in self._direct
        number = self._direct.get(source) or self._via.get(source) or self._sources.get(source)
        if number is None:
            raise ServiceValidationError(f"Not a source for this room: {source}")
        before = self._input

        async def steps():
            if self.state == MediaPlayerState.OFF:
                await self._power_on()  # not waking the old source: the new one is woken below
            self._route(self._output, number)
            await self._retrim(before, number)
            for output in self._bypass:
                # Direct: the TV takes the source itself; otherwise it goes back to the receiver's output
                self._route(output, number if direct else self._displays[output])
            await self._wake(number)

        await self._run(steps)

    async def _retrim(self, before: int, after: int) -> None:
        """Move the receiver volume by the difference between the two sources' trims."""
        change = self._trim.get(after, 0) - self._trim.get(before, 0)
        volume = self.volume_level
        if change and before != after and volume is not None:
            await self._call("volume_set", self._receiver, volume_level=round(min(1.0, max(0.0, volume + change / 100)), 3))

    async def _wake(self, number: int) -> None:
        """Turn the source on if its player says it's off and can be turned on (a Sonos can't)."""
        if not number:
            return
        entity_id = self._linked.get(number) or player_for(self.hass, self._entry, "input", number)
        source = self._state(entity_id)
        if source is not None and source.state == STATE_UNAVAILABLE and number in self._linked:
            return self._problem(f"{source.name} is unavailable, so it couldn't be turned on. Check the "
                                 f"{how(self.hass, entity_id)}.")
        if source is not None and source.state == STATE_OFF and source.attributes.get(ATTR_SUPPORTED_FEATURES, 0) & F.TURN_ON:
            await self._call("turn_on", entity_id)

    async def async_select_sound_mode(self, sound_mode: str) -> None:
        if sound_mode not in self._sound_modes:
            raise ServiceValidationError(f"Not a sound mode for this room: {sound_mode}")
        await self._call("select_sound_mode", self._receiver, sound_mode=sound_mode)

    async def async_set_volume_level(self, volume: float) -> None:
        await self._call("volume_set", self._receiver, volume_level=volume)

    async def async_volume_up(self) -> None:
        await self._call("volume_up", self._receiver)

    async def async_volume_down(self) -> None:
        await self._call("volume_down", self._receiver)

    async def async_mute_volume(self, mute: bool) -> None:
        await self._call("volume_mute", self._receiver, is_volume_muted=mute)

    async def _playback(self, service: str, **data) -> None:
        if not self._control:
            raise ServiceValidationError(f"{self.source} can't be controlled from here")
        await self._call(service, self._control, **data)

    async def async_media_play(self) -> None:
        await self._playback("media_play")

    async def async_media_pause(self) -> None:
        await self._playback("media_pause")

    async def async_media_seek(self, position: float) -> None:
        await self._playback("media_seek", seek_position=position)

    async def async_set_shuffle(self, shuffle: bool) -> None:
        await self._playback("shuffle_set", shuffle=shuffle)

    async def async_set_repeat(self, repeat) -> None:
        await self._playback("repeat_set", repeat=repeat)

    async def async_play_media(self, media_type: str, media_id: str, **kwargs) -> None:
        extra = {k: v for k, v in kwargs.items() if k in ("enqueue", "announce", "extra") and v is not None}
        await self._playback("play_media", media_content_type=media_type, media_content_id=media_id, **extra)

    async def async_browse_media(self, media_content_type=None, media_content_id=None):
        """The source player's own media library."""
        player = self.hass.data[MEDIA_PLAYERS].get_entity(self._control) if self._control else None
        if player is None:
            raise HomeAssistantError(f"{self.source} has no media to browse")
        return await player.async_browse_media(media_content_type, media_content_id)

    async def async_media_play_pause(self) -> None:
        # Passed on as a toggle: players such as the Google TV's only say "on", so the room
        # can't tell whether it is playing; the source's own player decides
        await self._playback("media_play_pause")

    async def async_media_stop(self) -> None:
        await self._playback("media_stop")

    async def async_media_next_track(self) -> None:
        await self._playback("media_next_track")

    async def async_media_previous_track(self) -> None:
        await self._playback("media_previous_track")
