"""End-to-end check: real Home Assistant core <-> simulated RMC3.

    python e2e_v2_test.py <empty work dir>

The simulated RMC3 answers the describe pulse with the lines from fixtures/home_ports.json, which
is the port report written by the RMC3 program builder for a real matrix. The XSIG codec here is written
separately from the integration's, so a shared mistake can't hide.
"""

import asyncio
import json
import os
import pathlib
import sys

from homeassistant.exceptions import ServiceValidationError

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from ha_boot import SRC, boot  # noqa: E402  (shared Home Assistant start-up)

PORT = int(os.environ.get("TEST_PORT", 26386))  # a port each lets the tests run side by side
HOME = json.loads((pathlib.Path(__file__).parent / "fixtures" / "home_ports.json").read_text())
D = 512  # on/off joins follow the 512 analog/text joins
DESCRIBE = D + 97

# What the integration held as 1.4.1 (v1), to check it carries over
V1_OPTIONS = {
    "inputs": {"9": "Google TV", "12": "Apple TV", "13": "Sonos", "20": "Xbox"},
    "outputs": {"1": "Living Room TV", "6": "Office Speakers"},
    "enabled_inputs": {str(n): n <= 13 for n in range(1, 33)},
    "enabled_outputs": {str(n): n <= 8 for n in range(1, 33)},
    "receiver_input": {"1": 0},
    "tv_address": {"1": "2"},
    "poll_seconds": 0,
}


class FakeRmc3:
    """XSIG endpoint of the v2 program: routes, card status, descriptions, CEC replies."""

    def __init__(self, ports):
        self.ports = ports
        self.ain, self.serials, self.digital_log = {}, [], []
        self.route_fb = {1: 9}
        self.usb_fb, self.usb_log = {}, []  # USB route join -> input; what was commanded
        self.offline = False  # the matrix behind the RMC3 stops answering (routes, CEC)
        self.connections = 0
        self.closed = asyncio.Event()

    async def connect(self):
        self.r, self.w = await asyncio.open_connection("127.0.0.1", PORT)
        self.connections += 1
        self.closed.clear()
        self.task = asyncio.create_task(self.run())

    async def keep_connected(self):
        """Like the RMC3's TCP client: reconnect when Home Assistant drops the connection."""
        while True:
            await self.closed.wait()
            await asyncio.sleep(0.3)
            try:
                await self.connect()
            except OSError:
                await asyncio.sleep(0.3)

    def analog(self, join, v):
        bits, val = f"{join - 1:010b}", f"{v:016b}"
        raw = "11" + val[:2] + "0" + bits[:3] + "0" + bits[3:] + "0" + val[2:9] + "0" + val[9:]
        self.w.write(int(raw, 2).to_bytes(4, "big"))

    def digital(self, join, on):
        bits = f"{join - 1:012b}"
        self.w.write(int("10" + ("0" if on else "1") + bits[:5] + "0" + bits[5:], 2).to_bytes(2, "big"))

    def serial(self, join, data):
        bits = f"{join - 1:010b}"
        self.w.write(int("11001" + bits[:3] + "0" + bits[3:], 2).to_bytes(2, "big") + data + b"\xff")

    def describe(self):
        self.serial(385, self.ports["system"].encode())
        for n, p in self.ports["out"].items():
            self.serial(128 + int(n), p["text"].encode())
        for n, p in self.ports["in"].items():
            self.serial(160 + int(n), p["text"].encode())

    async def run(self):
        try:
            await self._run()
        except (asyncio.IncompleteReadError, ConnectionError):
            self.closed.set()

    async def _run(self):
        while True:
            b0 = (await self.r.readexactly(1))[0]
            if b0 == 0xFD:
                for o, s in self.route_fb.items():
                    self.analog(o, s)
                for j, s in self.usb_fb.items():
                    self.analog(j, s)
                self.digital(D + 9, True)  # video on input 9
                for n, p in self.ports["in"].items():
                    if "online" in p["features"]:
                        self.digital(D + 32 + int(n), True)
                for n, p in self.ports["out"].items():
                    if "online" in p["features"]:
                        self.digital(D + 64 + int(n), True)
                continue
            b1 = (await self.r.readexactly(1))[0]
            if b0 >> 6 == 0b10:
                join, on = ((b0 & 0x1F) << 7 | b1) + 1, not (b0 >> 5 & 1)
                self.digital_log.append((join, on))
                if join == DESCRIBE and on:
                    self.describe()
            elif b0 >> 3 == 0b11001:
                data = (await self.r.readuntil(b"\xff"))[:-1]
                join = ((b0 & 7) << 7 | b1) + 1
                self.serials.append((join, data))
                if data == b"\x40\x8f" and join in (33, 38):  # TVs on outputs 1 and 6 say "on"
                    self.serial(join, b"\x04\x90\x00")
                if data == b"\x4e\x8f" and join == 35:  # the TV on output 3 took address 14
                    self.serial(join, b"\xe4\x90\x00")
            else:
                b2, b3 = await self.r.readexactly(2)
                v = (b0 >> 4 & 3) << 14 | b2 << 7 | b3
                join = ((b0 & 7) << 7 | b1) + 1
                self.ain[join] = v
                if join <= 32 and self.offline:
                    pass
                elif join <= 32:
                    self.route_fb[join] = v
                    self.analog(join, v)
                elif 400 < join <= 464:
                    self.usb_log.append((join, v))
                    if self.usb_fb.get(join, 0) != v:
                        self.usb_fb[join] = v
                        self.analog(join, v)
                elif 464 < join <= 496:  # the scaler: 0 matches the screen (1280x1024 here)
                    w, h, hz = {0: (1280, 1024, 60), 6: (800, 600, 60)}.get(v, (1, 1, 1))
                    for base, x in ((256, w), (288, h), (320, hz)):
                        self.analog(base + join - 464, x)
                elif 192 < join <= 256:
                    self.analog(join, v)  # the card reports its level / picture settings back


