"""Crestron DM matrix: routing and HDMI-CEC through an RMC3 with a matching program (see PROTOCOL.md)."""

from __future__ import annotations

import asyncio
import logging

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PORT, Platform
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError, ServiceValidationError
from homeassistant.helpers import (
    config_validation as cv,
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
)
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.typing import ConfigType

from .cec import KEYS, TO_SOURCE, TO_TV, key_frames, parse_frame, parse_physical_address
from .const import (
    A_FREE_RUN_OFF,
    A_RESOLUTION,
    A_TV_ADDRESS,
    CONF_AUDIO_ONLY,
    CONF_RESOLUTION,
    CONF_ROOMS,
    CONF_HARDWARE,
    CONF_MATRIX_ADDRESS,
    CONF_TV_ADDRESS,
    D_CARD_IN,
    D_DESCRIBE,
    D_PASSTHROUGH_DISABLE,
    DOMAIN,
    EVENT_CEC,
    MAX_PORTS,
    REMOTE,
    S_CEC_IN,
    S_CEC_OUT,
    S_DESC_IN,
    S_DESC_OUT,
    S_DESC_SYSTEM,
    cec_sources,
    enabled_inputs,
    enabled_outputs,
    hardware,
    source_buttons,
    usb_computers,
)
from .hardware import Hardware
from .health import HealthMonitor
from .hub import CrestronHub
from .usb import UsbRouter

ISSUE_RMC3 = "rmc3_not_connected"
ISSUE_MATRIX = "matrix_not_responding"
NOT_CONNECTED_SECONDS = 600

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.MEDIA_PLAYER,
    Platform.NUMBER,
    Platform.SENSOR,
    Platform.SWITCH,
]
DESCRIBE_QUIET_SECONDS = 2.0  # the description is complete once the lines stop coming
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

PORT_FIELDS = {
    vol.Exclusive("output", "port"): vol.All(vol.Coerce(int), vol.Range(1, MAX_PORTS)),
    vol.Exclusive("input", "port"): vol.All(vol.Coerce(int), vol.Range(1, MAX_PORTS)),
}


