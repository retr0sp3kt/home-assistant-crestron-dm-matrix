# Crestron DM Matrix

A Home Assistant integration for a Crestron DigitalMedia matrix behind a Crestron processor: routing, HDMI-CEC, room
players and USB keyboard switching.

> **You need a matching program on the processor.** The integration talks to a SIMPL Windows program, which isn't
> included here. [PROTOCOL.md](PROTOCOL.md) lists every signal that program has to provide, so you can build your own.
> Without one, the integration has nothing to connect to.

Tested on one system: an RMC3 with a DM-MD32x32 and Home Assistant 2026.12.2. Nothing about that system is built in:
the program tells Home Assistant which cards the matrix has, and only what those cards can do is offered.

## What you get

- **A media player per output**, to pick its source and, over CEC, control the TV or receiver on it.
- **A media player and remote buttons per input**, for sources that listen to CEC.
- **Rooms**: one player that combines a receiver's power, volume and sound modes with the matrix's sources, the
  source's own player (title, artist, progress, play and pause) and the TVs that should turn on with it. Sources can be
  listed twice, through the receiver or straight to the TV, and each can have its own volume trim.
- **USB pairing**: a keyboard on a DM wall plate or receiver controls whichever computer its output is showing.
- **Output level and resolution** on cards that support them, with a sensor for the picture really being sent.
- **Health check**: optional notices when the matrix or one of its cards drops off the network.
- **CEC tools**: the actions `crestron_matrix.send_cec` and `crestron_matrix.send_key`, and the event
  `crestron_matrix_cec_received`.

## Install

1. In Home Assistant's Marketplace (formerly HACS), add `https://github.com/retr0sp3kt/home-assistant-crestron-dm-matrix` as a
   custom repository of type **Integration**, then download **Crestron DM Matrix**.
2. Restart Home Assistant.
3. Go to **Settings > Devices & services > Add integration** and pick **Crestron DM Matrix**.
4. Enter the port the processor connects to (16385 unless your program uses another).
5. Point the program's TCP/IP Client at Home Assistant's address and that port, and load it.

To install by hand, copy `custom_components/crestron_matrix` into your `config/custom_components` folder instead.

The processor connects to Home Assistant, not the other way round, so a firewall between them has to allow that
direction. The connection isn't encrypted or password protected: keep both on a network you trust.

## Set up

Once the program has described its cards, the integration's settings button has four pages. Nothing is stored until
**Save and close**.

| Page | What's there |
|---|---|
| Inputs | Name, enabled, CEC buttons, audio only, the source's own player, volume trim, Use USB |
| Outputs | Name, enabled, the TV's HDMI socket, the input a receiver comes back on, resolution, Pair USB |
| Rooms | Name, output, receiver and the TVs that turn on with it |
| Health check | The matrix's own address; leave it empty to turn the check off |

## Good to know

- Keyboards work through DMC-4K-HD input cards, but mice and touchpads didn't on the system this was tested on (card
  firmware 1.2911.00027). Both worked with the computer on a DM-TX-201-C transmitter.
- After swapping a card in the matrix, update the program too, so it describes the new card.

## Tests

The tests run a real Home Assistant core against a simulated processor. With a Python that has Home Assistant
installed, give each one its own empty folder:

```bash
python tests/e2e_v2_test.py <empty folder>
python tests/e2e_rooms_test.py <empty folder>
python tests/e2e_usb_test.py <empty folder>
python tests/e2e_health_test.py <empty folder>
```

The settings-page text in `strings.json` and `translations/en.json` is generated: change it in `tools/gen_strings.py`
and run that.

Not affiliated with or endorsed by Crestron. Crestron and DigitalMedia are trademarks of Crestron Electronics, Inc.

Released under the [MIT License](LICENSE).
