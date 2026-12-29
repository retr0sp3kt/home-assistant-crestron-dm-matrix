"""Setup (port) and options (names, TV HDMI sockets)."""

from __future__ import annotations

from types import SimpleNamespace

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, OptionsFlow
from homeassistant.const import CONF_PORT
from homeassistant.core import callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers.selector import EntitySelector, NumberSelector, SelectSelector

from .cec import parse_physical_address
from .health import read_cards
from .summary import describe_room
from .const import (
    CONF_AUDIO_ONLY,
    CONF_ENABLED_INPUTS,
    CONF_ENABLED_OUTPUTS,
    CONF_INPUTS,
    CONF_LOOP,
    CONF_MATRIX_ADDRESS,
    CONF_OUTPUTS,
    CONF_PAIR_USB,
    CONF_PLAYER_BUTTONS,
    CONF_POLL,
    CONF_RESOLUTION,
    CONF_ROOMS,
    CONF_SOURCE_BUTTONS,
    CONF_INFO_PLAYER,
    CONF_SOURCE_PLAYER,
    CONF_TRIM,
    CONF_TV_ADDRESS,
    CONF_USE_USB,
    DEFAULT_POLL,
    DEFAULT_PORT,
    DOMAIN,
    MAX_PORTS,
    PLAYBACK,
    REMOTE,
    RESOLUTIONS,
    enabled_inputs,
    enabled_outputs,
    hardware,
    loops,
    player_buttons,
    shared_usb,
    source_buttons,
    usb_name,
)

PORT = vol.All(vol.Coerce(int), vol.Range(1024, 65535))


def pick(keys: dict[str, str]) -> SelectSelector:
    return SelectSelector(
        {
            "options": [{"value": key, "label": label} for key, label in keys.items()],
            "multiple": True,
            "mode": "dropdown",
        }
    )


def flatten(user_input) -> dict:
    data = {}
    for key, value in user_input.items():
        data.update(value if isinstance(value, dict) else {key: value})
    return data


def title(*parts) -> str:
    return " · ".join(str(p) for p in parts if p)


def choose(options: dict, multiple: bool = False, custom: bool = False) -> SelectSelector:
    return SelectSelector(
        {
            "options": [{"value": str(k), "label": v} for k, v in options.items()],
            "multiple": multiple,
            "custom_value": custom,
            "mode": "dropdown",
        }
    )


PLAYER = EntitySelector({"domain": "media_player"})
TRIM = NumberSelector({"min": -20, "max": 20, "step": 1, "mode": "box", "unit_of_measurement": "dB"})


def mark(on: bool) -> str:
    """Shown before a section's title so it reads while folded: ✓ enabled, ○ not."""
    return "✓" if on else "○"


class CrestronConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(title="Crestron Matrix", data=user_input)
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required(CONF_PORT, default=DEFAULT_PORT): PORT}),
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return CrestronOptionsFlow()


