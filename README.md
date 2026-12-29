# IDE bus analysis with the WeAct Logic Analyzer V2

A 5 V IDE (parallel ATA) interposer board for the [WeAct Studio Logic Analyzer V2](https://github.com/WeActStudio/WeActStudio.U3LogicAnalyzer), a command-line build of its software, and Python tools that check and measure what was captured: PIO, Multiword DMA and Ultra DMA modes 0 to 2.

The analyser samples 16 channels at 200 MS/s over USB 3, but its inputs are rated for 1.0 to 3.3 V and an IDE bus runs at 5 V. The interposer sits on the IDE cable and buffers 16 of the bus lines down to 3.3 V.

Everything runs from the command line with useful exit codes, so an AI coding agent can use it too: see [AGENTS.md](AGENTS.md).

![The interposer, top side (KiCad render)](hardware/images/board-top.png)

## What is here

| Folder | Contents |
|---|---|
| [hardware/](hardware/README.md) | KiCad 10 project, schematic PDF, gerbers and parts list of the interposer, rev B |
| [scripts/build_sigrok_cli.sh](scripts/build_sigrok_cli.sh) | Builds a `sigrok-cli` that can drive the analyser |
| [patches/](patches/) | The one patch that build needs |
| [tools/](docs/SOFTWARE.md#the-tools) | Capture, check and measure |
| [examples/](examples/README.md) | Real captures, so that you can try the tools with no hardware |
| [docs/GUIDE.md](docs/GUIDE.md) | Connecting it, the channel map, swapping channels, capturing, troubleshooting |
| [docs/MEASURING.md](docs/MEASURING.md) | What can be measured, how accurately, and what cannot |
| [docs/SOFTWARE.md](docs/SOFTWARE.md) | What was changed in the analyser software, and every tool |
| [AGENTS.md](AGENTS.md) | Instructions for AI agents (`CLAUDE.md` points to it) |

## Try it without hardware

Needs Python 3 and numpy.

```sh
python3 tools/la_check.py reset --file examples/reset-identify.sr      # decode a BIOS finding a drive
python3 tools/la_measure.py examples/reset-identify.sr --mode 0        # PIO timing against the ATA limits
python3 tools/la_udma.py examples/udma2-read.sr                        # Ultra DMA mode 2 timing
```

## Quick start with hardware

> [!WARNING]
> - Never connect the analyser straight to an IDE cable or drive: the bus is 5 V. Use the interposer.
> - Power the interposer's J3 from **3.3 V only**. With 5 V there, the buffers put 5 V into the analyser.
> - Fit **LVC** buffers (SN74LVC245A). An HC245 or HCT245 at 3.3 V does not tolerate 5 V inputs.

1. Build the board ([hardware/README.md](hardware/README.md)).
2. Build the software. The script lists the packages it needs and does not use sudo:

   ```sh
   scripts/build_sigrok_cli.sh
   ```

   Install WeAct's udev rule with the command that it prints at the end.
3. With the host powered off, put the interposer on a spare connector of the IDE cable, plug in the analyser, feed 3.3 V to J3, and connect the analyser to a USB 3 port on the PC itself ([docs/GUIDE.md](docs/GUIDE.md)).
4. Power the host on, leave it idle, and check the set-up:

   ```sh
   python3 tools/la_capture.py info
   python3 tools/la_check.py idle
   ```
5. Capture something. This waits for the next ATA command, then lists every register access:

   ```sh
   python3 tools/la_capture.py take --out captures/cmd.sr --ms 50 --trigger command
   python3 tools/la_driver.py --file captures/cmd.sr
   ```

## Status

The interposer and the original versions of these tools were used to bring up an IDE drive emulator against an Intel ICH2 host, from PIO mode 0 to Ultra DMA mode 2. The example captures come from that work.

For this repository the tools were made independent of that project. The published versions are tested on the example captures and against a stand-in `sigrok-cli`, and the build script was run from scratch on Linux. With a real analyser and nothing connected to its inputs, they found it, took complete 20 ms captures at 200 MHz, and reported a dropped USB link correctly. **The published versions have not yet been run on a live IDE bus.** Only Linux has been used.

Known limits: one analyser stream cannot be trusted much beyond 100 ms at 200 MHz ([docs/GUIDE.md](docs/GUIDE.md#8-problems-and-what-to-do)), and modes above Ultra DMA 2 are not covered.

## Tests

```sh
pip install numpy pytest
python3 -m pytest tests
```

## Credits and licence

- The analyser, its libsigrok driver and its GUI are by [WeAct Studio](https://github.com/WeActStudio/WeActStudio.U3LogicAnalyzer), based on work by Q2H2.
- [sigrok](https://sigrok.org) provides libsigrok, libsigrokdecode, `sigrok-cli` and PulseView.

Neither project's source is copied here; the build script downloads both. This is an independent project, not affiliated with WeAct Studio or sigrok.

GPL-3.0-or-later, see [LICENSE](LICENSE). It covers the software, the documents and the board design, which come with no warranty: check the board against your own hardware before you connect it.
