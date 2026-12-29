# What the processor's program has to provide

The program connects to Home Assistant with a **TCP/IP Client** symbol (default port 16385) wired to an
**Intersystem Communications** (XSIG) symbol with 512 analog/serial signals and 128 digital signals. All numbers below
are fixed; ports 1-32 follow each other in every block. Signals for cards you don't have can stay unused.

"To HA" is an input of the XSIG symbol, "from HA" an output.

## Analog and serial signals

| Join | Type | Direction | Meaning |
|---|---|---|---|
| 1-32 | analog | both | Output n: input it shows (0 = nothing). The feedback confirms the route. |
| 33-64 | serial | both | Output n: raw CEC frames to and from the display |
| 65-96 | serial | both | Input n: raw CEC frames to and from the source |
| 97-128 | analog | from HA | Output n: HDMI physical address of the matrix at that display (0x1000 = its HDMI 1) |
| 129-160 | serial | to HA | Output n: description (see below) |
| 161-192 | serial | to HA | Input n: description |
| 193-224 | analog | both | Output n: analog audio level, 0-65535 |
| 225-256 | analog | both | Input n: free-run picture off (0 = the card makes a picture when it has no video) |
| 257-288 | analog | to HA | Output n: width really being sent |
| 289-320 | analog | to HA | Output n: height |
| 321-352 | analog | to HA | Output n: frames per second |
| 385 | serial | to HA | Description of the matrix |
| 401-432 | analog | both | Keyboard on input n: the input whose computer it controls (0 = none) |
| 433-464 | analog | both | Keyboard on output n's receiver: the same |
| 465-496 | analog | both | Output n: scaler resolution number (0 = match the display) |

Other joins up to 512 are reserved.

## Digital signals

XSIG numbers these after the 512 above, so digital 1 is join 513 on the wire.

| Digital | Direction | Meaning |
|---|---|---|
| 1-32 | to HA | Input n: video detected |
| 1-32 | from HA | Output n: CEC passthrough off |
| 33-64 | to HA | Input n: card online |
| 65-96 | to HA | Output n: card online |
| 97-128 | to HA | Input n: a computer is plugged into the card's USB port |
| 97 | from HA | Describe: send every description now (pulse) |

## Descriptions

On the describe pulse, send one line for every port that has a card, and one for the matrix:

    v=1;matrix=DM-MD32x32;inputs=32;outputs=32
    v=1;model=DMC-4K-HD;card=9;online;cec;usbpc
    v=1;model=DMC-4K-HDO;card=33;online;cec;level;scaler

`card` is the card's slot in the matrix; outputs with the same number are shown as one card. The words after it say what
the port can do, and Home Assistant only offers what's listed:

| Word | The port has |
|---|---|
| `online` | A card online signal |
| `cec` | CEC transmit and receive |
| `level` | An analog audio level (outputs) |
| `scaler` | A resolution setting and readings (outputs) |
| `freerun` | A free-run picture (inputs) |
| `usbpc` | Its own USB port for a computer (inputs) |
| `usbkeys` | Room for a DM transmitter, wall plate or receiver, which can have a keyboard |

## What the program does by itself

- **CEC passthrough.** Frames between a source and the displays showing it are relayed by the program, including the
  address changes that needs. Home Assistant only switches it off per output (digital 1-32).
- **USB breakaway** has to be on, so USB can be routed separately from the picture.
- After connecting, Home Assistant sends the XSIG update request (`0xFD`); the symbol answers with all current values.
