"""End-to-end check of the network health check: real Home Assistant core, the simulated RMC3, and a
stand-in matrix console that replies with the real matrix's text. The cards are local ports.

    python e2e_health_test.py <empty work dir>
"""

import asyncio
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from ha_boot import boot  # noqa: E402
from e2e_v2_test import HOME, PORT, FakeRmc3, sections  # noqa: E402

REAL = (pathlib.Path(__file__).parent / "fixtures" / "dumpdmipconfig.txt").read_text()
OPTIONS = {
    "inputs": {"10": "Media PC", "11": "Workstation"}, "outputs": {"3": "Rack Console"}, "poll_seconds": 0,
    "use_usb": {"10": True, "11": True}, "pair_usb": {"3": "in1"},
}


class Console:
    """The matrix's console and, on other ports, its cards."""

    def __init__(self, text):
        self.text, self.commands, self.cards, self.server, self.port = text, [], {}, None, 0
        self.sessions = self.open = 0

    async def start(self):
        self.server = await asyncio.start_server(self.talk, "127.0.0.1", self.port)
        self.port = self.server.sockets[0].getsockname()[1]

    async def stop(self):
        self.server.close()

    async def card(self, slot):
        async def accept(reader, writer):
            self.sent = await reader.read(100)  # the check must not send anything
            writer.close()
        server = await asyncio.start_server(accept, "127.0.0.1", self.cards.get(slot, (None, 0))[1])
        self.cards[slot] = (server, server.sockets[0].getsockname()[1])

    def table(self):
        def row(m):
            port = self.cards[m[1]][1]
            return f" {m[1]:<11}|{m[2]}|{m[3]}|127.0.0.1      |{port}   |127.0.0.1      |UP   |Y"
        return re.sub(r"^ *(\d+(?:\.\d+)?) *\|([^|]*)\|([^|]*)\|\d+\.[\d.]+ *\|.*$", row, self.text, flags=re.M)

    async def talk(self, reader, writer):
        self.sessions += 1
        self.open += 1
        echo = self.sessions % 2  # the real one only echoes sometimes
        writer.write(b"\r\nDM-MD32x32 Control Console\r\n\r\nDM-MD32x32>")
        try:
            while line := await reader.readline():
                command = line.decode().strip()
                if command:
                    self.commands.append(command)
                    if command == "bye":
                        self.open -= 1
                        break
                    reply = self.table() if command == "dumpdmipconfig" else "Bad or Incomplete Command"
                    data = f"{command if echo else ''}\r\n\r\n{reply}\r\nDM-MD32x32>".encode()
                    for i in range(0, len(data), 700):  # arrives in pieces
                        writer.write(data[i:i + 700])
                        await asyncio.sleep(0.005)
                else:
                    writer.write(b"\r\nDM-MD32x32>")
        except ConnectionError:
            pass
        writer.close()