def cec_join(data: dict) -> int:
    if "output" in data:
        return S_CEC_OUT + data["output"]
    return S_CEC_IN + data["input"]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions."""

    def send(data: dict, frame: bytes) -> None:
        entries = hass.config_entries.async_loaded_entries(DOMAIN)
        if not entries:
            raise ServiceValidationError("Crestron matrix is not set up")
        hw = hardware(entries[0])
        kind, n = ("output", data["output"]) if "output" in data else ("input", data["input"])
        port = (hw.outputs if kind == "output" else hw.inputs).get(n)
        if port is None or not port.has("cec"):
            raise ServiceValidationError(f"{kind.capitalize()} {n} has no CEC")
        join = cec_join(data)
        try:
            entries[0].runtime_data.send_serial(join, frame)
        except ConnectionError as err:
            raise HomeAssistantError(str(err)) from err

    async def send_cec(call: ServiceCall) -> None:
        try:
            frame = parse_frame(call.data["data"])
        except ValueError as err:
            raise ServiceValidationError(f"Invalid CEC data: {err}") from err
        send(call.data, frame)

    async def send_key(call: ServiceCall) -> None:
        header = TO_TV if "output" in call.data else TO_SOURCE
        press, release = key_frames(header, call.data["key"])
        for n in range(call.data["repeat"]):
            if n:
                await asyncio.sleep(0.4)  # the hub spaces the frames 0.2 s apart
            send(call.data, press)
            send(call.data, release)

    one_port = cv.has_at_least_one_key("output", "input")
    cec_schema = {**PORT_FIELDS, vol.Required("data"): cv.string}
    key_schema = {
        **PORT_FIELDS,
        vol.Required("key"): vol.In(KEYS),
        vol.Optional("repeat", default=1): vol.All(vol.Coerce(int), vol.Range(1, 50)),
    }
    hass.services.async_register(
        DOMAIN, "send_cec", send_cec, vol.All(vol.Schema(cec_schema), one_port)
    )
    hass.services.async_register(
        DOMAIN, "send_key", send_key, vol.All(vol.Schema(key_schema), one_port)
    )
    return True


def remove_disabled(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Drop entities that are switched off. Home Assistant restores their IDs if re-enabled."""
    options, hw = entry.options, hardware(entry)
    if not hw.known:
        return  # nothing described yet (first start of 2.0): keep what's there until it is
    keep = set()
    for n in enabled_outputs(entry):
        keep |= {f"output_{n}", f"output_{n}_card"}
        if hw.outputs[n].has("cec"):
            keep.add(f"output_{n}_cec_passthrough")
        if hw.outputs[n].has("level"):
            keep.add(f"output_{n}_level")
        if hw.outputs[n].has("scaler"):
            keep.add(f"output_{n}_resolution")
    if options.get(CONF_MATRIX_ADDRESS):
        keep.add("network")
    keep |= {f"input_{n}_usb" for n in usb_computers(entry)}
    for n in enabled_inputs(entry):
        keep |= {f"input_{n}_video", f"input_{n}_card"}
    outputs = enabled_outputs(entry)
    rooms = {f"room_{r['id']}" for r in options.get(CONF_ROOMS, []) if r.get("output") in outputs}
    keep |= rooms
    for n in cec_sources(entry):
        keep.add(f"input_{n}")
        keep |= {f"input_{n}_{key}" for key in source_buttons(options, n) if key in REMOTE}
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.unique_id.removeprefix(f"{entry.entry_id}_") not in keep:
            registry.async_remove(entity.entity_id)
    devices = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(devices, entry.entry_id):
        ids = {i for d, i in device.identifiers if d == DOMAIN}
        if any(i.startswith(f"{entry.entry_id}_room_") for i in ids) and not any(i.removeprefix(f"{entry.entry_id}_") in rooms for i in ids):
            devices.async_remove_device(device.id)  # a room that was deleted


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    hub = CrestronHub(entry.data[CONF_PORT])
    entry.runtime_data = hub
    hub.monitor = HealthMonitor(hass, entry)
    remove_disabled(hass, entry)

    hw = hardware(entry)
    described: dict = {"system": "", "in": {}, "out": {}}
    quiet = None

    def free_run(n: int) -> None:
        """Audio only: the card makes its own (black) picture so receivers take the audio."""
        if not hw.inputs.get(n) or not hw.inputs[n].has("freerun") or not hub.connected:
            return
        on = entry.options.get(CONF_AUDIO_ONLY, {}).get(str(n), False)
        hub.set_analog(A_FREE_RUN_OFF + n, 0 if on else 1)

    @callback
    def connected() -> None:
        nonlocal described
        described = {"system": "", "in": {}, "out": {}}
        addresses = entry.options.get(CONF_TV_ADDRESS, {})
        for n in range(1, MAX_PORTS + 1):
            hub.set_analog(A_TV_ADDRESS + n, parse_physical_address(addresses.get(str(n), "1")))
            if n not in enabled_outputs(entry):  # it has no switch to set this
                hub.set_digital(D_PASSTHROUGH_DISABLE + n, False)
        for n in hw.inputs:
            free_run(n)
        resolutions = entry.options.get(CONF_RESOLUTION, {})
        for n, port in hw.outputs.items():
            if port.has("scaler"):
                hub.set_analog(A_RESOLUTION + n, resolutions.get(str(n), 0))
        hub.set_digital(D_DESCRIBE, True)
        hub.set_digital(D_DESCRIBE, False)

    @callback
    def description_done(_now=None) -> None:
        nonlocal quiet
        quiet = None
        new = Hardware(described)
        if not new.known:
            _LOGGER.warning("The RMC3 program did not describe itself; does it follow PROTOCOL.md?")
        elif new != hw:
            _LOGGER.info("Matrix hardware changed, reloading: %s", described)
            hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_HARDWARE: new.as_data()})

    @callback
    def joins(kind: str | None, join: int, value: object) -> None:
        nonlocal quiet
        if kind == "d" and value and D_CARD_IN < join <= D_CARD_IN + MAX_PORTS:
            free_run(join - D_CARD_IN)  # a restarted card forgets the setting
        if kind != "s":
            return
        text = value.decode("latin1", "replace") if isinstance(value, bytes) else ""
        if join == S_DESC_SYSTEM or S_DESC_OUT < join <= S_DESC_IN + MAX_PORTS:
            if join == S_DESC_SYSTEM:
                described["system"] = text
            elif join <= S_DESC_OUT + MAX_PORTS:
                described["out"][str(join - S_DESC_OUT)] = text
            else:
                described["in"][str(join - S_DESC_IN)] = text
            if quiet:
                quiet()
            quiet = async_call_later(hass, DESCRIBE_QUIET_SECONDS, description_done)
            return
        if not value:
            return
        if S_CEC_OUT < join <= S_CEC_OUT + MAX_PORTS:
            port = {"output": join - S_CEC_OUT}
        elif S_CEC_IN < join <= S_CEC_IN + MAX_PORTS:
            port = {"input": join - S_CEC_IN}
        else:
            return
        hass.bus.async_fire(EVENT_CEC, {**port, "data": value.hex(":")})

    @callback
    def stop_waiting() -> None:
        if quiet:
            quiet()

    # Repairs notices for communication problems, so they don't fail silently
    waiting = None

    def problem(issue: str, on: bool) -> None:
        if on:
            ir.async_create_issue(
                hass, DOMAIN, issue, is_fixable=False, severity=ir.IssueSeverity.ERROR, translation_key=issue,
                translation_placeholders={"port": str(hub.port)},
            )
        else:
            ir.async_delete_issue(hass, DOMAIN, issue)

    @callback
    def not_connected(_now=None) -> None:
        nonlocal waiting
        waiting = None
        problem(ISSUE_RMC3, True)

    @callback
    def health(kind: str | None, join: int, value: object) -> None:
        nonlocal waiting
        if kind == "health":
            problem(ISSUE_MATRIX, hub.matrix_ok is False)
        elif kind is None:
            if waiting:
                waiting()
                waiting = None
            if hub.connected:
                problem(ISSUE_RMC3, False)
            else:  # the RMC3 can take several minutes to reconnect after a restart
                waiting = async_call_later(hass, NOT_CONNECTED_SECONDS, not_connected)

    @callback
    def stop_health() -> None:
        if waiting:
            waiting()
        problem(ISSUE_RMC3, False)
        problem(ISSUE_MATRIX, False)

    health(None, 0, None)
    entry.async_on_unload(hub.listen(health))
    entry.async_on_unload(stop_health)

    hub.on_connect = connected
    entry.async_on_unload(hub.listen(joins))
    usb = UsbRouter(hass, hub, entry, hw)
    entry.async_on_unload(hub.listen(usb.joins))
    entry.async_on_unload(usb.stop)
    entry.async_on_unload(stop_waiting)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    try:
        await hub.start()
    except OSError as err:
        await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
        raise ConfigEntryNotReady(f"Cannot listen on port {hub.port}: {err}") from err
    hub.monitor.start()
    entry.async_on_unload(hub.monitor.stop)
    entry.async_on_unload(entry.add_update_listener(_reload))
    return True


async def _reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if ok := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.stop()
    return ok
