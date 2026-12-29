# The software

## What was changed

WeAct publish their [analyser software](https://github.com/WeActStudio/WeActStudio.U3LogicAnalyzer): a modified libsigrok with a driver for the analyser, a modified libsigrokdecode, and a GUI based on PulseView. There is no command-line program, and the usual `sigrok-cli` packages do not have the driver.

[`scripts/build_sigrok_cli.sh`](../scripts/build_sigrok_cli.sh) fills that gap:

| Part | Source | Change |
|---|---|---|
| libsigrok, libsigrokdecode | WeAct, commit `41b2564` | None |
| `sigrok-cli` | sigrok, commit `f44dd91` | [One patch](../patches/sigrok-cli-weact-srd-api.patch) |

The patch is needed because WeAct's `srd_session_send()` takes two more arguments, for channels that stay constant through a chunk, and can return `SRD_CHUNK_SKIPPED`, which is not an error. `sigrok-cli` passes zeros and accepts that result.

The result goes in `vendor/install`, away from any sigrok that your system has. The WeAct GUI is not built; follow WeAct's own instructions if you want it. The GUI also opens the `.sr` files made here.

The driver is `wch-ch32h417-libusb`. To use it directly:

```sh
vendor/install/bin/sigrok-cli --driver wch-ch32h417-libusb --show
vendor/install/bin/sigrok-cli --driver wch-ch32h417-libusb \
  -c samplerate=200M:voltage_threshold=1.5-1.5:captureratio=10 -t D6=f --samples 2000000 -o x.sr
```

If you do, put `timeout` in front and check that the file exists and is complete. `sigrok-cli` exits 0 when the link drops or no data arrives, and waits for ever for a trigger that does not fire. `la_capture.py` handles all of this.

## The tools

Python 3 and numpy. Run any of them with `--help`.

| Tool | What it does | Exit status |
|---|---|---|
| `la_capture.py` | `info` shows the analyser. `take` makes a verified capture. Both take `--json` | 0 complete, 2 bad arguments, 3 no analyser or `sigrok-cli`, 4 trigger never fired, 5 no or incomplete data |
| `la_check.py` | `idle`, `reset`, `blocks`: captures, then judges. `--file` judges an existing capture | 0 only if every check passed |
| `la_driver.py` | A timeline of every register access, written to `CAPTURE_timeline.txt` | 0 done, 1 no capture |
| `la_measure.py` | PIO timing | 0 whenever it ran |
| `la_measure.py dma`, `la_udma.py` | DMA timing | 0 when it ran; with `--check`, 1 on errors or no burst |
| `la_edges.py` | Every change on any channels. Not specific to IDE | 0 |

Settings: `SIGROK_CLI` is the path of the `sigrok-cli` to use, and `LA_SWAPS` names swapped channels ([GUIDE.md section 5](GUIDE.md#5-swapping-a-channel)).

A capture file is a zip: a `metadata` text file and `logic-1-N` chunks of 16-bit little-endian samples, with channel 0 in bit 0. `load_sr()` in `la_measure.py` returns it as a numpy array, which is the place to start for an analysis of your own.

## Protocol decoders

About half of the decoders, including `parallel` and `timing`, do not load in the `sigrok-cli` built here ("annotation class/row IDs contain duplicates"). Use your distribution's `sigrok-cli` to decode a saved file:

```sh
/usr/bin/sigrok-cli -i examples/reset-identify.sr -A parallel=items \
  -P parallel:clk=DIOR:clock_edge=rising:d0=DD0:d1=DD1:d2=DD2:d3=DD3:d4=DD4:d5=DD5:d6=DD6:d7=DD7
```
