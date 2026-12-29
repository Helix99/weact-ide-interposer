# Using the interposer and the analyser

## 1. What you need

- A WeAct Logic Analyzer V2 (CH32H417, USB `1a86:5537`) running its logic-analyser firmware.
- The interposer ([hardware/README.md](../hardware/README.md)).
- A 3.3 V supply. A bench supply with a current limit of about 50 mA is a good choice.
- A USB 3 cable, and a USB 3 port on the PC itself. Do not use a hub.
- An IDE cable with a spare connector.
- A Linux PC. A capture at 200 MHz needs 400 MB of memory per second.

## 2. Safety

1. **Never connect the analyser to an IDE line without the interposer.** The analyser's inputs are rated 1.0 to 3.3 V, and no 5 V tolerance is documented. Every connector on an IDE cable is the same 5 V bus.
2. **Do not use resistor dividers instead.** Ones stiff enough to keep fast edges load the bus's pull-ups; ones light enough not to load it slow the edges by tens of ns.
3. **J3 takes 3.3 V only.** Measure the supply before you connect it.
4. **Leave J2 empty**, except on a channel that you have swapped (section 5).
5. Connect and disconnect the interposer only with the host powered off.
6. Pin 1 goes to pin 1.
7. While the analyser is on the interposer, run only its logic-analyser firmware. Its CMSIS-DAP probe app drives pins, which would fight the buffers.

## 3. Setting up

1. Power the host off.
2. Plug a spare connector of the IDE cable into J4 or J5. On an 80-conductor cable, put the drive on the end (black) connector and the interposer on the middle (grey) one.
3. Plug the analyser into J1 from below, with its USB end where the silkscreen says "ANALYZER USB END".
4. Connect 3.3 V to J3.
5. Connect the analyser to the PC, then run `python3 tools/la_capture.py info`. It must say that 200 MHz is offered. If it does not, the link is USB 2 (section 8).
6. Power the host on and let it sit idle, for example at a DOS prompt or in the BIOS set-up. Run `python3 tools/la_check.py idle`.

`la_check.py idle` passes when a 1 s stream at 200 MHz arrives complete and IORDY, DIOR- and DIOW- all read high. That proves the 3.3 V supply and the channel order. Select and address lines keep the last access's value, so they prove nothing at idle. The host must be **on**: a powered-off host pulls every line low.

## 4. The channels

All buffers are non-inverting, so an active-low signal reads 0 when it is asserted. These names are the ones that the tools use in capture files:

| Channel | Name | Signal | IDE pin | IDE resistor | J2 resistor | J2 pin |
|---|---|---|---|---|---|---|
| 0 | CS1 | CS1- | 38 | R50 | R1 | 18 |
| 1 | CS0 | CS0- | 37 | R51 | R2 | 17 |
| 2 | DA2 | DA2 | 36 | R52 | R3 | 16 |
| 3 | DA0 | DA0 | 35 | R53 | R4 | 15 |
| 4 | DA1 | DA1 | 33 | R54 | R5 | 14 |
| 5 | IORDY | IORDY | 27 | R55 | R6 | 13 |
| 6 | DIOR | DIOR- | 25 | R56 | R7 | 12 |
| 7 | DIOW | DIOW- | 23 | R57 | R8 | 11 |
| 8 | DD0 | DD0 | 17 | R58 | R9 | 10 |
| 9 | DD1 | DD1 | 15 | R59 | R10 | 9 |
| 10 | DD2 | DD2 | 13 | R60 | R11 | 8 |
| 11 | DD3 | DD3 | 11 | R61 | R12 | 7 |
| 12 | DD4 | DD4 | 9 | R62 | R13 | 6 |
| 13 | DD5 | DD5 | 7 | R63 | R14 | 5 |
| 14 | DD6 | DD6 | 5 | R64 | R15 | 4 |
| 15 | DD7 | DD7 | 3 | R65 | R16 | 3 |

**Not sampled** as built: RESET-, DD8 to DD15, DMARQ, DMACK-, INTRQ, IOCS16-, PDIAG-, DASP- and CSEL. Only the low byte of each data word is seen.

Which register a strobe touches:

| CS0- | CS1- | DA2 DA1 DA0 | Read (DIOR-) | Write (DIOW-) |
|---|---|---|---|---|
| 0 | 1 | 0 0 0 | Data | Data |
| 0 | 1 | 0 0 1 | Error | Features |
| 0 | 1 | 0 1 0 | Sector Count | Sector Count |
| 0 | 1 | 0 1 1 | LBA Low | LBA Low |
| 0 | 1 | 1 0 0 | LBA Mid | LBA Mid |
| 0 | 1 | 1 0 1 | LBA High | LBA High |
| 0 | 1 | 1 1 0 | Device | Device |
| 0 | 1 | 1 1 1 | Status | Command |
| 1 | 0 | 1 1 0 | Alternate Status | Device Control |

In a Status byte, DD7 is BSY, DD6 DRDY, DD5 DF, DD3 DRQ and DD0 ERR.

## 5. Swapping a channel

To sample another line, give up one of DD1 to DD6. Keep DD0 and DD7, which carry ERR and BSY, and keep the strobes and addresses, which every tool needs.

