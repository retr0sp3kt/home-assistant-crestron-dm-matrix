"""HDMI-CEC frames. First byte is initiator/destination; the matrix is Playback 1 (4)."""

from __future__ import annotations

import re

TO_TV = 0x40
TV_ADDRESSES = (0, 14)  # a TV is 0, or 14 when another TV-type device already holds 0


def to(address: int, frame: bytes) -> bytes:
    """The same frame, from the matrix (4) to another logical address."""
    return bytes(((frame[0] & 0xF0) | address,)) + frame[1:]
TO_RECEIVER = 0x45  # AV receiver (audio system)
TO_SOURCE = 0x04  # from TV to playback device; the bridge corrects the destination

POWER_ON = bytes((TO_TV, 0x04))  # Image View On
STANDBY = bytes((TO_TV, 0x36))
ACTIVE_SOURCE = bytes((0x4F, 0x82))  # the bridge appends the right physical address
GIVE_POWER_STATUS = bytes((TO_TV, 0x8F))
RECEIVER_STANDBY = bytes((TO_RECEIVER, 0x36))
FIND_RECEIVER = bytes((TO_RECEIVER, 0x8F))  # any answer proves there is one
SYSTEM_AUDIO_REQUEST = bytes((TO_RECEIVER, 0x70))  # plus address; wakes a receiver
GIVE_AUDIO_STATUS = bytes((TO_RECEIVER, 0x71))

SOURCE_STANDBY = bytes((TO_SOURCE, 0x36))
GIVE_SOURCE_POWER = bytes((TO_SOURCE, 0x8F))

OP_STANDBY = 0x36
OP_ACTIVE_SOURCE = 0x82
OP_KEY_PRESS = 0x44
OP_KEY_RELEASE = 0x45
OP_REPORT_POWER = 0x90
OP_REPORT_AUDIO = 0x7A

KEYS = {
    "select": 0x00, "up": 0x01, "down": 0x02, "left": 0x03, "right": 0x04,
    "root_menu": 0x09, "setup_menu": 0x0A, "contents_menu": 0x0B, "back": 0x0D,
    "0": 0x20, "1": 0x21, "2": 0x22, "3": 0x23, "4": 0x24,
    "5": 0x25, "6": 0x26, "7": 0x27, "8": 0x28, "9": 0x29,
    "channel_up": 0x30, "channel_down": 0x31, "input_select": 0x34, "info": 0x35,
    "power": 0x40, "volume_up": 0x41, "volume_down": 0x42, "mute": 0x43,
    "play": 0x44, "stop": 0x45, "pause": 0x46, "rewind": 0x48, "fast_forward": 0x49,
    "next": 0x4B, "previous": 0x4C, "guide": 0x53,
    "power_toggle": 0x6B, "power_off": 0x6C, "power_on": 0x6D,
}  # fmt: skip


def key_frames(header: int, key: str) -> tuple[bytes, bytes]:
    """Press and release frames for a remote-control key."""
    return bytes((header, OP_KEY_PRESS, KEYS[key])), bytes((header, OP_KEY_RELEASE))


def parse_frame(text: str) -> bytes:
    """Parse '40:04', '40 04', '\\x40\\x04' or '4004' into a CEC frame."""
    digits = re.sub(r"\\x|0x|[\s:,]", "", text.strip(), flags=re.IGNORECASE)
    frame = bytes.fromhex(digits)
    if not 1 <= len(frame) <= 16:
        raise ValueError("a CEC frame is 1 to 16 bytes")
    if 0xFF in frame:
        raise ValueError("0xFF cannot be carried by the Crestron link")
    return frame


def parse_physical_address(text: str) -> int:
    """'2' (the TV's HDMI 2) or '1.2.0.0' -> 16-bit physical address."""
    parts = [int(p) for p in str(text).strip().split(".")]
    if len(parts) == 1:
        parts += [0, 0, 0]
    if len(parts) != 4 or not 1 <= parts[0] <= 14 or any(not 0 <= p <= 14 for p in parts):
        raise ValueError("use an HDMI number such as 2, or an address such as 1.2.0.0")
    return parts[0] << 12 | parts[1] << 8 | parts[2] << 4 | parts[3]
