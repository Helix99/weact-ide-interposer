#!/usr/bin/env python3
"""Capture and list a host driver's register accesses (docs/GUIDE.md section 7).

Unlike la_check.py it triggers on the first write to ANY register, so a capture armed while the host waits (for example at the
DOS boot menu) starts with the driver's first access:

  la_driver.py capture [--out DIR]     5 s at 20 MHz (100 M samples; mode 0 strobes are 6 samples wide). Writes CAPTURE.sr and the report below.
  la_driver.py --file CAPTURE.sr       the report for an existing capture.

The report: CAPTURE_timeline.txt, every strobe cycle in order (time, read or write, register, byte; runs of the same access collapsed), and on the
terminal two timing tables that test how soon the device shows a register write: each Device write followed by a Status read (gap and whether Status
was BSY), and each register written then read back (the value read).
"""
import argparse
import datetime
import os
import re
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import la_capture  # noqa: E402
import la_check as lc  # noqa: E402
from la_check import byte_text, dd_mask, decode_events, not_sampled  # noqa: E402
from la_measure import channel, deglitch, edges, load_sr  # noqa: E402

COMMAND_BLOCK = {0: "Data", 1: "Err/Feat", 2: "SecCnt", 3: "LBAlo", 4: "LBAmid", 5: "LBAhi", 6: "Device", 7: "Stat/Cmd"}


def reg_name(cs0, cs1, da):
    if cs0 == 0 and cs1 == 1:
        return COMMAND_BLOCK[da]
    if cs0 == 1 and cs1 == 0 and da == 6:
        return "AltSt/DevCtl"
    return f"cs0={cs0} cs1={cs1} da={da}"


def report(path):
    rate, names, data = load_sr(path)
    us = 1e6 / rate
    mask = dd_mask(names)
    rows = [(e[0] * us, "W" if e[1] == "DIOW" else "R", reg_name(e[2], e[3], e[4]), e[5]) for e in decode_events(data, names)]
    timeline = list(rows)
    if "INTRQ" in names:  # swapped in (docs/GUIDE.md section 5): INTRQ edges go into the timeline
        lvl, _ = deglitch(channel(data, names["INTRQ"]))
        falls, rises = edges(lvl)  # edges() gives (falls, rises)
        timeline += [(x * us, "I", "INTRQ", 1) for x in rises] + [(x * us, "I", "INTRQ", 0) for x in falls]
        timeline.sort(key=lambda r: r[0])

    head = f"{path}: {len(rows)} cycles"
    if mask != 0xFF:
        head += f"; {not_sampled(mask)} not sampled: those bits read 0 in a byte marked ?"
    lines, last, repeat = [head], None, 0
    for t, op, reg, val in timeline:
        key = (op, reg, val)
        if key == last and op != "I":
            repeat += 1
            continue
        if repeat:
            lines.append(f"               ... x{repeat} more")
        if op == "I":
            lines.append("%12.2f us  INTRQ %s" % (t, "rises" if val else "falls"))
        else:
            lines.append("%12.2f us  %s %-12s %s" % (t, op, reg, byte_text(val, mask)))
        last, repeat = key, 0
    if repeat:
        lines.append(f"               ... x{repeat} more")
    out = os.path.splitext(path)[0] + "_timeline.txt"
    with open(out, "w") as fh:
        fh.write("\n".join(lines) + "\n")
    print(f"timeline: {out} ({len(lines)} lines)")

    gaps = Counter()
    readback = []
    for a, b in zip(rows, rows[1:]):
        if a[1] == "W" and a[2] == "Device" and b[1] == "R" and b[2] == "Stat/Cmd":
            gaps[(round(b[0] - a[0], 1), a[3], "BSY" if b[3] & 0x80 else "ready")] += 1
        elif a[1] == "W" and b[1] == "R" and a[2] == b[2] and a[2] in ("SecCnt", "LBAlo", "LBAmid", "LBAhi"):
            readback.append((a[0], a[2], a[3], b[3], b[0] - a[0]))
    print("Device write, then Status read (gap from write start to read start):")
    for (g, dev, st), n in sorted(gaps.items()):
        print("  %5.1f us  Device %02Xh  Status %-5s x%d" % (g, dev, st, n))
    print("Register written, then read back:")
    for t, reg, wv, rv, g in readback:
        print("  %12.2f us  %-6s wrote %02Xh, read %02Xh %.2f us later%s" % (t, reg, wv, rv, g, "" if wv == rv else "  STALE"))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("part", nargs="?", choices=("capture",))
    ap.add_argument("--file", help="report on this capture instead of taking one")
    ap.add_argument("--out", default=lc.OUT, help=f"folder for the capture (default {lc.OUT})")
    ap.add_argument("--wait", type=int, default=1800, help="seconds to wait for the trigger (default 1800)")
    ap.add_argument("--skip-stream", action="store_true", help="leave out the 1 s stream test of the USB link")
    la_capture.add_swap_option(ap)
    ap.add_argument("--ms", type=int, default=5000, help="capture length (default 5000 ms at 20 MHz)")
    a = ap.parse_args()
    lc.SWAPS = la_capture.swaps_from(ap, a)
    if a.file:
        report(a.file)
        return 0
    if a.part != "capture":
        ap.error("give 'capture' or --file")
    os.makedirs(a.out, exist_ok=True)
    path = f"{a.out}/{datetime.datetime.now().strftime('%Y-%m-%d_%H%M%S')}_driver.sr"
    if not lc.link_checks(stream=not a.skip_stream):
        return 1
    print(f"Armed: trigger on the first register write, {a.ms} ms at 20 MHz.", flush=True)
    if not lc.capture(path, "20M", a.ms, "write", a.wait):
        return 1
    report(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
