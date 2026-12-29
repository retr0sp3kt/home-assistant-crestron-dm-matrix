"""A room's settings in plain words: what happens when it is used, and how each device is reached.

Shown in the room settings before saving, so the effect of each choice can be checked.
"""

from __future__ import annotations

from homeassistant.components.media_player import MediaPlayerEntityFeature as F
from homeassistant.const import ATTR_SUPPORTED_FEATURES, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.loader import async_get_loaded_integration

from .const import (
    CONF_AUDIO_ONLY,
    CONF_INFO_PLAYER,
    CONF_INPUTS,
    CONF_OUTPUTS,
    CONF_SOURCE_PLAYER,
    CONF_TRIM,
    DOMAIN,
    enabled_inputs,
    hardware,
    loops,
    paired_usb,
    shared_usb,
    usb_computers,
    usb_name,
)

CEC = "HDMI-CEC through the matrix"


def how(hass: HomeAssistant, entity_id: str | None) -> str:
    """How Home Assistant reaches a device: the integration behind its player."""
    entry = er.async_get(hass).async_get(entity_id) if entity_id else None
    if entry is None:
        return "not found"
    if entry.platform == DOMAIN:
        return CEC
    try:
        name = async_get_loaded_integration(hass, entry.platform).name
    except Exception:  # noqa: BLE001 - an integration that isn't loaded
        name = entry.platform
    return f"{name} integration"


def name_of(hass: HomeAssistant, entity_id: str | None) -> str:
    state = hass.states.get(entity_id) if entity_id else None
    return state.name if state else (entity_id or "")


def _player(hass: HomeAssistant, entry_id: str, kind: str, number: int) -> str | None:
    return er.async_get(hass).async_get_entity_id("media_player", DOMAIN, f"{entry_id}_{kind}_{number}")


