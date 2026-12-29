"""End-to-end check of room players: real Home Assistant core, the simulated RMC3 from e2e_v2_test,
and a fake integration ("fakeav") with two receiver zones and a Sonos that record what they're told.

    python e2e_rooms_test.py <empty work dir>
"""

import asyncio
import pathlib
import sys

from homeassistant.exceptions import ServiceValidationError

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from ha_boot import boot  # noqa: E402
from e2e_v2_test import HOME, PORT, FakeRmc3, sections  # noqa: E402

OPTIONS = {
    "inputs": {"9": "Google TV", "12": "AV Receiver", "13": "Sonos"},
    "outputs": {"1": "Denon", "2": "Living Room TV", "6": "Office Speakers"},
    "enabled_inputs": {str(n): n in (9, 12, 13) for n in range(1, 33)},
    "enabled_outputs": {str(n): n in (1, 2, 6) for n in range(1, 33)},
    "receiver_input": {"1": 12},  # the Denon's HDMI output comes back on input 12
    "tv_address": {"1": "1", "2": "1"},
    "poll_seconds": 0,
    "audio_only": {"13": True},  # the Sonos: no picture of its own
}

FAKEAV = {
    "manifest.json": '{"domain": "fakeav", "name": "Fake AV", "version": "1.0", "codeowners": [], '
    '"documentation": "", "requirements": [], "dependencies": [], "iot_class": "local_push"}',
    "__init__.py": """
from homeassistant.helpers.discovery import async_load_platform

async def async_setup(hass, config):
    hass.data["fakeav_calls"] = []
    hass.async_create_task(async_load_platform(hass, "media_player", "fakeav", {}, config))
    return True
""",
    "media_player.py": """
from homeassistant.components.media_player import MediaPlayerEntity, MediaPlayerEntityFeature as F, MediaPlayerState as S

class Fake(MediaPlayerEntity):
    _attr_should_poll = False

    def __init__(self, hass, name, features, state, **attrs):
        self._calls = hass.data["fakeav_calls"]
        self._attr_name = name
        self._attr_unique_id = name
        self._attr_supported_features = features
        self._attr_state = state
        for key, value in attrs.items():
            setattr(self, f"_attr_{key}", value)

    def _log(self, service, **data):
        self._calls.append((self.entity_id, service, data))
        self.async_write_ha_state()

    async def async_turn_on(self):
        self._attr_state = S.ON; self._log("turn_on")
    async def async_turn_off(self):
        self._attr_state = S.OFF; self._log("turn_off")
    async def async_select_source(self, source):
        self._attr_source = source; self._log("select_source", source=source)
    async def async_set_volume_level(self, volume):
        self._attr_volume_level = volume; self._log("volume_set", volume=volume)
    async def async_mute_volume(self, mute):
        self._attr_is_volume_muted = mute; self._log("volume_mute", mute=mute)
    async def async_volume_up(self):
        self._log("volume_up")
    async def async_media_play(self):
        self._attr_state = S.PLAYING; self._log("media_play")
    async def async_media_pause(self):
        self._attr_state = S.PAUSED; self._log("media_pause")
    async def async_media_next_track(self):
        self._log("media_next_track")
    async def async_media_play_pause(self):
        self._log("media_play_pause")
    async def async_media_seek(self, position):
        self._log("media_seek", position=position)
    async def async_set_shuffle(self, shuffle):
        self._attr_shuffle = shuffle; self._log("shuffle_set", shuffle=shuffle)
    async def async_set_repeat(self, repeat):
        self._attr_repeat = repeat; self._log("repeat_set", repeat=str(repeat))
    async def async_play_media(self, media_type, media_id, **kwargs):
        self._log("play_media", media_type=str(media_type), media_id=media_id)
    async def async_browse_media(self, media_content_type=None, media_content_id=None):
        from homeassistant.components.media_player import BrowseMedia
        return BrowseMedia(title="Sonos favourites", media_class="directory", media_content_id="favs",
                           media_content_type="favorites", can_play=False, can_expand=True, children=[])
    async def async_select_sound_mode(self, sound_mode):
        self._attr_sound_mode = sound_mode; self._log("select_sound_mode", sound_mode=sound_mode)

ZONE = F.TURN_ON | F.TURN_OFF | F.SELECT_SOURCE | F.VOLUME_SET | F.VOLUME_STEP | F.VOLUME_MUTE
SOURCES = ["DM", "DM Analog", "TV Audio"]

async def async_setup_platform(hass, config, add, discovery_info=None):
    add([
        Fake(hass, "Main zone", ZONE | F.SELECT_SOUND_MODE, S.OFF, source_list=SOURCES, volume_level=0.5, is_volume_muted=False,
             sound_mode_list=["STEREO", "MOVIE", "MUSIC", "PURE DIRECT"], sound_mode="STEREO"),
        Fake(hass, "Zone 2", ZONE, S.OFF, source_list=SOURCES, volume_level=0.4, is_volume_muted=False),
        Fake(hass, "Streamer", F.TURN_ON | F.TURN_OFF | F.PLAY | F.PAUSE, S.OFF, assumed_state=True),
        Fake(hass, "Streamer Cast", F.PLAY | F.PAUSE, S.IDLE, app_name="YouTube"),
        Fake(hass, "Sonos", F.PLAY | F.PAUSE | F.NEXT_TRACK | F.VOLUME_SET | F.SEEK | F.SHUFFLE_SET | F.REPEAT_SET
             | F.PLAY_MEDIA | F.BROWSE_MEDIA, S.PLAYING,
             media_title="So What", media_artist="Miles Davis", media_album_name="Kind of Blue",
             media_duration=545, media_position=60, shuffle=False, repeat="off"),
    ])
""",
}


