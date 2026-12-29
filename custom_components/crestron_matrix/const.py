"""Constants. Join numbers must match the XSIG symbol in the RMC3 program (see PROTOCOL.md)."""

from .hardware import Hardware

DOMAIN = "crestron_matrix"
DEFAULT_PORT = 16385

MAX_PORTS = 32  # the join map has room for 32 inputs and 32 outputs

# Analog / text joins (both directions share one number range). Port n is base + n.
A_ROUTE = 0  # 1-32: output's source number (command out, feedback in)
S_CEC_OUT = 32  # 33-64: CEC to/from the display on each output
S_CEC_IN = 64  # 65-96: CEC to/from the source on each input
A_TV_ADDRESS = 96  # 97-128: HDMI physical address of the matrix at each TV
S_DESC_OUT = 128  # 129-160: description of each output (from Crestron)
S_DESC_IN = 160  # 161-192: description of each input
A_LEVEL = 192  # 193-224: output analog audio level (command out, feedback in)
A_FREE_RUN_OFF = 224  # 225-256: input free-run picture disable
# From Crestron: the picture a scaler output is really sending. (Programs before 2.9 had the
# free-run pattern and colours on 257-384; the DMC-VID-BNC never made use of them.)
A_OUT_WIDTH = 256  # 257-288
A_OUT_HEIGHT = 288  # 289-320
A_OUT_HZ = 320  # 321-352
S_DESC_SYSTEM = 385  # the matrix model and size
A_USB_IN = 400  # 401-432: input whose computer the keyboard on input n controls (both ways)
A_USB_OUT = 432  # 433-464: same for a keyboard on output n's receiver

# Digital joins. The XSIG symbol numbers them after its 512 analog/text joins.
D_BASE = 512
D_VIDEO_DETECTED = D_BASE  # from Crestron, input n video
D_CARD_IN = D_BASE + 32  # from Crestron: input card set up and online
D_CARD_OUT = D_BASE + 64  # from Crestron: same for output cards
D_PASSTHROUGH_DISABLE = D_BASE  # to Crestron, output n
A_RESOLUTION = 464  # 465-496: scaler output resolution (RESOLUTIONS; 0 = match the screen)
D_USB_COMPUTER = D_BASE + 96  # from Crestron: a computer is plugged into input n's USB port
D_DESCRIBE = D_BASE + 97  # to Crestron: pulse to have every description sent

CONF_ENABLED_INPUTS = "enabled_inputs"
CONF_ENABLED_OUTPUTS = "enabled_outputs"
CONF_INPUTS = "inputs"
CONF_OUTPUTS = "outputs"
CONF_TV_ADDRESS = "tv_address"
CONF_LOOP = "receiver_input"  # matrix input an output's receiver comes back on
CONF_PLAYER_BUTTONS = "output_buttons"
CONF_SOURCE_BUTTONS = "input_buttons"
CONF_POLL = "poll_seconds"
DEFAULT_POLL = 60

EVENT_CEC = "crestron_matrix_cec_received"


CONF_HARDWARE = "hardware"  # in entry.data: the last description (see hardware.py)
CONF_AUDIO_ONLY = "audio_only"  # input -> show the free-run picture so receivers accept the audio
CONF_SOURCE_PLAYER = "source_player"  # input -> the source's own media player (entity ID)
CONF_INFO_PLAYER = "info_player"  # input -> a second player that knows what's playing (Google Cast)
CONF_TRIM = "volume_trim"  # input -> receiver volume steps added while it plays (1 = 1 dB on a Denon)
CONF_USE_USB = "use_usb"  # input -> its computer can be controlled by a paired keyboard
CONF_PAIR_USB = "pair_usb"  # output -> the port its keyboard is on, such as "in1" or "out7"
CONF_MATRIX_ADDRESS = "matrix_address"  # for the health check; empty = off
CONF_RESOLUTION = "resolution"  # output -> RESOLUTIONS number; missing = match the screen
# Rooms: [{"id": "1", "name": "Office", "output": 6, "receiver": "media_player.x",
#          "receiver_source": "DM Analog", "displays": {"2": 12}}]  (displays: output -> input)
CONF_ROOMS = "rooms"