1. Remove the channel's IDE resistor.
2. Fit its J2 resistor (100R).
3. Run a short jumper from its J2 pin to the signal. An IDE line can be taken from whichever of J4 and J5 has no cable. A signal from another board needs a common ground.
4. Tell the tools, with `--swap` or once for all of them:

   ```sh
   export LA_SWAPS=12=DMARQ,13=DMACK,14=INTRQ
   ```

| To sample | Channel, gives up | Remove | Fit | Wire J2 pin | To IDE pin | Needed for |
|---|---|---|---|---|---|---|
| DMARQ | 12, DD4 | R62 | R13 | 6 | 21 | All DMA timing |
| DMACK- | 13, DD5 | R63 | R14 | 5 | 29 | All DMA timing |
| INTRQ | 14, DD6 | R64 | R15 | 4 | 31 | Interrupt checks |
| RESET- | 11, DD3 | R61 | R12 | 7 | 1 | Reset timing |

What each swap costs:

- The tools show decoded bytes with the missing bits as 0 and mark them with `?`. Without DD6, command ECh reads `ACh?`.
- Any swap of a data line makes `la_check.py blocks` fail, because it needs whole command codes and byte counts. `la_check.py reset` leaves that part out.
- Without DD4, device 0 and device 1 cannot be told apart.
- Without DD3, DRQ is not seen.

To undo a swap, remove the J2 resistor and fit the IDE resistor again.

## 6. First use

1. Read the chips: LVC245A.
2. Measure J3: 3.3 V.
3. With a meter, check that pins 1, 2, 19 and 20 of the analyser's header connect to its USB shield.
4. Run `la_check.py idle`. If it says that the channel order is reversed, the analyser is the wrong way round or its header differs from J1.
5. Run `la_check.py reset --model TEXT`, with the start of your drive's model name, and reset the host when it says "Armed". This proves the data, address and strobe lines end to end. The drive must be device 0 (master).

## 7. Capturing

```sh
python3 tools/la_capture.py take --out captures/x.sr --ms 20                       # now
python3 tools/la_capture.py take --out captures/x.sr --ms 50 --trigger command     # at the next ATA command
```

| `--trigger` | Starts at |
|---|---|
| `none` | Once, with no trigger |
| `write` | Any register write |
| `command` | A write to the Command register |
| `data-read`, `data-write` | A PIO access to the Data register |
| `dma` | DMACK- falling. Needs the DMACK- swap |
| for example `DIOR=f,CS0=0` | Your own sigrok condition. Types: `0`, `1`, `r`, `f`, `e`. All parts must hold in the same sample |

Things to know:

- **Arm first, then act.** Start the capture, allow about 4 seconds, then start the activity on the host.
- **The trigger is software.** The analyser streams all the time and the PC searches the stream, so the USB link must hold for as long as you wait.
- **For steady traffic, use no trigger.** Start a long transfer, wait a few seconds, then take 20 ms. This is the most reliable way to capture DMA.
- **Use data that changes.** Data setup and hold times can only be seen when the data lines move. Alternate 55h and AAh, or use a counting pattern.
- **Longer captures need a lower rate.** `--rate 50M --ms 2000` holds as many samples as 500 ms at 200 MHz. For a whole BIOS detection use 20 to 50 MHz.

Checks and listings:

| Command | Use |
|---|---|
| `la_check.py reset` | The BIOS finds the drive: commands, Status, IDENTIFY, DRQ blocks |
| `la_check.py blocks --ms 100` | Every DRQ block during a disk test has the right length and Status |
| `la_check.py reset --iordy reads` | IORDY goes low only inside reads, within tA and tB (also `--iordy never`) |
| `la_driver.py capture` | A driver's probing: every register access from its first write, 5 s at 20 MHz |
| `la_measure.py`, `la_measure.py dma`, `la_udma.py` | Timing ([MEASURING.md](MEASURING.md)) |

Keep a note beside each capture that you save: the drive and host, their transfer mode, the trigger, and any swap.

## 8. Problems, and what to do

| Symptom | Cause and fix |
|---|---|
| "no analyser found" | `lsusb` must show `1a86:5537`. Install the udev rule and replug. Close the GUI: only one program can hold the analyser |
| 200 MHz is not offered | A USB 2 link. Use a USB 3 cable and port with no hub. `/sys/bus/usb/devices/*/speed` reads 5000 for USB 3 |
| Fewer samples than asked for, or a triggered capture ends with no data | The USB 3 link dropped. Through a hub it dropped after 34 to 114 ms. Move the analyser to a port on the PC, or take 20 ms with no trigger |
| "no data on the first start" | Normal after a capture of about 100 ms or more. The tools start again by themselves |
| **The sample count is right but the traffic makes no sense**, for example a block that stops half way | **Pieces of the stream can go missing without any error.** It happened in a 1 s capture at 200 MHz. Repeat it with 100 ms or less before you blame the hardware |
| The trigger never fires | Check the condition against section 4, and that the host really did something |
| Every channel reads 0 | J3 has no power, or the host is off |
| Data timing "cannot be timed" | The data did not change. Use a changing pattern |
| "annotation class/row IDs contain duplicates" | Many protocol decoders do not load in this build. Capture with it, and decode with your distribution's `sigrok-cli` ([SOFTWARE.md](SOFTWARE.md#protocol-decoders)) |
