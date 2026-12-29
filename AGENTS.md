# Instructions for AI agents

This repository lets you see an IDE (parallel ATA) bus: a WeAct Logic Analyzer V2 on a 5 V interposer board, driven from the command line. You take a capture, get a verified file, and run a tool that decodes or measures it. Use it to check what a drive, an emulator, a controller or a driver really does, in place of guessing from its code.

Work from the repository's root. You need Python 3 with numpy.

## Limits on what you may do

- **You cannot see or touch the bench.** Wiring, soldering, power supplies and plugging things in are the person's work. Ask for one clear step at a time and wait for them to confirm it.
- **Never suggest connecting the analyser to an IDE bus without the interposer**, or 5 V on J3. Either can destroy the analyser. If the wiring is unclear, stop and ask. The full rules are in `docs/GUIDE.md` section 2.
- The analyser only listens, so capturing is safe for the bus. **Making the host do something is not**: a disk write test destroys data. Ask before you start one, unless the person already told you which disk may be overwritten.
- Do not reset or power-cycle the host without permission.
- Captures hold bytes from the disk, and `la_capture.py info --json` prints the analyser's serial number. Ask before you publish either.

## Before the first capture of a session

1. Ask which channels are swapped, or look for `LA_SWAPS`. **No tool can detect a wrong channel name.** It gives results that look fine and are false. As built there are no swaps; DMA work needs `12=DMARQ,13=DMACK`.

   ```sh
   export LA_SWAPS=12=DMARQ,13=DMACK,14=INTRQ      # only if the board is wired that way
   ```

   If your shell does not keep variables between commands, put it in front of each one or use `--swap`.
2. `python3 tools/la_capture.py info --json`: `found` and `usb3` must both be true.
3. With the host on and idle, `python3 tools/la_check.py idle` must exit 0.

If `sigrok-cli` is missing, run `scripts/build_sigrok_cli.sh`. It does not use sudo, but its packages and the udev rule do: give those commands to the person.

With no hardware, use the files in `examples/`. Every analysis tool works on them, and `examples/README.md` gives the right answers, so they are also a check that you are using the tools properly.

## Taking a capture

```sh
python3 tools/la_capture.py take --out captures/NAME.sr --ms 20 --json
```

| Exit | Meaning | Do this |
|---|---|---|
| 0 | Complete | Go on |
| 2 | Bad arguments; nothing ran | Read the message. An existing `--out` file is never overwritten |
| 3 | No analyser, or no `sigrok-cli` | Ask the person to check the USB cable and close the GUI |
| 4 | The trigger never fired | Did the host do anything? Is the condition right? |
| 5 | No data, or too little | The USB link dropped. Use `--ms 20` and no trigger, and ask for a port with no hub |

**Capturing an event** (a reset, a command, a driver loading). A triggered capture blocks until it fires, so:

1. Start it **in the background**, with a `--timeout` longer than the person will need: `--trigger command --ms 50 --timeout 300`.
2. Wait about 4 seconds for it to arm.
3. Cause the event, or ask the person to.
4. Wait for the process to end, and check its exit status.

**Capturing steady traffic** (a long read or write, and all DMA). Start the transfer, wait about 3 seconds, then take 20 ms with no trigger. This is the most reliable way.

Run one capture at a time. Do not call `sigrok-cli` directly: it exits 0 on several kinds of failure. Do not kill a `sigrok-cli` or GUI that you did not start.

## Choosing a tool

| Question | Command |
|---|---|
| What did the host and drive say to each other? | `la_driver.py --file X.sr`, then read `X_timeline.txt` |
| Was the drive found? | `la_check.py reset --file X.sr --model TEXT` |
| Are the PIO data blocks the right length, with the right Status? | `la_check.py blocks --file X.sr` (needs all of DD0 to DD7) |
| Is the PIO timing right? | `la_measure.py X.sr --mode 0-4` |
| Is the Multiword DMA timing right? | `la_measure.py dma X.sr --mode mw0-mw2 --window-from-start --tolerance 5 --check` |
| Is the Ultra DMA timing right? | `la_udma.py X.sr --mode 0-2 --check` |
| When did a line move? | `la_edges.py X.sr --only INTRQ,DIOR --from MS --max 40` |
| Something else | `from la_measure import load_sr` (in `tools/`) gives the rate, names and samples as a numpy array |

`--mode` only chooses the limits. It does not detect the mode, so find out which one the host set: a SET FEATURES command (EFh) with Features 03h gives it in Sector Count.

A timeline can run to thousands of lines. Search it, or read the part you need. Never print the samples: 20 ms is 4 million of them.

## Reading the result

- **±5 ns** between lines on one buffer chip, **±11 ns** between a strobe and a data line. Closer to a limit than that is "unresolved": say so, and do not call it a pass or a violation. See `docs/MEASURING.md` section 4.
- **One capture is not proof of the worst case.** Say how many cycles it held.
- **`n=0` means not measured**, not passed. Data times need data that changes.
- **A right sample count does not prove that the stream is whole.** Pieces have gone missing from a 1 s capture with no error. If a block stops half way or a time is impossible, repeat with 100 ms or less before you report a fault.
- Bytes marked `?` have bits that were not sampled, which read as 0: with DD6 swapped out, `ACh?` may be ECh. Without DD4, device 1 looks like device 0.
- Only the low byte of each 16-bit word is seen. You cannot verify data or the Ultra DMA CRC from a capture.
- A released bus looks the same as a held one.

When you report, give the capture's file name, sample rate and length, the swaps, the command you ran, the figure with its limit, and what the capture could not show.

## Changing this repository

- Run `python3 -m pytest tests` (numpy and pytest). No hardware is needed.
- `tests/fake_sigrok_cli.py` stands in for the analyser. A change that passes there has **not** been proven on hardware: say so.
- The channel map is in three places that must agree: `BASE_CHANNELS` in `tools/la_capture.py`, `DEFAULT_NAMES` in `tools/la_measure.py`, and the table in `docs/GUIDE.md` section 4. The schematic decides.
- After a change to the board, run ERC and DRC (`kicad-cli sch erc`, `kicad-cli pcb drc --schematic-parity`), then export the gerbers and the zip again.