async def main(work):
    cfg = pathlib.Path(work)
    for name, text in FAKEAV.items():
        path = cfg / "custom_components" / "fakeav" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text.strip() + "\n", encoding="utf-8")
    hass = await boot(work)
    from homeassistant.helpers import device_registry as dr, entity_registry as er
    from homeassistant.setup import async_setup_component

    fails = []

    def ok(name, cond, got=""):
        print(("PASS " if cond else "FAIL ") + name, "" if cond else got)
        if not cond:
            fails.append(name)

    async def wait_for(cond, seconds=10):
        for _ in range(int(seconds / 0.1)):
            if cond():
                return True
            await asyncio.sleep(0.1)
        return cond()

    async def call(service, entity_id, **data):
        await hass.services.async_call("media_player", service, {"entity_id": entity_id, **data}, blocking=True)
        await asyncio.sleep(0.5)

    def state(entity_id):
        return hass.states.get(entity_id)

    assert await async_setup_component(hass, "fakeav", {})
    calls = hass.data["fakeav_calls"]
    ok("fake receivers and Sonos are up", await wait_for(lambda: all(state(e) for e in ("media_player.main_zone", "media_player.zone_2", "media_player.sonos")), 10),
       sorted(hass.states.async_entity_ids("media_player")))

    flow = await hass.config_entries.flow.async_init("crestron_matrix", context={"source": "user"})
    entry = (await hass.config_entries.flow.async_configure(flow["flow_id"], {"port": PORT}))["result"]
    hass.config_entries.async_update_entry(entry, options=OPTIONS)
    await asyncio.sleep(1)
    rmc = FakeRmc3(HOME)
    await rmc.connect()
    keeper = asyncio.create_task(rmc.keep_connected())
    ok("described and reconnected", await wait_for(lambda: rmc.connections == 2 and entry.runtime_data.connected and "hardware" in entry.data, 15),
       rmc.connections)
    await asyncio.sleep(4)

    # ---- settings: link the Sonos's player, add the two rooms ----
    o = await hass.config_entries.options.async_init(entry.entry_id)
    ok("menu has Rooms", o["menu_options"] == ["inputs", "outputs", "rooms", "health", "save"], o["menu_options"])
    o = await hass.config_entries.options.async_configure(o["flow_id"], {"next_step_id": "inputs"})
    sec = sections(o)
    ok("every input can link a source player", all(f"player_{s[3:]}" in [f["name"] for f in sec[s]["schema"]] for s in sec), list(sec))
    submit = {s: {f["name"]: f.get("default") for f in sec[s]["schema"] if "default" in f} for s in sec}
    submit["in_13"]["player_13"] = "media_player.sonos"
    submit["in_9"]["player_9"] = "media_player.streamer"
    ok("every input can also take a now-playing player", all(f"info_{s[3:]}" in [f["name"] for f in sec[s]["schema"]] for s in sec), list(sec))
    submit["in_9"]["info_9"] = "media_player.streamer_cast"
    submit["in_13"]["trim_13"] = 6  # the Sonos is quieter than the rest
    o = await hass.config_entries.options.async_configure(o["flow_id"], submit)
    ok("back to the menu", o["type"] == "menu", o)

    o = await hass.config_entries.options.async_configure(o["flow_id"], {"next_step_id": "rooms"})
    ok("rooms page offers Add a room", o["step_id"] == "rooms", o)
    o = await hass.config_entries.options.async_configure(o["flow_id"], {"room": "new"})
    ok("new room form", o["step_id"] == "room" and "delete" not in [f["name"] for f in sections(o).values()], o.get("step_id"))
    o = await hass.config_entries.options.async_configure(
        o["flow_id"], {"name": "Office", "output": "6", "receiver": "media_player.zone_2", "displays": []}
    )
    receiver_inputs = [x["value"] for x in sections(o)["receiver_source"]["selector"]["select"]["options"]]
    ok("receiver step lists the zone's inputs", o["step_id"] == "room_receiver" and receiver_inputs == ["DM", "DM Analog", "TV Audio"], receiver_inputs)
    o = await hass.config_entries.options.async_configure(o["flow_id"], {"receiver_source": "DM Analog"})
    summary = o.get("description_placeholders", {}).get("summary", "")
    print(summary)
    ok("office shown in plain words before keeping", o.get("step_id") == "room_review"
       and o["menu_options"] == ["room_keep", "room", "rooms"], o.get("step_id"))
    ok("summary says what turns on, by what, and where volume and playback go",
       "**Zone 2** turns on and switches to its **DM Analog** input, by the Fake AV integration" in summary
       and "switches output 6" in summary and "Go to **Zone 2**" in summary
       and "Sonos: **Sonos**, by the Fake AV integration" in summary
       and "Google TV: **Streamer**, by the Fake AV integration. What's playing comes from **Streamer Cast**" in summary and "Sonos +6 dB" in summary, summary)
    o = await hass.config_entries.options.async_configure(o["flow_id"], {"next_step_id": "room_keep"})
    ok("office kept, back to the rooms list", o.get("step_id") == "rooms"
       and any(x["label"].startswith("Office") for x in sections(o)["room"]["selector"]["select"]["options"]), o.get("step_id"))
    o = await hass.config_entries.options.async_configure(o["flow_id"], {"room": "new"})
    bad = await hass.config_entries.options.async_configure(o["flow_id"], {"name": "office", "output": "1", "displays": []})
    ok("duplicate room name refused", bad.get("errors") == {"name": "duplicate_room"}, bad.get("errors"))
    o = await hass.config_entries.options.async_configure(
        o["flow_id"], {"name": "Living room", "output": "1", "receiver": "media_player.main_zone", "displays": ["2"]}
    )
    modes = [x["value"] for x in sections(o)["sound_modes"]["selector"]["select"]["options"]]
    ok("main zone's sound modes offered to tick", modes == ["STEREO", "MOVIE", "MUSIC", "PURE DIRECT"], modes)
    o = await hass.config_entries.options.async_configure(o["flow_id"], {"receiver_source": "DM", "sound_modes": ["STEREO", "MOVIE"]})
    ok("displays step suggests the receiver's own output (input 12) for the TV",
       o["step_id"] == "room_displays" and sections(o)["display_2"].get("default") == "12", sections(o).get("display_2"))
    ok("no bypass setting: it comes from the loop", "bypass" not in sections(o), list(sections(o)))
    o = await hass.config_entries.options.async_configure(o["flow_id"], {"display_2": "12"})
    summary = o.get("description_placeholders", {}).get("summary", "")
    print(summary)
    ok("living room summary: TV gets the receiver's output, direct video explained, sound modes",
       "sends **AV Receiver** to output 2" in summary and "*Direct video*" in summary
       and "Sound modes offered: Stereo, Movie" in summary and "AV Receiver isn't offered" in summary
       and "goes to standby by HDMI-CEC through the matrix" in summary, summary)
    off = summary.split("**Turning Living room off**")[-1]
    ok("off section mirrors on: numbered, receiver, then TV, then the source",
       off.index("1. **Main zone** turns off, by the Fake AV integration") < off.index("2. **")
       < off.index("3. The source stays on"), off)
    o = await hass.config_entries.options.async_configure(o["flow_id"], {"next_step_id": "room_keep"})
    o = await hass.config_entries.options.async_configure(o["flow_id"], {"room": "back"})
    o = await hass.config_entries.options.async_configure(o["flow_id"], {"next_step_id": "save"})
    ok("saved", o["type"] == "create_entry", o)
    rooms = entry.options["rooms"]
    ok("rooms stored", [(r["name"], r["output"], r["receiver"], r["receiver_source"], r["displays"]) for r in rooms] == [
        ("Office", 6, "media_player.zone_2", "DM Analog", {}),
        ("Living room", 1, "media_player.main_zone", "DM", {"2": 12}),
    ], rooms)
    ok("reconnects after saving", await wait_for(lambda: rmc.connections == 3 and entry.runtime_data.connected, 10), rmc.connections)
    await asyncio.sleep(1)

    office, living = "media_player.office", "media_player.living_room"
    ok("a player per room, named after the room", state(office) is not None and state(living) is not None,
       sorted(hass.states.async_entity_ids("media_player")))
    devices = {d.name for d in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)}
    ok("each room is its own device", {"Office", "Living room"} <= devices, devices)
    ok("office is off while its zone is off", state(office).state == "off", state(office).state)
    ok("living room: video sources twice, audio-only once, never its own receiver",
       state(living).attributes["source_list"] == ["Google TV (via receiver)", "Google TV (direct video)", "Sonos"],
       state(living).attributes["source_list"])
    ok("office (no bypass) lists plain names", state(office).attributes["source_list"] == ["Google TV", "AV Receiver", "Sonos"],
       state(office).attributes["source_list"])
    ok("sound modes: living room shows the ticked ones, office none",
       state(living).attributes.get("sound_mode_list") == ["STEREO", "MOVIE"] and "sound_mode_list" not in state(office).attributes,
       (state(living).attributes.get("sound_mode_list"), state(office).attributes.get("sound_mode_list")))
    ok("office can pick the living room receiver's output", "AV Receiver" in state(office).attributes["source_list"], state(office).attributes["source_list"])

    # ---- office ----
    calls.clear()
    await call("select_source", office, source="Sonos")
    ok("picking a source routes it", rmc.ain.get(6) == 13, rmc.ain.get(6))
    ok("and turns the room on: zone on, then its input", calls[:2] == [("media_player.zone_2", "turn_on", {}), ("media_player.zone_2", "select_source", {"source": "DM Analog"})], calls)
    s = state(office)
    ok("shows the Sonos playing, with the song", s.state == "playing" and s.attributes.get("media_title") == "So What" and s.attributes.get("media_artist") == "Miles Davis",
       (s.state, s.attributes))
    ok("switching to the Sonos (+6) turned the zone up 6 steps", ("media_player.zone_2", "volume_set", {"volume": 0.46}) in calls
       and s.attributes.get("volume_level") == 0.46, (calls, s.attributes.get("volume_level")))
    calls.clear()
    await call("media_pause", office)
    await call("volume_set", office, volume_level=0.3)
    await call("volume_mute", office, is_volume_muted=True)
    ok("the Sonos (no on/off) isn't sent turn on", not any(c[0] == "media_player.sonos" and c[1] == "turn_on" for c in calls), calls)
    ok("pause goes to the Sonos, volume and mute to the zone", calls == [
        ("media_player.sonos", "media_pause", {}),
        ("media_player.zone_2", "volume_set", {"volume": 0.3}),
        ("media_player.zone_2", "volume_mute", {"mute": True}),
    ], calls)
    from homeassistant.components.media_player import MediaPlayerEntityFeature as F
    feats = F(state(office).attributes["supported_features"])
    ok("office offers the Sonos's seek, shuffle, repeat, browse and play media",
       all(f in feats for f in (F.SEEK, F.SHUFFLE_SET, F.REPEAT_SET, F.PLAY_MEDIA, F.BROWSE_MEDIA)), feats)
    ok("and shows its track length, position and shuffle", state(office).attributes.get("media_duration") == 545
       and state(office).attributes.get("media_position") == 60 and state(office).attributes.get("shuffle") is False, state(office).attributes)
    calls.clear()
    await call("shuffle_set", office, shuffle=True)
    await call("repeat_set", office, repeat="all")
    await call("media_seek", office, seek_position=120)
    await call("play_media", office, media_content_type="music", media_content_id="favs/1")
    ok("shuffle, repeat, seek and play media go to the Sonos", calls == [
        ("media_player.sonos", "shuffle_set", {"shuffle": True}),
        ("media_player.sonos", "repeat_set", {"repeat": "all"}),
        ("media_player.sonos", "media_seek", {"position": 120}),
        ("media_player.sonos", "play_media", {"media_type": "music", "media_id": "favs/1"}),
    ], calls)
    browsed = await hass.data["media_player"].get_entity(office).async_browse_media()
    ok("browsing the room browses the Sonos", browsed.title == "Sonos favourites", browsed.title)
    ok("living room on Google TV doesn't offer the Sonos's extras", F.SHUFFLE_SET not in F(state(living).attributes["supported_features"]),
       state(living).attributes.get("source"))
    ok("room follows: paused, volume 0.3, muted", state(office).state == "paused" and state(office).attributes.get("volume_level") == 0.3
       and state(office).attributes.get("is_volume_muted") is True, state(office))

    # ---- living room ----
    calls.clear()
    rmc.serials.clear()
    await call("turn_on", living)
    ok("turning on: main zone on and to DM, and the selected streamer woken", calls == [
        ("media_player.main_zone", "turn_on", {}), ("media_player.main_zone", "select_source", {"source": "DM"}),
        ("media_player.streamer", "turn_on", {})], calls)
    ok("TV output 2 gets the receiver's output (12)", rmc.ain.get(2) == 12, rmc.ain.get(2))
    ok("TV turned on over CEC (Image View On on output 2)", await wait_for(lambda: (34, b"\x40\x04") in rmc.serials, 3), rmc.serials)
    await hass.services.async_call("media_player", "turn_off", {"entity_id": "media_player.streamer"}, blocking=True)
    calls.clear()
    await call("select_source", living, source="Google TV")
    ok("picking the streamer turns it on (it was off)", ("media_player.streamer", "turn_on", {}) in calls and state("media_player.streamer").state == "on", calls)
    calls.clear()
    await call("select_source", living, source="Google TV (direct video)")
    ok("and not again once it's on", not any(c[1] == "turn_on" and c[0] == "media_player.streamer" for c in calls), calls)
    await call("select_source", living, source="Google TV (via receiver)")
    ok("plain name still works: Google TV to the Denon, TV keeps the Denon's output",
       rmc.ain.get(1) == 9 and rmc.ain.get(2) == 12 and state(living).attributes["source"] == "Google TV (via receiver)",
       (rmc.ain.get(1), rmc.ain.get(2), state(living).attributes["source"]))
    await call("select_source", living, source="Google TV (direct video)")
    ok("direct video: Google TV to the Denon and straight to the TV",
       rmc.ain.get(1) == 9 and rmc.ain.get(2) == 9 and state(living).attributes["source"] == "Google TV (direct video)",
       (rmc.ain.get(1), rmc.ain.get(2), state(living).attributes["source"]))
    await call("turn_off", living)
    await call("turn_on", living)
    ok("turning back on keeps direct video", rmc.ain.get(2) == 9 and state(living).attributes["source"] == "Google TV (direct video)",
       (rmc.ain.get(2), state(living).attributes["source"]))
    await call("select_source", living, source="Google TV (via receiver)")
    ok("via receiver: the TV goes back to the Denon's output", rmc.ain.get(2) == 12 and state(living).attributes["source"] == "Google TV (via receiver)",
       (rmc.ain.get(2), state(living).attributes["source"]))
    calls.clear()
    await call("select_source", living, source="Sonos")
    await call("select_source", living, source="Google TV (via receiver)")
    ok("trim: Google TV -> Sonos up 6, and back down 6", [c for c in calls if c[1] == "volume_set"] == [
        ("media_player.main_zone", "volume_set", {"volume": 0.56}), ("media_player.main_zone", "volume_set", {"volume": 0.5})],
       [c for c in calls if c[1] == "volume_set"])
    calls.clear()
    await call("select_sound_mode", living, sound_mode="MOVIE")
    ok("sound mode goes to the main zone and shows", calls == [("media_player.main_zone", "select_sound_mode", {"sound_mode": "MOVIE"})]
       and state(living).attributes.get("sound_mode") == "MOVIE", (calls, state(living).attributes.get("sound_mode")))
    try:
        await hass.services.async_call("media_player", "select_sound_mode", {"entity_id": living, "sound_mode": "PURE DIRECT"}, blocking=True)
        ok("unticked sound mode refused", False, "no error")
    except ServiceValidationError:
        ok("unticked sound mode refused", True)
    calls.clear()
    await call("media_play", living)
    ok("play goes to the linked streamer", calls == [("media_player.streamer", "media_play", {})], calls)
    calls.clear()
    await call("media_pause", living)
    ok("pause goes to it as pause", calls == [("media_player.streamer", "media_pause", {})], calls)
    ok("room copies the streamer's assumed state (card shows play and pause)", state(living).attributes.get("assumed_state") is True, state(living).attributes)
    from homeassistant.components.media_player import MediaPlayerState as S
    cast = hass.data["media_player"].get_entity("media_player.streamer_cast")
    cast._attr_state, cast._attr_media_title, cast._attr_media_artist = S.PLAYING, "Vines", "DiverseMultiverse"
    cast._attr_media_duration, cast._attr_media_position = 1617, 30
    cast.async_write_ha_state()
    await hass.async_block_till_done()
    a = state(living).attributes
    ok("now playing from the Cast player: title, channel, app, progress, playing",
       state(living).state == "playing" and a.get("media_title") == "Vines" and a.get("media_artist") == "DiverseMultiverse"
       and a.get("app_name") == "YouTube" and a.get("media_duration") == 1617, (state(living).state, a))
    ok("and the card gets one matching play/pause button (no assumed state)", not a.get("assumed_state"), a.get("assumed_state"))
    calls.clear()
    await call("media_pause", living)
    ok("buttons still go to the streamer's own player", calls == [("media_player.streamer", "media_pause", {})], calls)
    cast._attr_state, cast._attr_media_title = S.IDLE, None
    cast.async_write_ha_state()
    await hass.async_block_till_done()
    ok("but not with the Sonos on, which reports its state", not state(office).attributes.get("assumed_state"), state(office).attributes.get("assumed_state"))
    calls.clear()
    await call("media_play_pause", living)
    await call("media_play_pause", living)
    ok("play/pause is passed on as a toggle each time (not just play)",
       calls == [("media_player.streamer", "media_play_pause", {})] * 2, calls)
    ok("same source in both rooms is simply shared", rmc.ain.get(6) == 13, rmc.ain.get(6))
    calls.clear()
    rmc.serials.clear()
    await call("turn_off", living)
    ok("turning off: main zone off, TV standby, routes left alone",
       calls == [("media_player.main_zone", "turn_off", {})] and await wait_for(lambda: (34, b"\x40\x36") in rmc.serials, 3) and rmc.ain.get(1) == 9,
       (calls, rmc.serials, rmc.ain.get(1)))
    try:
        await hass.services.async_call("media_player", "select_source", {"entity_id": living, "source": "AV Receiver"}, blocking=True)
        ok("a room can't pick its own receiver", False, "no error")
    except ServiceValidationError:
        ok("a room can't pick its own receiver", True)

    # ---- communication problems ----
    from homeassistant.exceptions import HomeAssistantError
    from homeassistant.helpers import issue_registry as ir

    async def error_of(service, entity_id, **data):
        try:
            await hass.services.async_call("media_player", service, {"entity_id": entity_id, **data}, blocking=True)
        except HomeAssistantError as err:
            return str(err)
        return None

    rmc.offline = True
    message = await error_of("select_source", office, source="Google TV")
    print("matrix offline:", message)
    ok("matrix not answering: the room says so, naming the output and source",
       message is not None and message.startswith("Office: ") and "didn't switch output 6 (Office Speakers) to Google TV" in message
       and "matrix is powered and on the network" in message, message)
    ok("and a Repairs notice is raised", ir.async_get(hass).async_get_issue("crestron_matrix", "matrix_not_responding") is not None)
    rmc.offline = False
    message = await error_of("select_source", office, source="Google TV")  # a real change the matrix confirms
    ok("matrix answering again: no error, notice gone", message is None
       and ir.async_get(hass).async_get_issue("crestron_matrix", "matrix_not_responding") is None, message)

    zone2 = hass.data["media_player"].get_entity("media_player.zone_2")
    zone2._attr_available = False
    zone2.async_write_ha_state()
    message = await error_of("volume_up", office)
    print("receiver unavailable:", message)
    ok("receiver unavailable: plain message naming it and its integration",
       message == "Office: Zone 2 is unavailable, so it couldn't turn up. Check the Fake AV integration.", message)
    zone2._attr_available = True
    zone2.async_write_ha_state()

    # ---- delete the office ----
    o = await hass.config_entries.options.async_init(entry.entry_id)
    o = await hass.config_entries.options.async_configure(o["flow_id"], {"next_step_id": "rooms"})
    office_id = next(r["id"] for r in rooms if r["name"] == "Office")
    o = await hass.config_entries.options.async_configure(o["flow_id"], {"room": office_id})
    ok("picking a room shows what it does first", o.get("step_id") == "room_view"
       and o["menu_options"] == ["room", "room_delete", "rooms"] and "**Turning Office on**" in o["description_placeholders"]["summary"],
       o.get("step_id"))
    o = await hass.config_entries.options.async_configure(o["flow_id"], {"next_step_id": "room_delete"})
    ok("deleted, back to the rooms list without it", o.get("step_id") == "rooms"
       and not any(x["label"].startswith("Office") for x in sections(o)["room"]["selector"]["select"]["options"]), o.get("step_id"))
    o = await hass.config_entries.options.async_configure(o["flow_id"], {"room": "back"})
    o = await hass.config_entries.options.async_configure(o["flow_id"], {"next_step_id": "save"})
    ok("reconnects after deleting", await wait_for(lambda: rmc.connections == 4 and entry.runtime_data.connected, 10), rmc.connections)
    await asyncio.sleep(1)
    ok("office player and device gone, living room kept",
       er.async_get(hass).async_get_entity_id("media_player", "crestron_matrix", f"{entry.entry_id}_room_{office_id}") is None
       and "Office" not in {d.name for d in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)}
       and state(living) is not None,
       {d.name for d in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)})

    keeper.cancel()
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_stop()
    print(f"\n{'ALL PASS' if not fails else f'{len(fails)} FAILED: ' + ', '.join(fails)}")
    return not fails


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(main(sys.argv[1])) else 1)