# Scaler_Out_User_Resolution_Index values, from SIMPL's help for the DMC-4K-HDO. Left out: the
# ones above the card's 300 MHz (2160p50 and 60).
RESOLUTIONS = {
    1: "640 × 480, 60 Hz",
    3: "720 × 480, 60 Hz",
    5: "720 × 576, 50 Hz",
    6: "800 × 600, 60 Hz",
    7: "848 × 480, 60 Hz",
    8: "1024 × 768, 60 Hz",
    9: "1280 × 720, 50 Hz",
    10: "1280 × 720, 60 Hz",
    11: "1280 × 768, 60 Hz",
    12: "1280 × 768, 60 Hz (reduced blanking)",
    13: "1280 × 800, 60 Hz",
    14: "1280 × 800, 60 Hz (reduced blanking)",
    15: "1280 × 960, 60 Hz",
    16: "1280 × 1024, 60 Hz",
    17: "1360 × 768, 60 Hz",
    20: "1400 × 1050, 60 Hz",
    21: "1400 × 1050, 60 Hz (reduced blanking)",
    22: "1440 × 900, 60 Hz",
    23: "1440 × 900, 60 Hz (reduced blanking)",
    24: "1600 × 900, 60 Hz",
    25: "1600 × 1200, 60 Hz",
    26: "1680 × 1050, 60 Hz",
    27: "1680 × 1050, 60 Hz (reduced blanking)",
    37: "1792 × 1344, 60 Hz",
    38: "1856 × 1392, 60 Hz",
    30: "1920 × 1080, 24 Hz",
    31: "1920 × 1080, 50 Hz",
    32: "1920 × 1080, 60 Hz",
    33: "1920 × 1200, 60 Hz",
    39: "1920 × 1440, 60 Hz",
    34: "2048 × 1080, 24 Hz",
    36: "2048 × 1080, 60 Hz",
    35: "2048 × 1152, 60 Hz",
    40: "2048 × 1536, 60 Hz",
    41: "2560 × 1080, 60 Hz",
    42: "2560 × 1440, 60 Hz",
    43: "2560 × 1600, 60 Hz",
    44: "3840 × 2160, 24 Hz",
    45: "3840 × 2160, 25 Hz",
    46: "3840 × 2160, 30 Hz",
    47: "4096 × 2160, 24 Hz",
    48: "4096 × 2160, 25 Hz",
    49: "4096 × 2160, 30 Hz",
}


def hardware(entry) -> Hardware:
    return Hardware(entry.data.get(CONF_HARDWARE))


def enabled_inputs(entry) -> list[int]:
    """Inputs with a card that are switched on in the settings (all of them until chosen)."""
    chosen = entry.options.get(CONF_ENABLED_INPUTS, {})
    return [n for n in hardware(entry).inputs if chosen.get(str(n), True)]


def enabled_outputs(entry) -> list[int]:
    chosen = entry.options.get(CONF_ENABLED_OUTPUTS, {})
    return [n for n in hardware(entry).outputs if chosen.get(str(n), True)]


# Buttons offered in the settings: CEC key name -> label. The first group goes on media
# players, the rest become button entities.
PLAYBACK = {
    "play": "Play",
    "pause": "Pause",
    "stop": "Stop",
    "previous": "Previous",
    "next": "Next",
}
REMOTE = {
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "select": "Select",
    "back": "Back",
    "root_menu": "Home",
    "contents_menu": "Menu",
    "setup_menu": "Settings",
    "info": "Info",
    "guide": "Guide",
    "rewind": "Rewind",
    "fast_forward": "Fast forward",
    "channel_up": "Channel up",
    "channel_down": "Channel down",
}
DEFAULT_SOURCE_BUTTONS = [*PLAYBACK, "up", "down", "left", "right", "select", "back", "root_menu"]


def loops(entry) -> dict[int, int]:
    """Input -> output, for receivers wired back into the matrix."""
    chosen = entry.options.get(CONF_LOOP, {})
    return {chosen[str(n)]: n for n in enabled_outputs(entry) if chosen.get(str(n))}


def usb_computers(entry) -> list[int]:
    """Enabled inputs whose computer can be controlled (not a looped receiver's)."""
    inputs, skip = hardware(entry).inputs, loops(entry)
    use = entry.options.get(CONF_USE_USB, {})
    return [n for n in enabled_inputs(entry) if use.get(str(n)) and inputs[n].takes_computer and n not in skip]


def paired_usb(entry) -> dict[int, str]:
    """Enabled output -> the port its keyboard is on."""
    ports, pairs = hardware(entry).usb_keyboards(), entry.options.get(CONF_PAIR_USB, {})
    return {n: pairs[str(n)] for n in enabled_outputs(entry) if pairs.get(str(n)) in ports}


def shared_usb(entry) -> dict[str, list[int]]:
    """Keyboards paired with more than one output -> those outputs."""
    users: dict[str, list[int]] = {}
    for output, keyboard in paired_usb(entry).items():
        users.setdefault(keyboard, []).append(output)
    return {k: outputs for k, outputs in users.items() if len(outputs) > 1}


def usb_name(entry, keyboard: str) -> str:
    """'in1' -> 'Input 1 · Desk'."""
    kind, conf, number = ("Input", CONF_INPUTS, keyboard[2:]) if keyboard.startswith("in") else (
        "Output", CONF_OUTPUTS, keyboard[3:])
    port, name = f"{kind} {number}", entry.options.get(conf, {}).get(number)
    return f"{port} · {name}" if name and name != port else port


def cec_sources(entry) -> list[int]:
    """Enabled inputs that can be controlled; a looped receiver is controlled at its output."""
    inputs, skip = hardware(entry).inputs, loops(entry)
    return [n for n in enabled_inputs(entry) if inputs[n].has("cec") and n not in skip]


def player_buttons(options, output: int) -> list[str]:
    chosen = options.get(CONF_PLAYER_BUTTONS, {}).get(str(output), PLAYBACK)
    return [key for key in PLAYBACK if key in chosen]


def source_buttons(options, number: int) -> list[str]:
    chosen = options.get(CONF_SOURCE_BUTTONS, {}).get(str(number), DEFAULT_SOURCE_BUTTONS)
    return [key for key in (*PLAYBACK, *REMOTE) if key in chosen]