async def main(work):
    hass = await boot(work)
    from homeassistant.helpers import issue_registry as ir
    fails = []

    def ok(name, cond, got=""):
        print(("PASS " if cond else "FAIL ") + name, "" if cond else got)
        if not cond:
            fails.append(name)

    async def wait_for(cond, seconds=10):
        for _ in range(int(seconds / 0.05)):
            if cond():
                return True
            await asyncio.sleep(0.05)
        return cond()

    flow = await hass.config_entries.flow.async_init("crestron_matrix", context={"source": "user"})
    entry = (await hass.config_entries.flow.async_configure(flow["flow_id"], {"port": PORT}))["result"]
    from custom_components.crestron_matrix import health
    real = health.parse_table(REAL)
    ok("reads the real matrix's list: 17 networked ports, wall plate included", len(real) == 17 and real[1].slot == "1.1"
       and real[1].address == "192.0.2.250" and not {"13", "34", "36"} & {c.slot for c in real}, real)

    # names and card positions come from the settings and the matrix's description, whatever its size
    from types import SimpleNamespace
    port = lambda model, card, *f: ";".join(["v=1", f"model={model}", f"card={card}", *f])
    small = SimpleNamespace(options={"inputs": {"2": "Attic PC"}, "outputs": {"1": "Den", "4": "Porch"}}, data={"hardware": {
        "system": "v=1;matrix=DM-MD8x8;inputs=8;outputs=8", "in": {"2": port("DMC-4K-HD", 2)},
        "out": {"1": port("DMC-4K-HDO", 9), "2": port("DMC-4K-HDO", 9), "3": port("DMC-4K-CO-HD", 11), "4": port("DMC-4K-CO-HD", 11)}}})
    got = [health.Card(s, "X", "10.0.0.1", 41795).name(small) for s in ("2", "2.1", "9", "11", "12.1", "30")]
    ok("8x8 matrix: cards named from its own description and the settings", got == ["Input 2 · Attic PC", "X on Input 2 · Attic PC",
       "Output 1 · Den and Output 2", "Output 3 and Output 4 · Porch", "X on Output 4 · Porch", "Slot 30"], got)

    console = Console(REAL)
    await console.start()
    for c in real:
        await console.card(c.slot)
    health.CONSOLE_PORT = console.port
    health.FIRST_SECONDS, health.CHECK_SECONDS, health.RETRY_SECONDS = 0.2, 0.4, 0.4
    health.REPLY_SECONDS = health.CONNECT_SECONDS = 3

    hass.config_entries.async_update_entry(entry, options=OPTIONS)
    await asyncio.sleep(1)
    rmc = FakeRmc3(HOME)
    await rmc.connect()
    keeper = asyncio.create_task(rmc.keep_connected())
    ok("connects", await wait_for(lambda: rmc.connections >= 2 and entry.data.get("hardware") and entry.runtime_data.connected, 15))
    await asyncio.sleep(1)
    sensor = lambda: next((s for s in hass.states.async_all("binary_sensor") if s.entity_id.endswith("_network")), None)
    issue = lambda key: ir.async_get(hass).async_get_issue("crestron_matrix", key)
    ok("off until an address is given: nothing contacted, no sensor", not console.commands and sensor() is None, (console.commands, sensor()))

    # ---- settings ----
    configure = hass.config_entries.options.async_configure
    o = await hass.config_entries.options.async_init(entry.entry_id)
    o = await configure(o["flow_id"], {"next_step_id": "health"})
    ok("health page asks for the address", list(sections(o)) == ["address"], o)
    right, health.CONSOLE_PORT = health.CONSOLE_PORT, console.cards["2"][1]  # something that isn't a matrix
    o = await configure(o["flow_id"], {"address": "127.0.0.1"})
    ok("an address without a matrix is refused", o["type"] == "form" and o["errors"] == {"address": "no_matrix"}, o)
    health.CONSOLE_PORT = right
    o = await configure(o["flow_id"], {"address": " 127.0.0.1 "})
    ok("the right one is accepted", o["type"] == "menu" and "health check" in o["description_placeholders"]["changes"], o)
    was = rmc.connections
    await configure(o["flow_id"], {"next_step_id": "save"})
    ok("saved", entry.options["matrix_address"] == "127.0.0.1", entry.options)
    await wait_for(lambda: rmc.connections > was and entry.runtime_data.connected, 10)

    # ---- everything answers ----
    ok("all well: no problem", await wait_for(lambda: sensor() and sensor().state == "off", 5), sensor())
    a = sensor().attributes
    ok("every port listed by name", len(a["answering"]) == 17 and not a["not_answering"] and "Input 10 · Media PC" in a["answering"]
       and "DM-TX-200-C-2G on Input 1" in a["answering"] and "Output 3 · Rack Console and Output 4" in a["answering"], a)
    ok("only the one display command is sent, each session is ended, and nothing goes to the cards", set(console.commands) == {"dumpdmipconfig", "bye"}
       and await wait_for(lambda: console.sessions > 4, 8) and await wait_for(lambda: console.open == 0, 2) and console.sent == b"",
       (set(console.commands), console.sessions, console.open, console.sent))

    # ---- a short blip isn't reported ----
    health.CHECK_SECONDS = health.RETRY_SECONDS = 1.0
    await asyncio.sleep(0.6)
    console.cards["10"][0].close()
    ok("first miss is listed but isn't a problem yet", await wait_for(lambda: sensor().attributes["not_answering"] == ["Input 10 · Media PC"], 5)
       and sensor().state == "off" and issue("cards_offline") is None, sensor())
    await console.card("10")
    ok("back again: forgotten", await wait_for(lambda: not sensor().attributes["not_answering"], 5) and sensor().state == "off", sensor())

    # ---- what happened on 2026-12-20: the HDMI input cards gone, the list still says UP ----
    health.CHECK_SECONDS = health.RETRY_SECONDS = 0.4
    for slot in ("9", "10", "11", "12"):
        console.cards[slot][0].close()
    ok("cards gone: problem", await wait_for(lambda: sensor().state == "on", 8), sensor())
    i = issue("cards_offline")
    ok("notice names the cards and says USB is affected", i and "Input 10 · Media PC" in i.translation_placeholders["cards"]
       and i.translation_placeholders["cards"].count("\n") == 3 and "won't reach" in i.translation_placeholders["effect"], i)
    for slot in ("9", "10", "11", "12"):
        await console.card(slot)
    ok("back: problem and notice cleared", await wait_for(lambda: sensor().state == "off" and issue("cards_offline") is None, 5), sensor())
    console.cards["7"][0].close()
    ok("a card without USB: notice says nothing set up is affected",
       await wait_for(lambda: issue("cards_offline"), 8) and "None of them" in issue("cards_offline").translation_placeholders["effect"])
    await console.card("7")
    console.cards["1.1"][0].close()
    ok("the wall plate with the keyboard: USB affected", await wait_for(
        lambda: (x := issue("cards_offline")) and "DM-TX-200-C-2G on Input 1" in x.translation_placeholders["cards"]
        and "won't reach" in x.translation_placeholders["effect"], 8), issue("cards_offline"))
    await console.card("1.1")
    await wait_for(lambda: issue("cards_offline") is None, 5)

    # ---- the whole matrix gone (the blocked switch port) ----
    await console.stop()
    ok("matrix gone: its own notice, not one per card", await wait_for(lambda: issue("matrix_offline"), 8)
       and issue("cards_offline") is None and sensor().state == "on" and sensor().attributes["matrix_answers"] is False, sensor())
    await console.start()
    ok("matrix back: cleared", await wait_for(lambda: issue("matrix_offline") is None and sensor().state == "off", 8), sensor())

    # ---- every notice has its text ----
    import json
    words = json.loads((pathlib.Path(health.__file__).parent / "translations" / "en.json").read_text(encoding="utf-8"))["issues"]
    for key, fields in (("matrix_offline", {"address"}), ("cards_offline", {"cards", "effect"})):
        ok(f"{key} text uses exactly the values it gets", set(re.findall(r"{(\w+)}", words[key]["description"])) == fields, words[key])

    # ---- turned off again ----
    await console.stop()
    await wait_for(lambda: issue("matrix_offline"), 8)
    o = await hass.config_entries.options.async_init(entry.entry_id)
    o = await configure(o["flow_id"], {"next_step_id": "health"})
    o = await configure(o["flow_id"], {})
    await configure(o["flow_id"], {"next_step_id": "save"})
    ok("emptied: sensor and notice removed", await wait_for(lambda: sensor() is None and issue("matrix_offline") is None, 8), sensor())

    await wait_for(lambda: entry.state.value == "loaded" and entry.runtime_data.connected, 10)
    keeper.cancel()
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_stop()
    print(f"\n{'ALL PASS' if not fails else f'{len(fails)} FAILED: ' + ', '.join(fails)}")
    return not fails


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(main(sys.argv[1])) else 1)