class CrestronOptionsFlow(OptionsFlow):
    """A menu; each page goes back to it, and nothing is stored until "Save and close".

    Home Assistant's dialogs have no back button, so this is how you move between Inputs and
    Outputs without closing. Pages work on a copy of the options (self._options), so a change on
    one page shows on the other before it's saved. Closing the dialog throws the changes away.
    """

    _options: dict | None = None
    _changed: list[str]

    @property
    def _entry(self):
        # Looks like the config entry to the helpers in const.py, but with the unsaved options
        if self._options is None:
            self._options = dict(self.config_entry.options)
            self._changed = []
        return SimpleNamespace(options=self._options, data=self.config_entry.data)

    async def async_step_init(self, user_input=None):
        if not hardware(self.config_entry).known:
            return self.async_abort(reason="not_described")
        self._entry  # start the copy
        menu = ["inputs", "outputs", "rooms", "health", "save"]
        changed = " and ".join(self._changed)
        shared = self._shared_usb()
        return self.async_show_menu(
            step_id="init",
            menu_options=menu,
            description_placeholders={
                "changes": f"Unsaved changes: {changed}. Choose Save and close to keep them."
                if changed
                else "No unsaved changes.",
                "usb": f"\n\n{shared}" if shared else "",
            },
        )

    def _shared_usb(self) -> str:
        """A warning for each keyboard that several outputs are paired with."""
        names = self._entry.options.get(CONF_OUTPUTS, {})
        return "\n\n".join(
            f"⚠️ {' and '.join(title(f'Output {n}', names.get(str(n), '')) for n in outputs)} share the USB on "
            f"{usb_name(self._entry, keyboard)}. The one switched last gets it."
            for keyboard, outputs in shared_usb(self._entry).items()
        )

    async def async_step_save(self, user_input=None):
        options = dict(self._entry.options)
        options.pop("colour", None)  # left over from 2.0.x
        return self.async_create_entry(data=options)

    async def _back(self, page: str, changes: dict):
        """Keep a page's changes and go back to the menu."""
        if any(self._options.get(k) != v for k, v in changes.items()) and page not in self._changed:
            self._changed.append(page)
        self._options.update(changes)
        return await self.async_step_init()

    async def async_step_inputs(self, user_input=None):
        entry, hw = self._entry, hardware(self.config_entry)
        options = entry.options
        ports = list(hw.inputs)
        names = dict(options.get(CONF_INPUTS, {}))
        enabled = enabled_inputs(entry)
        buttons = {str(n): source_buttons(options, n) for n in ports if hw.inputs[n].has("cec")}
        audio_only = dict(options.get(CONF_AUDIO_ONLY, {}))
        players = dict(options.get(CONF_SOURCE_PLAYER, {}))
        info = dict(options.get(CONF_INFO_PLAYER, {}))
        trims = dict(options.get(CONF_TRIM, {}))
        use_usb = dict(options.get(CONF_USE_USB, {}))
        errors = {}
        if user_input is not None:
            data = flatten(user_input)
            names.update({str(n): data[f"input_{n}"].strip() for n in ports})
            enabled = [n for n in ports if data[f"enabled_{n}"]]
            buttons = {n: data.get(f"buttons_{n}", keys) for n, keys in buttons.items()}
            for n in ports:
                if hw.inputs[n].has("freerun"):
                    audio_only[str(n)] = data[f"audio_only_{n}"]
                use_usb[str(n)] = data.get(f"usb_{n}", use_usb.get(str(n), False))
                trims[str(n)] = int(data.get(f"trim_{n}", 0))
                if data.get(f"player_{n}"):
                    players[str(n)] = data[f"player_{n}"]
                else:
                    players.pop(str(n), None)
                if data.get(f"info_{n}"):
                    info[str(n)] = data[f"info_{n}"]
                else:
                    info.pop(str(n), None)
            if len({names[str(n)] for n in enabled}) == len(enabled):
                chosen = dict(options.get(CONF_ENABLED_INPUTS, {}))
                chosen.update({str(n): n in enabled for n in ports})
                return await self._back(
                    "inputs",
                    {
                        CONF_INPUTS: names,
                        CONF_ENABLED_INPUTS: chosen,
                        CONF_SOURCE_BUTTONS: {**options.get(CONF_SOURCE_BUTTONS, {}), **buttons},
                        CONF_AUDIO_ONLY: audio_only,
                        CONF_SOURCE_PLAYER: players,
                        CONF_INFO_PLAYER: info,
                        CONF_TRIM: {n: v for n, v in trims.items() if v},
                        CONF_USE_USB: {n: True for n, on in use_usb.items() if on},
                    }
                )
            errors["base"] = "duplicate_names"

        schema, placeholders = {}, {}
        looped = loops(entry)  # input -> the output whose receiver comes back on it
        for n in ports:
            port = hw.inputs[n]
            name = names.get(str(n)) or f"Input {n}"
            form = {
                vol.Required(f"enabled_{n}", default=n in enabled): bool,
                vol.Required(f"input_{n}", default=name): str,
            }
            if port.has("cec") and n not in looped:  # a looped receiver is controlled at its output
                form[vol.Required(f"buttons_{n}", default=buttons[str(n)])] = pick({**PLAYBACK, **REMOTE})
            if port.takes_computer and n not in looped:
                form[vol.Required(f"usb_{n}", default=use_usb.get(str(n), False))] = bool
            if port.has("freerun"):
                form[vol.Required(f"audio_only_{n}", default=audio_only.get(str(n), False))] = bool
            form[vol.Optional(f"player_{n}", description={"suggested_value": players.get(str(n))})] = PLAYER
            form[vol.Optional(f"info_{n}", description={"suggested_value": info.get(str(n))})] = PLAYER
            form[vol.Required(f"trim_{n}", default=trims.get(str(n), 0))] = TRIM
            placeholders[f"in_{n}"] = title(
                mark(n in enabled) + f" Input {n}",
                name if name != f"Input {n}" else "",
                port.model,
                f"looped from output {looped[n]}" if n in looped else "",
            )
            schema[vol.Required(f"in_{n}")] = section(vol.Schema(form), {"collapsed": True})
        return self.async_show_form(
            step_id="inputs",
            errors=errors,
            data_schema=vol.Schema(schema),
            description_placeholders=placeholders,
        )

    async def async_step_outputs(self, user_input=None):
        entry, hw = self._entry, hardware(self.config_entry)
        options = entry.options
        ports = list(hw.outputs)
        cec = [n for n in ports if hw.outputs[n].has("cec")]
        names = dict(options.get(CONF_OUTPUTS, {}))
        addresses = dict(options.get(CONF_TV_ADDRESS, {}))
        loops = {k: str(v) for k, v in options.get(CONF_LOOP, {}).items()}
        enabled = enabled_outputs(entry)
        buttons = {str(n): player_buttons(options, n) for n in cec}
        poll = options.get(CONF_POLL, DEFAULT_POLL)
        resolutions = dict(options.get(CONF_RESOLUTION, {}))
        keyboards = {}  # where a keyboard can be -> label
        for k in hw.usb_keyboards():
            port = hw.inputs[int(k[2:])] if k.startswith("in") else hw.outputs[int(k[3:])]
            keyboards[k] = title(usb_name(entry, k), port.model)
        pairs = dict(options.get(CONF_PAIR_USB, {}))
        errors = {}
        if user_input is not None:
            data = flatten(user_input)
            names.update({str(n): data[f"output_{n}"].strip() for n in ports})
            addresses.update({str(n): data[f"address_{n}"].strip() for n in cec})
            loops.update({str(n): data[f"loop_{n}"].strip() or "0" for n in cec})
            enabled = [n for n in ports if data[f"enabled_{n}"]]
            buttons = {n: data.get(f"buttons_{n}", keys) for n, keys in buttons.items()}
            poll = data[CONF_POLL]
            resolutions.update({str(n): int(data[f"resolution_{n}"]) for n in ports if f"resolution_{n}" in data})
            if keyboards:
                pairs.update({str(n): data[f"usb_{n}"] for n in ports})
            if any(not loop.isdecimal() or int(loop) > MAX_PORTS for loop in loops.values()):
                errors["base"] = "bad_loop"
            try:
                for address in addresses.values():
                    parse_physical_address(address)
            except ValueError:
                errors["base"] = "bad_address"
            if not errors:
                chosen = dict(options.get(CONF_ENABLED_OUTPUTS, {}))
                chosen.update({str(n): n in enabled for n in ports})
                return await self._back(
                    "outputs",
                    {
                        CONF_OUTPUTS: names,
                        CONF_TV_ADDRESS: addresses,
                        CONF_LOOP: {n: int(loop) for n, loop in loops.items()},
                        CONF_ENABLED_OUTPUTS: chosen,
                        CONF_PLAYER_BUTTONS: {**options.get(CONF_PLAYER_BUTTONS, {}), **buttons},
                        CONF_POLL: poll,
                        CONF_RESOLUTION: {n: r for n, r in resolutions.items() if r},
                        CONF_PAIR_USB: {n: k for n, k in pairs.items() if k != "none"},
                    }
                )

        schema = {}
        shared = self._shared_usb()
        sharing = {n for outputs in shared_usb(entry).values() for n in outputs}
        placeholders = {"usb": f"\n\n{shared}" if shared else ""}
        for card, outs in hw.output_cards().items():
            form = {}
            for n in outs:
                form[vol.Required(f"enabled_{n}", default=n in enabled)] = bool
                form[vol.Required(f"output_{n}", default=names.get(str(n)) or f"Output {n}")] = str
                if n in cec:
                    form[vol.Required(f"address_{n}", default=addresses.get(str(n), "1"))] = str
                    form[vol.Required(f"loop_{n}", default=loops.get(str(n), "0"))] = str
                    form[vol.Required(f"buttons_{n}", default=buttons[str(n)])] = pick(PLAYBACK)
                if hw.outputs[n].has("scaler"):
                    form[vol.Required(f"resolution_{n}", default=str(resolutions.get(str(n), 0)))] = choose(
                        {"0": "Automatic (match the screen)", **RESOLUTIONS}
                    )
                if keyboards:
                    paired = pairs.get(str(n))
                    form[vol.Required(f"usb_{n}", default=paired if paired in keyboards else "none")] = choose(
                        {"none": "None", **keyboards}
                    )
            span = f"Output {outs[0]}" if len(outs) == 1 else f"Outputs {outs[0]}–{outs[-1]}"
            marks = "".join(mark(n in enabled) for n in outs)  # one per output, in order
            placeholders[f"card_{card}"] = title(
                f"{marks} {span}", hw.outputs[outs[0]].model, "⚠️ shared USB" if sharing.intersection(outs) else ""
            )
            schema[vol.Required(f"card_{card}")] = section(vol.Schema(form), {"collapsed": True})
        schema[vol.Required(CONF_POLL, default=poll)] = vol.All(vol.Coerce(int), vol.Range(0, 3600))
        return self.async_show_form(
            step_id="outputs",
            errors=errors,
            data_schema=vol.Schema(schema),
            description_placeholders=placeholders,
        )

    async def async_step_health(self, user_input=None):
        """The matrix's address, for the network check; tried before it's kept."""
        errors = {}
        address = self._entry.options.get(CONF_MATRIX_ADDRESS, "")
        if user_input is not None:
            address = user_input.get("address", "").strip()
            try:
                if address:
                    await read_cards(address)
            except (OSError, ValueError):
                errors["address"] = "no_matrix"
            else:
                return await self._back("health check", {CONF_MATRIX_ADDRESS: address})
        return self.async_show_form(
            step_id="health",
            errors=errors,
            data_schema=vol.Schema({vol.Optional("address", description={"suggested_value": address}): str}),
        )

    # ---- rooms ----

    def _output_names(self) -> dict[int, str]:
        names = self._entry.options.get(CONF_OUTPUTS, {})
        return {n: title(f"Output {n}", names.get(str(n), "")) for n in enabled_outputs(self._entry)}

    def _input_names(self) -> dict[int, str]:
        names = self._entry.options.get(CONF_INPUTS, {})
        return {n: title(f"Input {n}", names.get(str(n), "")) for n in enabled_inputs(self._entry)}

    async def async_step_rooms(self, user_input=None):
        """Pick a room to change, or add one."""
        rooms = self._entry.options.get(CONF_ROOMS, [])
        if user_input is not None:
            picked = user_input["room"]
            if picked == "back":
                return await self.async_step_init()
            if picked == "new":
                used = {int(r["id"]) for r in rooms}
                self._room = {"id": str(next(i for i in range(1, 1000) if i not in used))}
                return await self.async_step_room()
            self._room = dict(next(r for r in rooms if r["id"] == picked))
            return await self.async_step_room_view()
        outputs = self._output_names()
        choices = {r["id"]: title(r["name"], outputs.get(r["output"], f"Output {r['output']} (disabled)")) for r in rooms}
        choices |= {"new": "Add a room", "back": "Back to the menu"}
        return self.async_show_form(
            step_id="rooms",
            data_schema=vol.Schema({vol.Required("room", default="new" if not rooms else rooms[0]["id"]): choose(choices)}),
        )

    def _summary(self) -> dict:
        return {"room": self._room.get("name") or "New room",
                "summary": describe_room(self.hass, self._entry, self.config_entry.entry_id, self._room)}

    async def async_step_room_view(self, user_input=None):
        """A saved room, in plain words."""
        return self.async_show_menu(
            step_id="room_view", menu_options=["room", "room_delete", "rooms"], description_placeholders=self._summary()
        )

    async def async_step_room_delete(self, user_input=None):
        rooms = self._entry.options.get(CONF_ROOMS, [])
        self._keep_rooms([r for r in rooms if r["id"] != self._room["id"]])
        return await self.async_step_rooms()

    async def async_step_room_review(self, user_input=None):
        """The changed room, in plain words, before keeping it."""
        return self.async_show_menu(
            step_id="room_review", menu_options=["room_keep", "room", "rooms"], description_placeholders=self._summary()
        )

    async def async_step_room_keep(self, user_input=None):
        room = self._room
        rooms = [r for r in self._entry.options.get(CONF_ROOMS, []) if r["id"] != room["id"]]
        rooms.append(room)
        rooms.sort(key=lambda r: int(r["id"]))
        self._keep_rooms(rooms)
        return await self.async_step_rooms()

    def _keep_rooms(self, rooms: list) -> None:
        if self._options.get(CONF_ROOMS) != rooms and "rooms" not in self._changed:
            self._changed.append("rooms")
        self._options[CONF_ROOMS] = rooms

    async def async_step_room(self, user_input=None):
        """Name, output, receiver and displays of one room."""
        room, rooms = self._room, self._entry.options.get(CONF_ROOMS, [])
        cec_outputs = [n for n in enabled_outputs(self._entry) if hardware(self.config_entry).outputs[n].has("cec")]
        errors = {}
        if user_input is not None:
            name = user_input["name"].strip()
            output = int(user_input["output"])
            displays = [int(n) for n in user_input.get("displays", []) if int(n) != output]
            if not name:
                errors["name"] = "no_name"
            elif any(r["name"].casefold() == name.casefold() and r["id"] != room["id"] for r in rooms):
                errors["name"] = "duplicate_room"
            else:
                old = room.get("displays", {})
                room.update(
                    name=name,
                    output=output,
                    receiver=user_input.get("receiver") or "",
                    displays={str(n): old.get(str(n), 0) for n in displays},
                )
                if not room["receiver"]:
                    room["receiver_source"] = ""
                    return await self.async_step_room_displays()
                return await self.async_step_room_receiver()
        schema = {
            vol.Required("name", default=room.get("name", "")): str,
            vol.Required("output", default=str(room.get("output", next(iter(self._output_names()), 1)))): choose(self._output_names()),
            vol.Optional("receiver", description={"suggested_value": room.get("receiver") or None}): PLAYER,
            vol.Optional("displays", default=list(room.get("displays", {}))): choose(
                {n: v for n, v in self._output_names().items() if n in cec_outputs}, multiple=True
            ),
        }
        return self.async_show_form(
            step_id="room",
            data_schema=vol.Schema(schema),
            errors=errors,
            description_placeholders={"room": room.get("name") or "New room"},
        )

    async def async_step_room_receiver(self, user_input=None):
        """Which of the receiver's inputs the room uses."""
        room = self._room
        if user_input is not None:
            room["receiver_source"] = user_input.get("receiver_source") or ""
            room["sound_modes"] = user_input.get("sound_modes", [])
            return await self.async_step_room_displays()
        state = self.hass.states.get(room["receiver"])
        inputs = (state.attributes.get("source_list") if state else None) or []
        modes = (state.attributes.get("sound_mode_list") if state else None) or []
        current = room.get("receiver_source") or None
        chosen = [m for m in room.get("sound_modes", []) if m in modes]
        schema = {
            vol.Optional("receiver_source", description={"suggested_value": current}): choose(
                {s: s for s in [*inputs, *([current] if current and current not in inputs else [])]}, custom=True
            )
        }
        if modes:
            schema[vol.Optional("sound_modes", default=chosen)] = choose({m: m.title() for m in modes}, multiple=True)
        return self.async_show_form(
            step_id="room_receiver",
            data_schema=vol.Schema(schema),
            description_placeholders={"room": room["name"], "receiver": state.name if state else room["receiver"]},
        )

    async def async_step_room_displays(self, user_input=None):
        """The input each extra output gets when the room turns on."""
        room = self._room
        if room["displays"] and user_input is None:
            # Suggest the room's receiver coming back into the matrix (the living room TV gets
            # the Denon's own HDMI output), else nothing
            back = next((i for i, o in loops(self._entry).items() if o == room["output"]), None)
            schema = {
                vol.Required(f"display_{n}", default=str(source or back or next(iter(self._input_names()), 1))): choose(self._input_names())
                for n, source in room["displays"].items()
            }
            return self.async_show_form(
                step_id="room_displays",
                data_schema=vol.Schema(schema),
                description_placeholders={"room": room["name"]},
            )
        if user_input is not None:
            room["displays"] = {n: int(user_input[f"display_{n}"]) for n in room["displays"]}
        return await self.async_step_room_review()