def sections(form):
    try:
        from voluptuous_serialize import convert
    except ImportError:
        from probatio import to_field_list as convert  # newer Home Assistant
    from homeassistant.helpers import config_validation as cv
    return {x["name"]: x for x in convert(form["data_schema"], custom_serializer=cv.custom_serializer)}


async def main(work):
    hass = await boot(work)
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

    def ids(prefix=""):
        return sorted(e for e in hass.states.async_entity_ids() if e.split(".")[1].startswith(f"rack_{prefix}") or prefix in e)

    words = json.loads((SRC / "crestron_matrix/translations/en.json").read_text(encoding="utf-8"))["options"]["step"]

    # ---- 1. existing (v1) install: settings carried over, nothing known about the cards yet ----
    flow = await hass.config_entries.flow.async_init("crestron_matrix", context={"source": "user"})
    entry = (await hass.config_entries.flow.async_configure(flow["flow_id"], {"port": PORT}))["result"]
    hass.config_entries.async_update_entry(entry, options={**V1_OPTIONS, "colour": {"13": [0, 255, 0]}})  # as 2.0.x left it
    await asyncio.sleep(1)
    ok("loads with no description yet", entry.state.value == "loaded", entry.state)
    ok("no entities before the program describes itself", not hass.states.async_entity_ids(), hass.states.async_entity_ids())
    from homeassistant.helpers import entity_registry as er
    reg = er.async_get(hass)
    reg.async_get_or_create("media_player", "crestron_matrix", f"{entry.entry_id}_output_32", config_entry=entry)
    reg.async_get_or_create("number", "crestron_matrix", f"{entry.entry_id}_input_13_free_run_pattern", config_entry=entry)  # 2.0.x
    await hass.config_entries.async_reload(entry.entry_id)
    await asyncio.sleep(0.5)
    ok("1.4.1 entities kept until the description arrives", reg.async_get_entity_id("media_player", "crestron_matrix", f"{entry.entry_id}_output_32") is not None)
    o = await hass.config_entries.options.async_init(entry.entry_id)
    ok("settings explain what to do before the description", o.get("reason") == "not_described", o)

    # ---- 2. the RMC3 connects: describe, learn, reload once ----
    rmc = FakeRmc3(HOME)
    await rmc.connect()
    keeper = asyncio.create_task(rmc.keep_connected())
    ok("describe pulse sent on connect", await wait_for(lambda: (DESCRIBE, True) in rmc.digital_log and (DESCRIBE, False) in rmc.digital_log), rmc.digital_log[-5:])
    learned = await wait_for(lambda: entry.data.get("hardware", {}).get("system", "").startswith("v=1;matrix=DM-MD32x32"), 8)
    ok("hardware saved in the entry", learned, entry.data)
    ok("reconnects after the reload", await wait_for(lambda: rmc.connections == 2 and entry.runtime_data.connected, 10), rmc.connections)
    await asyncio.sleep(4)  # second description arrives and matches: must not reload again
    ok("2.0.x free-run pattern entity removed", er.async_get(hass).async_get_entity_id("number", "crestron_matrix", f"{entry.entry_id}_input_13_free_run_pattern") is None)
    ok("entities of empty slots removed once described", er.async_get(hass).async_get_entity_id("media_player", "crestron_matrix", f"{entry.entry_id}_output_32") is None)
    ok("settles: no second reload", rmc.connections == 2 and entry.state.value == "loaded", (rmc.connections, entry.state))

    states = hass.states.async_entity_ids()
    by_domain = lambda d: sorted(e for e in states if e.startswith(d + "."))
    players = by_domain("media_player")
    P = next(p for p in players if p.endswith("output_1")).split(".")[1][: -len("output_1")]  # entity ID prefix
    ok("a player per output with a card (8) and per CEC input (1-6, 9-12)", len(players) == 18, players)
    ok("no player for SDI inputs 7, 8 or BNC 13", not any(p.endswith(("input_7", "input_8", "input_13")) for p in players), players)
    numbers = by_domain("number")
    ok("level on HDO outputs 1-6 only, nothing else", sorted(n.split("_matrix_")[1] for n in numbers) ==
       sorted(f"output_{n}_level" for n in range(1, 7)), numbers)
    ok("passthrough switch on all 8 CEC outputs", len(by_domain("switch")) == 8, by_domain("switch"))
    ok("card sensors for 13 inputs + 8 outputs, video for 13", len(by_domain("binary_sensor")) == 13 + 21, len(by_domain("binary_sensor")))
    ok("names carried over from 1.4.1", hass.states.get(f"media_player.{P}output_6").attributes.get("friendly_name", "").endswith("Office Speakers"),
       hass.states.get(f"media_player.{P}output_6"))
    from homeassistant.helpers import device_registry as dr
    dev = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)[0]
    ok("device shows the reported matrix model", dev.model == "DM-MD32x32 / RMC3", dev.model)

    # ---- 3. settings pages: one section per card, titled with the model, only supported fields ----
    o = await hass.config_entries.options.async_init(entry.entry_id)
    o = await hass.config_entries.options.async_configure(o["flow_id"], {"next_step_id": "inputs"})
    sec = sections(o)
    ok("inputs: a section per card, empty slots hidden", sorted(sec, key=lambda s: int(s[3:])) == [f"in_{n}" for n in range(1, 14)], list(sec))
    ph = o["description_placeholders"]
    ok("input titles carry a mark, name and model", ph["in_13"] == "✓ Input 13 · Sonos · DMC-VID-BNC" and ph["in_1"] == "✓ Input 1 · DMC-4K-C", ph)
    fields = {s: [f["name"] for f in sec[s]["schema"]] for s in sec}
    ok("no buttons on non-CEC inputs", fields["in_7"] == ["enabled_7", "input_7", "player_7", "info_7", "trim_7"] and "buttons_9" in fields["in_9"], fields["in_7"])
    ok("audio only (no colour) only on the free-run input",
       fields["in_13"] == ["enabled_13", "input_13", "audio_only_13", "player_13", "info_13", "trim_13"] and
       not any("audio_only" in f for s, fs in fields.items() if s != "in_13" for f in fs), fields["in_13"])
    ok("every input field has a label", all(set(fs) <= set(words["inputs"]["sections"][s]["data"]) for s, fs in fields.items()))
    ok("sections start folded", all(not x["expanded"] for x in sec.values()))
    submit = {s: {f["name"]: f.get("default") for f in sec[s]["schema"] if "default" in f} for s in sec}
    submit["in_13"].update({"audio_only_13": True})
    res = await hass.config_entries.options.async_configure(o["flow_id"], submit)
    ok("inputs page goes back to the menu", res["type"] == "menu" and "save" in res["menu_options"], res)
    ok("menu says inputs are unsaved", "inputs" in res["description_placeholders"]["changes"], res["description_placeholders"])
    ok("nothing stored before Save and close", "audio_only" not in entry.options or entry.options["audio_only"] != {"13": True}, entry.options.get("audio_only"))
    # Outputs in the same dialog: switch output 8 off and check the folded title shows it
    o = await hass.config_entries.options.async_configure(o["flow_id"], {"next_step_id": "outputs"})
    fo = sections(o)
    poll = fo["poll_seconds"].get("default")
    submit_out = {s: {f["name"]: f.get("default") for f in fo[s]["schema"]} for s in fo if s.startswith("card_")}
    submit_out["card_39"]["enabled_8"] = False
    loop_was = submit_out["card_39"]["loop_7"]
    submit_out["card_39"]["loop_7"] = "11"  # a receiver on output 7 comes back on input 11
    res = await hass.config_entries.options.async_configure(o["flow_id"], {**submit_out, "poll_seconds": poll})
    ok("outputs page goes back to the menu too", res["type"] == "menu" and res["description_placeholders"]["changes"].startswith("Unsaved changes: inputs and outputs"), res["description_placeholders"])
    o = await hass.config_entries.options.async_configure(o["flow_id"], {"next_step_id": "inputs"})
    f11 = [f["name"] for f in sections(o)["in_11"]["schema"]]
    ok("looped input: no Buttons, title says why", "buttons_11" not in f11 and o["description_placeholders"]["in_11"].endswith("· looped from output 7") and "buttons_10" in [f["name"] for f in sections(o)["in_10"]["schema"]],
       (f11, o["description_placeholders"]["in_11"]))
    back = {s: {f["name"]: f.get("default") for f in sections(o)[s]["schema"] if "default" in f} for s in sections(o)}
    res = await hass.config_entries.options.async_configure(o["flow_id"], back)
    ok("saving a looped input keeps its stored buttons", res["type"] == "menu", res)
    o = await hass.config_entries.options.async_configure(o["flow_id"], {"next_step_id": "outputs"})
    ok("folded output title marks each output (8 off, not saved yet)", o["description_placeholders"]["card_39"] == "✓○ Outputs 7–8 · DMC-4K-CO-HD", o["description_placeholders"]["card_39"])
    submit_out["card_39"]["enabled_8"] = True
    submit_out["card_39"]["loop_7"] = loop_was
    await hass.config_entries.options.async_configure(o["flow_id"], {**submit_out, "poll_seconds": poll})
    res = await hass.config_entries.options.async_configure(o["flow_id"], {"next_step_id": "save"})
    ok("Save and close stores it all", res["type"] == "create_entry", res)
    ok("settings for empty slots kept (input 20)", entry.options["inputs"].get("20") == "Xbox", entry.options["inputs"])
    ok("audio only saved, old colour setting dropped", entry.options["audio_only"] == {"13": True} and "colour" not in entry.options, entry.options)

    ok("reconnects after saving", await wait_for(lambda: rmc.connections == 3 and entry.runtime_data.connected, 10), rmc.connections)
    ok("audio only: free-run turned on", await wait_for(lambda: rmc.ain.get(224 + 13) == 0), rmc.ain.get(237))
    rmc.ain.pop(224 + 13, None)
    rmc.digital(D + 32 + 13, False); rmc.digital(D + 32 + 13, True)  # BNC card restarts
    ok("free-run re-sent when the card comes back online", await wait_for(lambda: rmc.ain.get(224 + 13) == 0, 3), rmc.ain.get(237))
    ok("nothing sent to inputs without free-run", not any(224 < j <= 256 and j != 237 for j in rmc.ain), sorted(j for j in rmc.ain if j > 224))
    ok("no pattern or colour sent", not any(256 < j <= 384 for j in rmc.ain), sorted(j for j in rmc.ain if j > 256))

    o = await hass.config_entries.options.async_init(entry.entry_id)
    o = await hass.config_entries.options.async_configure(o["flow_id"], {"next_step_id": "outputs"})
    sec = sections(o)
    ph = o["description_placeholders"]
    ok("outputs: a section per card, in pairs", [s for s in sec if s.startswith("card_")] == ["card_33", "card_35", "card_37", "card_39"], list(sec))
    ok("output titles show a mark per output, the pair and model", ph["card_37"] == "✓✓ Outputs 5–6 · DMC-4K-HDO" and ph["card_39"] == "✓✓ Outputs 7–8 · DMC-4K-CO-HD", ph)
    fields = {s: [f["name"] for f in sec[s]["schema"]] for s in sec if s.startswith("card_")}
    ok("both outputs of a card in its section", [f for f in fields["card_37"] if f.startswith("output_")] == ["output_5", "output_6"], fields["card_37"])
    ok("Resolution on scaler outputs only, automatic by default",
       [s for s in fields if any(f.startswith("resolution_") for f in fields[s])] == ["card_33", "card_35", "card_37"]
       and next(f for f in sec["card_35"]["schema"] if f["name"] == "resolution_3")["default"] == "0", fields)
    ok("every output field has a label", all(set(fs) <= set(words["outputs"]["sections"][s]["data"]) for s, fs in fields.items()))
    hass.config_entries.options.async_abort(o["flow_id"])

    # ---- 4. controls ----
    async def call(domain, service, **data):
        await hass.services.async_call(domain, service, data, blocking=True)
        await asyncio.sleep(0.5)

    await call("number", "set_value", entity_id=f"number.{P}output_6_level", value=40)
    ok("level 40 % sent as 26214 of 65535", rmc.ain.get(192 + 6) == 26214, rmc.ain.get(198))
    size = lambda n: (s := hass.states.get(f"sensor.{P}output_{n}_resolution")) and s.state
    ok("no resolution chosen: every scaler output told to match its screen, and no others",
       {j: v for j, v in rmc.ain.items() if 464 < j <= 496} == {464 + n: 0 for n in range(1, 7)}, rmc.ain)
    ok("output shows the resolution it really sends", size(3) == "1280x1024 @ 60 Hz", size(3))
    rmc.analog(256 + 3, 0); rmc.analog(288 + 3, 0); rmc.analog(320 + 3, 0)
    ok("and says when it sends nothing", await wait_for(lambda: size(3) == "No picture", 3), size(3))
    ok("no resolution on an output without a scaler", size(7) is None, size(7))
    ok("level shows the card's feedback", hass.states.get(f"number.{P}output_6_level").state == "40.0",
       hass.states.get(f"number.{P}output_6_level"))
    await call("media_player", "select_source", entity_id=f"media_player.{P}output_6", source="Sonos")
    ok("route output 6 <- Sonos (13)", rmc.ain.get(6) == 13 and hass.states.get(f"media_player.{P}output_6").attributes.get("source") == "Sonos",
       (rmc.ain.get(6), hass.states.get(f"media_player.{P}output_6").attributes.get("source")))
    try:
        await hass.services.async_call("crestron_matrix", "send_cec", {"input": 7, "data": "04"}, blocking=True)
        ok("CEC to SDI input 7 refused", False, "no error")
    except ServiceValidationError as err:
        ok("CEC to SDI input 7 refused", "no CEC" in str(err), err)
    rmc.serials.clear()
    await call("crestron_matrix", "send_cec", output=6, data="40:8f")
    ok("CEC to output 6 goes out on its join", (38, b"\x40\x8f") in rmc.serials, rmc.serials)
    ok("output 6 TV answers on", await wait_for(lambda: hass.states.get(f"media_player.{P}output_6").state == "on", 3),
       hass.states.get(f"media_player.{P}output_6").state)
    out3 = f"media_player.{P}output_3"
    ok("TV at CEC address 14 (output 3) is found and shows on",
       await wait_for(lambda: hass.states.get(out3).state == "on" and hass.states.get(out3).attributes.get("tv_cec_address") == 14, 15),
       hass.states.get(out3))
    ok("TV at address 0 (output 6) is learned too", hass.states.get(f"media_player.{P}output_6").attributes.get("tv_cec_address") == 0,
       hass.states.get(f"media_player.{P}output_6").attributes)
    rmc.serials.clear()
    await call("media_player", "turn_off", entity_id=out3)
    sent3 = lambda: [d for j, d in rmc.serials if j == 35]
    ok("standby goes to address 14 only", await wait_for(lambda: b"\x4e\x36" in sent3(), 5) and b"\x40\x36" not in sent3(), sent3())

    # ---- an old monitor on output 3: 800x600 ----
    o = await hass.config_entries.options.async_init(entry.entry_id)
    o = await hass.config_entries.options.async_configure(o["flow_id"], {"next_step_id": "outputs"})
    fo = sections(o)
    small = {s: {f["name"]: f.get("default") for f in fo[s]["schema"]} for s in fo if s.startswith("card_")}
    small["card_35"]["resolution_3"] = "6"
    was = rmc.connections
    await hass.config_entries.options.async_configure(o["flow_id"], {**small, "poll_seconds": fo["poll_seconds"]["default"]})
    await hass.config_entries.options.async_configure(o["flow_id"], {"next_step_id": "save"})
    ok("resolution saved for output 3 only", entry.options["resolution"] == {"3": 6}, entry.options["resolution"])
    ok("sent to the matrix, and the output shows it", await wait_for(lambda: rmc.connections > was and rmc.ain.get(467) == 6 and rmc.ain.get(466) == 0
       and size(3) == "800x600 @ 60 Hz", 12),
       (rmc.ain.get(467), size(3)))

    # ---- 5. a card is taken out: the next description drops it ----
    rmc.ports = {**HOME, "in": {n: p for n, p in HOME["in"].items() if n != "13"}}
    rmc.w.close()  # the RMC3 restarts with the rebuilt program
    ok("reloads on the changed hardware", await wait_for(lambda: "13" not in entry.data["hardware"]["in"], 10), entry.data["hardware"]["in"].keys())
    ok("and reconnects", await wait_for(lambda: entry.runtime_data.connected and entry.state.value == "loaded", 10), entry.state)
    await asyncio.sleep(1)
    gone = [e for e in hass.states.async_entity_ids() if "input_13" in e]
    ok("input 13's entities removed", not gone, gone)
    ok("input 13's name kept for when the card returns", entry.options["inputs"].get("13") == "Sonos", entry.options["inputs"])

    keeper.cancel()
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_stop()
    print(f"\n{'ALL PASS' if not fails else f'{len(fails)} FAILED: ' + ', '.join(fails)}")
    return not fails


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(main(sys.argv[1])) else 1)
