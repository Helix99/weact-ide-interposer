# The interposer, rev B

"WeAct Logic Analyzer V2 5 V IDE Interposer": 71.1 x 90 mm, two layers, KiCad 10. ERC, DRC and schematic parity are clean, and the gerbers match the PCB file.

| File | What |
|---|---|
| `weact_interposer.kicad_pro`, `.kicad_sch`, `.kicad_pcb` | The KiCad project. It uses only KiCad's own symbol and footprint libraries |
| `fabrication/weact_interposer_schematic.pdf` | Schematic |
| `fabrication/weact_interposer_gerbers.zip` | Gerbers and drill files, ready to upload to a board maker (unpacked in `fabrication/gerbers/`) |
| `fabrication/weact_interposer_bom.csv` | Parts list, exported from KiCad. It lists every position: see "Parts to fit" before you order |

![Bottom side](images/board-bottom.png)

## Circuit

Each of the 16 channels is built the same way:

```
IDE pin ── R50+n 100R ──┬── 74LVC245A A input ··· B output ── R33+n 220R ── J1 ── analyser channel n
                        ├── R17+n 100k to GND
J2 pin ─── R1+n  100R ──┘   (fitted only for a swapped channel)
```

- U1 carries channels 0 to 7 and U2 carries channels 8 to 15. Both run from J3 at 3.3 V, always enabled, in the direction from the bus to the analyser.
- 74LVC245A inputs accept up to 5.5 V with a 3.3 V supply, and also with no supply, so the order in which you power things does not matter.
- The 100R resistors isolate the bus from the buffer. The 100k resistors stop the inputs floating. The 220R resistors protect the buffers if an analyser pin ever drives.
- The board only listens. It cannot drive the IDE bus.

## Parts to fit

| Fit | Parts | Why |
|---|---|---|
| Yes | U1, U2: **SN74LVC245AN**, DIP-20 | The buffers. Not HC or HCT: those are not 5 V tolerant at 3.3 V |
| Yes | R50 to R65, 100R, 0805 | The path from the IDE pins to the buffers |
| Yes | R17 to R32, 100k, 0805 | Pull-downs for released or unconnected lines |
| Yes | R33 to R48, 220R, 0805 | Output protection |
| Yes | C2, C3, 100 nF, 0805 | Decoupling. Without them, ground bounce shows up as false edges |
| Yes | C1, 10 uF, 0805 | Bulk capacitance |
| Yes | J1, 2x10 socket, 2.54 mm | The analyser. **Goes on the bottom of the board** |
| Yes | J3, 1x2 header | 3.3 V in |
| Yes | J4, J5, 2x20 boxed headers | The IDE bus. **Pull out pin 20 of each**, or a keyed cable will not fit |
| **No** | R1 to R16, 100R, 0805 | Only for a channel that you swap ([guide, section 5](../docs/GUIDE.md#5-swapping-a-channel)). With both R1+n and R50+n fitted, a signal on J2 fights the IDE line |
| For swaps | J2, 2x10 header | Probe inputs |
| Optional | R49 1k and D1 | Power LED |

## Connectors

| Ref | Pins |
|---|---|
| J1, analyser | 1, 2, 19, 20 are GND. Pin 18 − n is channel n: pin 18 is channel 0, pin 3 is channel 15 |
| J2, probe inputs | The same order as J1. 0 to 5.5 V |
| J3, power | Pin 1 is +3.3 V, pin 2 is GND |
| J4 "IDE HOST", J5 "IDE DRIVE" | Standard 40-pin ATA numbering, wired straight through. They are one bus, so either can go on the cable |

WeAct did not publish the pin map of the analyser's header when this was designed. J1's map was worked out, then confirmed by captures. Before first use, check with a meter that your analyser's header has ground on the four pins above.