def describe_room(hass: HomeAssistant, entry, entry_id: str, room: dict) -> str:
    """Markdown; entry may be the settings' working copy (options and data)."""
    options, hw = entry.options, hardware(entry)
    inputs = {n: options.get(CONF_INPUTS, {}).get(str(n)) or f"Input {n}" for n in enabled_inputs(entry)}
    outputs = options.get(CONF_OUTPUTS, {})

    def out_name(n: int) -> str:
        name = outputs.get(str(n))
        return f"output {n} ({name})" if name else f"output {n}"

    def in_name(n: int) -> str:
        return inputs.get(n) or f"input {n}"

    room_name = room.get("name") or "The room"
    output = int(room["output"])
    receiver = room.get("receiver") or None
    receiver_name = name_of(hass, receiver)
    displays = {int(o): int(i) for o, i in room.get("displays", {}).items()}
    own = {i for i, o in loops(entry).items() if o == output}
    bypass = [o for o, i in displays.items() if i in own]
    sources = [n for n in inputs if n not in own]
    linked = {int(n): e for n, e in options.get(CONF_SOURCE_PLAYER, {}).items() if e}
    info = {int(n): e for n, e in options.get(CONF_INFO_PLAYER, {}).items() if e}
    trims = {int(n): int(v) for n, v in options.get(CONF_TRIM, {}).items() if int(v) and int(n) in sources}
    audio_only = {int(n) for n, on in options.get(CONF_AUDIO_ONLY, {}).items() if on}
    warnings = []

    def check(entity_id: str | None, what: str) -> None:
        state = hass.states.get(entity_id) if entity_id else None
        if entity_id and state is None:
            warnings.append(f"{what} `{entity_id}` doesn't exist. Pick it again.")
        elif state is not None and state.state == STATE_UNAVAILABLE:
            warnings.append(f"{what} {state.name} is unavailable right now (check the {how(hass, entity_id)}).")

    def display_name(o: int) -> str:
        player = _player(hass, entry_id, "output", o)
        return name_of(hass, player) if player else out_name(o)

    lines = [f"**Turning {room_name} on**"]
    step = 0
    if receiver:
        check(receiver, "The receiver")
        step += 1
        to = f" and switches to its **{room['receiver_source']}** input" if room.get("receiver_source") else ""
        lines.append(f"{step}. **{receiver_name}** turns on{to}, by the {how(hass, receiver)}.")
    for o, i in displays.items():
        step += 1
        keep = " (or keeps the source it has, if it's on direct video)" if o in bypass else ""
        lines.append(f"{step}. The matrix sends **{in_name(i)}** to {out_name(o)}{keep}, and "
                     f"**{display_name(o)}** turns on by {CEC}.")
    step += 1
    lines.append(f"{step}. The source that's already selected is turned on if it's off (see below).")
    if not receiver and not displays:
        lines.append("Nothing else is turned on: add a receiver or a display for that.")

    lines += ["", "**Choosing a source**",
              f"- The matrix switches {out_name(output)} to it; if {room_name} is off, it turns on first."]
    lines.append("- Sources: " + ", ".join(in_name(n) for n in sources) + ".")
    if own:
        lines.append(f"- {', '.join(in_name(n) for n in own)} isn't offered: it's this room's own receiver coming back "
                     "into the matrix.")
    if bypass:
        tv = ", ".join(f"**{display_name(o)}**" for o in bypass)
        lines.append(f"- Video sources are listed twice. *Via receiver*: {tv} shows the receiver's picture. "
                     f"*Direct video*: {tv} takes the source's picture directly, and the receiver still plays the sound.")
    if trims and receiver:
        lines.append("- The receiver volume changes by the difference between the two sources' trims: "
                     + ", ".join(f"{in_name(n)} {v:+d} dB" for n, v in trims.items()) + ".")
    wake, cannot = [], []
    for n in sources:
        entity_id = linked.get(n) or _player(hass, entry_id, "input", n)
        state = hass.states.get(entity_id) if entity_id else None
        if state is not None and state.attributes.get(ATTR_SUPPORTED_FEATURES, 0) & F.TURN_ON:
            wake.append(f"{in_name(n)} (by the {how(hass, entity_id)})")
        else:
            cannot.append(in_name(n))
    if wake:
        lines.append("- A source that's off is turned on: " + ", ".join(wake) + ".")
    if cannot:
        lines.append("- Can't be turned on from here: " + ", ".join(cannot) + ".")

    keyboards = paired_usb(entry)
    for o in [o for o in (output, *displays) if o in keyboards]:
        computers = [in_name(n) for n in sources if n in usb_computers(entry) and keyboards[o] != f"in{n}"]
        lines.append(f"- USB on {usb_name(entry, keyboards[o])} follows {out_name(o)}: "
                     + (f"it controls {', '.join(computers)} while shown, and is disconnected for other sources."
                        if computers else "no source has Use USB ticked yet, so it stays disconnected."))
        if others := [out_name(x) for x in shared_usb(entry).get(keyboards[o], []) if x != o]:
            warnings.append(f"{out_name(o).capitalize()} shares that USB with {', '.join(others)}. The one switched last gets it.")

    lines += ["", "**Volume and mute**"]
    if receiver:
        lines.append(f"- Go to **{receiver_name}**, by the {how(hass, receiver)}.")
        if room.get("sound_modes"):
            lines.append(f"- Sound modes offered: {', '.join(m.title() for m in room['sound_modes'])}.")
    else:
        lines.append("- None: this room has no receiver. Pick one to control the volume.")

    lines += ["", "**Play, pause, next track, browsing**"]
    for n in sources:
        if n in info:
            check(info[n], f"{in_name(n)}'s now-playing player")
            shown = f" What's playing comes from **{name_of(hass, info[n])}**, by the {how(hass, info[n])}."
        else:
            shown = ""
        if n in linked:
            check(linked[n], f"{in_name(n)}'s player")
            lines.append(f"- {in_name(n)}: **{name_of(hass, linked[n])}**, by the {how(hass, linked[n])}.{shown}")
        elif n in hw.inputs and hw.inputs[n].has("cec"):
            lines.append(f"- {in_name(n)}: {CEC} (input {n}).{shown or ' Link its own player on the Inputs page for more.'}")
        else:
            lines.append(f"- {in_name(n)}: none" + (" (audio only)" if n in audio_only else "")
                         + ". Link its own player on the Inputs page to add them.")

    # Mirrors "Turning on", step for step
    lines += ["", f"**Turning {room_name} off**"]
    step = 0
    if receiver:
        step += 1
        lines.append(f"{step}. **{receiver_name}** turns off, by the {how(hass, receiver)}. Its input is left as it is.")
    for o in displays:
        step += 1
        lines.append(f"{step}. **{display_name(o)}** goes to standby by {CEC}. The matrix leaves {out_name(o)} "
                     "on what it shows, so it comes back the same.")
    step += 1
    if receiver or displays:
        lines.append(f"{step}. The source stays on, and the matrix leaves {out_name(output)} on it: another room may "
                     "be using it.")
    else:
        lines.append(f"{step}. The matrix switches {out_name(output)} to nothing. The source stays on.")

    if warnings:
        lines = ["**Check first**", *(f"- ⚠️ {w}" for w in warnings), "", *lines]
    return "\n".join(lines)
