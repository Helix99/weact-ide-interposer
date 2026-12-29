# Measuring

All times are taken at the interposer, in whole samples: 5 ns at 200 MHz. Limits are from ATA/ATAPI-6.

## 1. PIO: `la_measure.py CAPTURE.sr [--mode 0-4] [--cycles N]`

Limits are for mode 4 (Table 67).

| Parameter | Limit, ns | Measured from | Measured? |
|---|---|---|---|
| t0 cycle | ≥ 120 | strobe fall to next fall | Yes |
| t1 address setup | ≥ 25 | last CS or DA change to strobe fall | Yes, when the address changed |
| t2 strobe low | ≥ 70 | strobe fall to rise | Yes |
| t2i recovery | ≥ 25 | strobe rise to next fall | Yes |
| t3 write data setup | ≥ 20 | last DD change to DIOW- rise | Yes |
| F1 read data valid | ≤ 50 | DIOR- fall to last DD change | Yes. Not an ATA name: it is t2 − t5, the time the drive has |
| t5 read data setup | ≥ 20 | last DD change to DIOR- rise | Yes, in cycles that IORDY did not extend |
| tA, tB | ≤ 35, ≤ 1,250 | DIOR- fall to IORDY fall; IORDY low | Yes |
| tRD | ≥ 0 | last DD change to IORDY rise | Yes, in cycles that IORDY extended |
| t4, t9 | ≥ 10 | hold after a strobe | No: only two samples |
| t6, tC | ≥ 5, ≤ 5 | | No: one sample |
| t6z | ≤ 30 | bus release | No: a released line keeps its last level |

This tool only reports. Its exit status is 0 whatever the timings are.

## 2. Multiword DMA: `la_measure.py dma CAPTURE.sr --mode mw0|mw1|mw2`

Needs DMARQ and DMACK- swapped in ([GUIDE.md section 5](GUIDE.md#5-swapping-a-channel)). It reports t0, tD, tK, tI, tJ, tL, tE and tF (Table 68), how each burst ended, and DMARQ outside a DMA command.

- `--window-from-start` is for a capture that begins in the middle of a command, such as one with no trigger.
- `--check` makes the exit status 1 on any error, or when there is no burst.
- `--tolerance 5` widens every limit by one sample. A drive running at exactly 120 ns reads 115, 120 or 125 ns, and without it the 115s count as errors.
- "tZ proxy" is the time from the end of a burst to the next register access. ATA sets no limit for it.

## 3. Ultra DMA: `la_udma.py CAPTURE.sr --mode 0|1|2`

Also needs both swaps. Bursts in each direction are found by themselves. The lines change meaning during a burst:

| Line | Data-in (read) | Data-out (write) |
|---|---|---|
| IORDY | DSTROBE, from the drive | DDMARDY- |
| DIOR- | HDMARDY- | HSTROBE, from the host |
| DIOW- | STOP | STOP |

It reports the cycle, setup and hold times, first strobe, pauses and burst ends of Table 69. The words are not checked: only the low byte is sampled, and the CRC cannot be recomputed. `--check` and `--tolerance` work as above.

## 4. How far to trust a figure

| Source | Size | Effect |
|---|---|---|
| Sampling | 5 ns | Every interval is good to ±5 ns |
| Buffers | up to 6.3 ns | Cancels between lines through the same chip (channels 0 to 7, or 8 to 15). **Strobes go through U1 and data through U2**, so figures between them (F1, t5, t3, tRD, tE, tF, tDVS, tDVH, tDS, tDH) can be off by the difference |
| Position | about 1 ns | The interposer is a few cm of cable away from the drive |
| Ringing | | One-sample spikes on strobes are removed and counted. On data lines they make setup and hold read worse, never better |

So:

- Between lines on one chip, read a figure as ±5 ns.
- **Between a strobe and data, read it as ±11 ns.** On the bench, medians matched a simulation of the drive within one sample, while the worst of about 100,000 cycles read up to 8.7 ns low.
- A figure closer to its limit than that is **unresolved**. It is neither a pass nor a violation.
- A capture shows what happened in those milliseconds. It does not show the worst case.
