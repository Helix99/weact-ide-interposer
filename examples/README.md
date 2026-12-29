# Example captures

Taken on real hardware through the interposer: an Intel ICH2 host and an IDE drive emulator that calls itself "IDEPCB TEST DISK". All are at 200 MHz. [`tests/test_examples.py`](../tests/test_examples.py) checks the results below.

| File | Length | Channels | What it shows |
|---|---|---|---|
| `idle.sr` | 10 ms | as built | A host at rest: IORDY, DIOR- and DIOW- high |
| `reset-identify.sr` | 500 ms | as built | A BIOS finding the drive: IDENTIFY, SET MULTIPLE MODE, READ MULTIPLE, in PIO mode 0 |
| `mwdma2-read.sr` | 30 ms | DMARQ, DMACK-, INTRQ swapped in | Multiword DMA mode 2 reads |
| `udma2-read.sr` | 20 ms | DMARQ, DMACK-, INTRQ swapped in | Ultra DMA mode 2, data-in |
| `udma2-write.sr` | 20 ms | DMARQ, DMACK-, INTRQ swapped in | Ultra DMA mode 2, data-out |

```sh
python3 tools/la_check.py idle --file examples/idle.sr                               # PASS
python3 tools/la_check.py reset --file examples/reset-identify.sr --model IDEPCB     # PASS, 6 of 6
python3 tools/la_measure.py examples/reset-identify.sr --mode 0                      # 781 reads, none outside
python3 tools/la_driver.py --file examples/reset-identify.sr                         # writes ..._timeline.txt
python3 tools/la_measure.py dma examples/mwdma2-read.sr --window-from-start --tolerance 5    # no errors
python3 tools/la_udma.py examples/udma2-read.sr                                      # 12 bursts, 49,152 words, no errors
python3 tools/la_udma.py examples/udma2-write.sr                                     # 14 bursts, 28,672 words, no errors
```

Run the `dma` example again without `--tolerance 5`. It reports 8,269 cycles of 115 ns against a limit of 120. The host really runs at 120 ns, and 5 ns sampling makes some cycles read one sample short ([MEASURING.md section 4](../docs/MEASURING.md#4-how-far-to-trust-a-figure)).
