"""Write the settings-page sections into strings.json and translations/en.json.

Every possible section is listed (32 inputs, 16 output cards); the page shows only those with a card,
and fills the {in_N} / {card_N} titles with the card model. Run after changing labels here.
"""
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent / "custom_components" / "crestron_matrix"
PORTS = 32

for name in ("strings.json", "translations/en.json"):
    path = ROOT / name
    d = json.loads(path.read_text(encoding="utf-8"))
    steps = d["options"]["step"]

    steps["inputs"]["description"] = (
        "Each input shows the card the RMC3 program reports in that slot; empty slots aren't listed. "
        "Only enabled inputs are offered as sources. Buttons are sent to the source over HDMI-CEC: play, "
        "pause, stop, previous and next go on its media player, the rest become separate button entities. "
        "Audio only: for a card with no video wired (such as analog audio in), the card makes its own "
        "black picture, so receivers and TVs accept the audio over HDMI."
    )
    steps["inputs"]["sections"] = {
        f"in_{n}": {
            "name": f"{{in_{n}}}",
            "data": {
                f"enabled_{n}": f"Input {n} enabled",
                f"input_{n}": f"Input {n} name",
                f"buttons_{n}": f"Input {n} buttons",
                f"audio_only_{n}": f"Input {n} audio only (show a picture)",
                f"player_{n}": f"Input {n} source player (optional)",
                f"info_{n}": f"Input {n} now playing from (optional)",
                f"trim_{n}": f"Input {n} volume trim",
                f"usb_{n}": f"Input {n} use USB",
            },
            "data_description": {
                f"usb_{n}": "For a computer whose USB is plugged into this card, or into a transmitter wired to it: the keyboard paired with an output controls it while that output shows it.",
                f"player_{n}": "The source's own media player, such as the Sonos. Rooms show what it plays and send play and pause to it.",
                f"info_{n}": "A second player for the same source that knows what's playing, such as the Google TV's Google Cast player. Rooms show its title, artist, progress and playing or paused; power and buttons still go to the source player.",
                f"trim_{n}": "Makes this source louder (+) or quieter (-) than the others: rooms move the receiver volume by the difference when switching to it. 1 = 1 dB on a Denon.",
            },
        }
        for n in range(1, PORTS + 1)
    }

    steps["outputs"]["description"] = (
        "Outputs are grouped by card, as they are in the matrix; empty slots aren't listed. Only enabled "
        "outputs get controls. For each output, give a name and the HDMI socket on the TV that the matrix "
        "plugs into (2 for HDMI 2). If it goes through a receiver, give the full address, such as 1.2.0.0. "
        "If an output feeds a receiver whose own HDMI output is wired back into the matrix, give that input "
        "number, or 0 for none. Player buttons control whichever source the output is showing. Pair USB: the "
        "keyboard on that card controls the computer the output is showing.{usb}"
    )
    sections = {}
    for card in range(PORTS + 1, 2 * PORTS + 1, 2):
        data, help_text = {}, {}
        for n in (card - PORTS, card - PORTS + 1):
            data.update({
                f"enabled_{n}": f"Output {n} enabled",
                f"output_{n}": f"Output {n} name",
                f"address_{n}": f"Output {n} TV HDMI socket",
                f"loop_{n}": f"Output {n} receiver returns on input (0 = none)",
                f"buttons_{n}": f"Output {n} player buttons",
                f"resolution_{n}": f"Output {n} resolution",
                f"usb_{n}": f"Output {n} pair USB",
            })
            help_text[f"resolution_{n}"] = ("What the matrix sends to this screen, whatever the source sends. Choose a lower one if the "
                                            "screen stays black or says out of range, such as an older monitor on a VGA adapter.")
            help_text[f"usb_{n}"] = ("The card its keyboard is on, through a wall plate or receiver. It is disconnected for sources "
                                     "without Use USB. If outputs share one, the output switched last gets it.")
        sections[f"card_{card}"] = {"name": f"{{card_{card}}}", "data": data, "data_description": help_text}
    steps["outputs"]["sections"] = sections

    if "{usb}" not in steps["init"]["description"]:
        steps["init"]["description"] = steps["init"]["description"].replace("{changes}", "{changes}{usb}")
    steps["init"]["menu_options"] = {"inputs": "Inputs", "outputs": "Outputs", "rooms": "Rooms", "health": "Health check", "save": "Save and close"}
    steps["health"] = {
        "title": "Health check",
        "description": "Every 5 minutes, Home Assistant asks the matrix for its cards and checks that each one really answers on the "
        "network. A card can drop off it while its picture still works, and then USB stops. You get a notice in Repairs if the matrix "
        "or a card stays silent for a few minutes. It only looks; it changes nothing. Leave the address empty to turn it off.",
        "data": {"address": "Matrix IP address"},
    }
    steps["rooms"] = {
        "title": "Rooms",
        "description": "A room gets one media player that turns its devices on and off, picks sources by name, "
        "and sets the volume on its receiver. Pick a room to see what it does, or add one.",
        "data": {"room": "Room"},
    }
    steps["room"] = {
        "title": "{room}",
        "description": "Sources are routed to the room's output. The receiver (optional) is turned on with the room "
        "and sets its volume, such as a Denon zone. Also turn on: other outputs, such as a TV behind the receiver; "
        "you pick what each one shows next.",
        "data": {
            "name": "Room name",
            "output": "Matrix output for its sources",
            "receiver": "Receiver (power and volume)",
            "displays": "Also turn on",
        },
    }
    steps["room_view"] = {
        "title": "{room}",
        "description": "{summary}",
        "menu_options": {"room": "Change settings", "room_delete": "Delete this room", "rooms": "Back to rooms"},
    }
    steps["room_review"] = {
        "title": "{room}: check before keeping",
        "description": "{summary}",
        "menu_options": {"room_keep": "Keep these settings", "room": "Change something", "rooms": "Discard the changes"},
    }
    steps["room_receiver"] = {
        "title": "{room}",
        "description": "Which input of {receiver} the matrix output is plugged into (leave empty to leave the input "
        "alone), and which of its sound modes the room offers. On Denons the sound mode belongs to the main zone: "
        "leave them all unticked for a zone 2 room, or it changes the main zone's mode.",
        "data": {"receiver_source": "Receiver input", "sound_modes": "Sound modes to offer"},
    }
    steps["room_displays"] = {
        "title": "{room}",
        "description": "What each extra output shows when the room turns on. A TV behind a receiver usually shows the "
        "receiver's own HDMI output coming back into the matrix. Any output that does is also offered \"direct "
        "video\": each video source is listed twice, via receiver, and direct video, which sends the sound to the "
        "receiver and the picture straight to that output.",
        "data": {f"display_{n}": f"Output {n} shows" for n in range(1, PORTS + 1)},
    }
    errors = d["options"].setdefault("error", {})
    errors["no_matrix"] = "No Crestron DM matrix answered at that address. Check the address and that the matrix is on."
    errors["no_name"] = "Give the room a name."
    errors["duplicate_room"] = "There is already a room with that name."

    d["issues"] = {
        "matrix_offline": {
            "title": "Crestron matrix not answering on the network",
            "description": "The matrix ({address}) hasn't answered several checks in a row.\n\nCheck that it is powered, that its "
            "network port isn't blocked (for example by a switch's loop protection), and that its address hasn't changed (Health "
            "check in the integration's settings). This notice goes away when it answers.",
        },
        "cards_offline": {
            "title": "Crestron matrix cards dropped off the network",
            "description": "These haven't answered several checks in a row:\n\n{cards}\n\n{effect} Their picture and sound may still "
            "work.\n\nIf it's a wall plate or receiver, check its power and cable. If it's a card, restarting the matrix brings it "
            "back (all picture and sound stop for about two minutes). This notice goes away when they answer.",
        },
        "rmc3_not_connected": {
            "title": "Crestron RMC3 not connected",
            "description": "The RMC3 hasn't connected to Home Assistant (port {port}) for 10 minutes, so the matrix, "
            "its CEC devices and the rooms can't be controlled.\n\nCheck that the RMC3 is powered and on the network "
            "and that its program is running. It connects by itself, and this notice goes away when it does.",
        },
        "matrix_not_responding": {
            "title": "Crestron matrix not responding",
            "description": "The RMC3 is connected, but the matrix behind it didn't take a route change, even after a "
            "second try. Routing and CEC (turning TVs and receivers on and off) won't work until it answers again.\n\n"
            "Check that the matrix is powered and on the network, and that its network port isn't blocked (for "
            "example by a switch's loop protection). This notice goes away as soon as the matrix answers.",
        },
    }
    d["options"].setdefault("abort", {})["not_described"] = (
        "The matrix hasn't described its cards yet. Load the matching program on the RMC3 and give it a minute "
        "to connect, then open these settings again."
    )
    path.write_text(json.dumps(d, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print("wrote", path)
