"""End-to-end check of USB pairing: real Home Assistant core and the simulated RMC3 from e2e_v2_test.

    python e2e_usb_test.py <empty work dir>

Laid out like the house: output 1 feeds a receiver that comes back on input 12, output 2 is the TV,
computers on inputs 10 and 11, a streamer on 9, the keyboard on input 1's wall plate.
"""

import asyncio
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from ha_boot import boot  # noqa: E402
from e2e_v2_test import HOME, PORT, FakeRmc3, sections  # noqa: E402

KEYS1, KEYS7 = 401, 439  # USB route joins of input 1 and output 7
OPTIONS = {
    "inputs": {"9": "Streamer", "10": "Media PC", "11": "Workstation", "12": "AV Receiver", "13": "Sonos"},
    "outputs": {"1": "Denon", "2": "TV", "6": "Desk"},
    "enabled_inputs": {str(n): n in (9, 10, 11, 12, 13) for n in range(1, 33)},
    "enabled_outputs": {str(n): n in (1, 2, 6) for n in range(1, 33)},
    "receiver_input": {"1": 12},
    "poll_seconds": 0,
}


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

    flow = await hass.config_entries.flow.async_init("crestron_matrix", context={"source": "user"})
    entry = (await hass.config_entries.flow.async_configure(flow["flow_id"], {"port": PORT}))["result"]
    hass.config_entries.async_update_entry(entry, options=OPTIONS)
    await asyncio.sleep(1)
    rmc = FakeRmc3(HOME)
    rmc.route_fb = {1: 9, 2: 12, 6: 9}
    await rmc.connect()
    keeper = asyncio.create_task(rmc.keep_connected())
    configure = hass.config_entries.options.async_configure
    usb = lambda: rmc.usb_fb.get(KEYS1, 0)

    async def settled():
        """Connected, described, and the USB router past its settling time."""
        if not await wait_for(lambda: entry.runtime_data.connected and entry.data.get("hardware", {}).get("system"), 15):
            return False
        await asyncio.sleep(4)
        return entry.runtime_data.connected

    async def show(output, number, wait=1.0):
        entry.runtime_data.route(output, number)
        await asyncio.sleep(wait)

    async def reloads(connections):
        await wait_for(lambda: rmc.connections > connections and entry.runtime_data.connected, 10)
        return await settled()

    ok("connects", await wait_for(lambda: rmc.connections >= 2, 15) and await settled(), rmc.connections)

    # ---- nothing paired: USB stays disconnected ----
    await show(1, 10)
    ok("no pairing: no computer is connected", not any(v for _, v in rmc.usb_log), rmc.usb_log)

    # ---- settings ----
    async def page(name, change):
        o = await hass.config_entries.options.async_init(entry.entry_id)
        o = await configure(o["flow_id"], {"next_step_id": name})
        fields = sections(o)
        submit = {s: {f["name"]: f["default"] for f in x["schema"] if "default" in f} for s, x in fields.items() if x.get("schema")}
        if name == "outputs":
            submit["poll_seconds"] = fields["poll_seconds"]["default"]
        change(submit)
        menu = await configure(o["flow_id"], submit)
        return o, fields, menu

    def use(submit):
        submit["in_10"]["usb_10"] = submit["in_11"]["usb_11"] = True

    o, fields, menu = await page("inputs", use)
    has = [s for s, x in fields.items() if any(f["name"].startswith("usb_") for f in x["schema"])]
    ok("Use USB on cards with a computer port and ones that take a transmitter, not the looped receiver",
       has == [f"in_{n}" for n in (1, 2, 3, 4, 5, 6, 9, 10, 11)], has)
    ok("Use USB starts off", not any(f["default"] for x in fields.values() for f in x["schema"] if f["name"].startswith("usb_")))
    flow_id = o["flow_id"]
    o = await configure(flow_id, {"next_step_id": "outputs"})
    fields = sections(o)
    pair = {f["name"]: f for x in fields.values() for f in x.get("schema", []) if f["name"].startswith("usb_")}
    choices = [c["value"] for c in pair["usb_2"]["selector"]["select"]["options"]]
    ok("Pair USB on every output", sorted(pair) == [f"usb_{n}" for n in range(1, 9)], sorted(pair))
    ok("Pair USB offers None and every card that can have a keyboard",
       choices == ["none", *(f"in{n}" for n in range(1, 7)), "out7", "out8"], choices)
    ok("no warning with nothing shared", o["description_placeholders"]["usb"] == "" and "shared" not in o["description_placeholders"]["card_33"], o["description_placeholders"])
    submit = {s: {f["name"]: f["default"] for f in x["schema"] if "default" in f} for s, x in fields.items() if x.get("schema")}
    submit["poll_seconds"] = fields["poll_seconds"]["default"]
    submit["card_33"]["usb_2"] = submit["card_37"]["usb_6"] = "in1"
    menu = await configure(flow_id, submit)
    warning = menu["description_placeholders"]["usb"]
    ok("menu warns about the shared keyboard, naming both outputs",
       "Output 2 · TV and Output 6 · Desk share the USB on Input 1" in warning, warning)
    o = await configure(flow_id, {"next_step_id": "outputs"})
    ph = o["description_placeholders"]
    ok("outputs list marks both cards and repeats the warning", "shared USB" in ph["card_33"] and "shared USB" in ph["card_37"]
       and "shared" not in ph["card_35"] and "Output 6 · Desk" in ph["usb"], ph)
    submit["card_37"]["usb_6"] = "none"
    menu = await configure(flow_id, submit)
    ok("warning goes away when nothing is shared", menu["description_placeholders"]["usb"] == "", menu["description_placeholders"])
    was = rmc.connections
    await configure(flow_id, {"next_step_id": "save"})
    ok("saved", entry.options["use_usb"] == {"10": True, "11": True} and entry.options["pair_usb"] == {"2": "in1"}, entry.options)
    ok("reconnects after saving", await reloads(was))

    pc = lambda n: (s := hass.states.get(f"binary_sensor.rack_crestron_matrix_input_{n}_usb") or
                    next((x for x in hass.states.async_all("binary_sensor") if x.entity_id.endswith(f"input_{n}_usb")), None)) and s.state
    ok("USB sensor for the computers only", (pc(10), pc(11), pc(9), pc(12)) == ("off", "off", None, None), (pc(10), pc(11), pc(9), pc(12)))
    rmc.digital(512 + 96 + 10, True)
    ok("shows a computer's USB being plugged in", await wait_for(lambda: pc(10) == "on", 3) and pc(11) == "off", (pc(10), pc(11)))

    # ---- routing: TV paired. Now output 1 shows Media PC (10) and the TV shows the receiver (12) ----
    ok("connected at start, through the receiver: TV <- receiver <- Media PC", usb() == 10, rmc.usb_fb)
    await show(1, 11)
    ok("receiver switches to Workstation: keyboard follows", usb() == 11, rmc.usb_fb)
    await show(2, 10)
    ok("TV on direct video from Media PC: keyboard follows the TV", usb() == 10, rmc.usb_fb)
    await show(1, 9)
    ok("receiver changes but the TV doesn't: keyboard stays", usb() == 10, rmc.usb_fb)
    await show(2, 12)
    ok("TV back on the receiver, which plays the streamer: disconnected", usb() == 0, rmc.usb_fb)
    await show(1, 10)
    await show(1, 0)
    ok("receiver on nothing: disconnected", usb() == 0, rmc.usb_fb)
    await show(1, 12)
    ok("a receiver looped to itself: disconnected, no hang", usb() == 0, rmc.usb_fb)
    await show(1, 10)
    rmc.usb_log.clear()
    await show(6, 13)
    ok("an unpaired output's change sends nothing", not rmc.usb_log and usb() == 10, rmc.usb_log)
    ok("other keyboards stay disconnected", not any(v for j, v in rmc.usb_fb.items() if j != KEYS1), rmc.usb_fb)

    # ---- two outputs share the keyboard ----
    def share(submit):
        submit["card_37"]["usb_6"] = "in1"

    was = rmc.connections
    o, _, _ = await page("outputs", share)
    await configure(o["flow_id"], {"next_step_id": "save"})
    ok("reconnects with a shared keyboard", await reloads(was))
    ok("shared: an existing connection is kept on restart", usb() == 10, rmc.usb_fb)
    await show(6, 11)
    ok("shared: the desk switched last and gets it", usb() == 11, rmc.usb_fb)
    await show(1, 11); await show(1, 10)
    ok("shared: the TV switched last and gets it back", usb() == 10, rmc.usb_fb)
    await show(6, 9)
    ok("shared: the one switched last has no computer: disconnected", usb() == 0, rmc.usb_fb)

    # ---- the RMC3 reconnects ----
    await show(6, 11)
    rmc.usb_fb = {}  # its program restarted: USB back to nothing
    was = rmc.connections
    rmc.w.close()
    ok("reconnects by itself", await reloads(was))
    ok("USB restored to the output that had it", usb() == 11, rmc.usb_fb)

    # ---- a computer on a transmitter (input 3), and the keyboard's own wall plate (input 1) ----
    def transmitter(submit):
        for n in (1, 3):
            submit[f"in_{n}"][f"enabled_{n}"] = submit[f"in_{n}"][f"usb_{n}"] = True

    was = rmc.connections
    o, _, _ = await page("inputs", transmitter)
    await configure(o["flow_id"], {"next_step_id": "save"})
    ok("reconnects with a transmitter's computer", await reloads(was))
    ok("no USB sensor for it: it isn't reported", (pc(3), pc(10) is None) == (None, False), (pc(3), pc(10)))
    await show(6, 3)
    ok("transmitter on screen: the keyboard controls its computer", usb() == 3, rmc.usb_fb)
    await show(6, 1)
    ok("the keyboard's own wall plate on screen: disconnected", usb() == 0, rmc.usb_fb)
    await show(6, 11)
    ok("and back to a computer on a card", usb() == 11, rmc.usb_fb)

    # ---- the matrix restarts: its cards drop and come back, while the RMC3 stays connected ----
    from custom_components.crestron_matrix import usb as usb_module

    was_seconds, usb_module.RESEND_SECONDS = usb_module.RESEND_SECONDS, (1, 2.5, 4)
    card = lambda n, on: rmc.digital(512 + 32 + n, on)

    async def restart(*cards, gap=0.2):
        rmc.usb_log.clear()
        for n in cards:
            card(n, False)
        await asyncio.sleep(gap)
        for n in cards:
            card(n, True)

    await restart(1, 3, 9, 10, 11)
    await asyncio.sleep(0.6)
    ok("cards back: not resent straight away", not rmc.usb_log, rmc.usb_log)
    await asyncio.sleep(4.8)
    ok("matrix restart: the route is taken off and sent again, three times", rmc.usb_log == [(KEYS1, 0), (KEYS1, 11)] * 3 and usb() == 11, rmc.usb_log)
    await restart(11)
    await asyncio.sleep(1.8)
    ok("only the computer's card restarts: sent again", rmc.usb_log == [(KEYS1, 0), (KEYS1, 11)], rmc.usb_log)
    await show(6, 3)
    await asyncio.sleep(3)
    ok("source changed meanwhile: the old route doesn't come back", usb() == 3 and rmc.usb_log[-1] == (KEYS1, 3)
       and rmc.usb_log.count((KEYS1, 11)) == 1, rmc.usb_log)
    await show(6, 11)
    await restart(10, 13)
    await asyncio.sleep(5)
    ok("other cards restart: the keyboard isn't interrupted", not rmc.usb_log and usb() == 11, rmc.usb_log)
    for n in (1, 11):
        card(n, True)  # reported again without having dropped
    await asyncio.sleep(1.8)
    ok("a card that never dropped changes nothing", not rmc.usb_log, rmc.usb_log)
    await show(6, 9)
    await restart(1)
    await asyncio.sleep(5)
    ok("nothing connected: nothing to send again", not rmc.usb_log, rmc.usb_log)
    await show(6, 11)
    await restart(1)
    was = rmc.connections
    rmc.w.close()
    ok("RMC3 reconnects while waiting", await reloads(was) and usb() == 11, rmc.usb_fb)
    rmc.usb_log.clear()
    await asyncio.sleep(1.5)
    ok("and the waiting resends are dropped", not rmc.usb_log, rmc.usb_log)
    usb_module.RESEND_SECONDS = was_seconds

    # ---- pairing removed ----
    def unpair(submit):
        submit["card_33"]["usb_2"] = submit["card_37"]["usb_6"] = "none"

    was = rmc.connections
    o, _, _ = await page("outputs", unpair)
    await configure(o["flow_id"], {"next_step_id": "save"})
    ok("reconnects without pairings", await reloads(was))
    ok("unpaired: disconnected", usb() == 0 and entry.options["pair_usb"] == {}, (rmc.usb_fb, entry.options["pair_usb"]))

    # ---- the room summary says it ----
    from custom_components.crestron_matrix.summary import describe_room
    from types import SimpleNamespace
    options = {**entry.options, "pair_usb": {"2": "in1", "6": "in1"}}
    text = describe_room(hass, SimpleNamespace(options=options, data=entry.data), entry.entry_id,
                         {"id": "1", "name": "Living Room", "output": 1, "displays": {"2": 12}})
    ok("room summary explains the keyboard", "USB on Input 1 follows output 2 (TV): it controls Input 3, Media PC, Workstation" in text
       and "shares that USB with output 6 (Desk)" in text, text)

    # ---- an older program without USB: no settings for it ----
    plain = lambda ports: {n: {**p, "text": p["text"].replace(";usbpc", "").replace(";usbkeys", "")} for n, p in ports.items()}
    rmc.ports = {**HOME, "in": plain(HOME["in"]), "out": plain(HOME["out"])}
    was = rmc.connections
    rmc.w.close()
    await wait_for(lambda: "usb" not in str(entry.data["hardware"]), 15)
    await settled()
    rmc.usb_log.clear()
    o = await hass.config_entries.options.async_init(entry.entry_id)
    o = await configure(o["flow_id"], {"next_step_id": "outputs"})
    ok("older program: no Pair USB, nothing sent", not any(f["name"].startswith("usb_") for x in sections(o).values() for f in x.get("schema", []))
       and not rmc.usb_log, rmc.usb_log)

    keeper.cancel()
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_stop()
    print(f"\n{'ALL PASS' if not fails else f'{len(fails)} FAILED: ' + ', '.join(fails)}")
    return not fails


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(main(sys.argv[1])) else 1)
