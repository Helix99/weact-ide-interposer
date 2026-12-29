#!/usr/bin/env python3
"""List every line change in a capture, for any signals: `la_edges.py CAPTURE.sr [--only INTRQ,DIOR] [--from MS] [--max N]`.

Prints the starting levels, then one line per change with its time and the channels that moved, then how busy each 100 ms was.
Nothing here is specific to IDE, so it also suits a capture taken through the J2 probe inputs.
"""
import argparse
import sys

import numpy as np

from la_measure import load_sr


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("capture")
    ap.add_argument("--only", help="comma-separated channel names; other channels are ignored")
    ap.add_argument("--from", dest="start", type=float, default=0, metavar="MS", help="skip changes before this time")
    ap.add_argument("--max", type=int, default=60, help="changes to list (default 60)")
    a = ap.parse_args(argv)
    rate, names, data = load_sr(a.capture)
    if a.only:
        want = a.only.split(",")
        missing = [n for n in want if n not in names]
        if missing:
            ap.error(f"not in the capture: {' '.join(missing)} (have: {' '.join(names)})")
        names = {n: names[n] for n in want}
    order = sorted(names.items(), key=lambda kv: kv[1])
    v = data & sum(1 << b for b in names.values())
    chg = np.nonzero(v[1:] != v[:-1])[0] + 1
    print(f"{a.capture}: {len(v)} samples at {rate / 1e6:g} MHz ({len(v) * 1e3 / rate:.3f} ms), {len(chg)} changes")
    print("start: " + " ".join(f"{n}={(int(v[0]) >> b) & 1}" for n, b in order))
    shown = chg[chg >= a.start * rate / 1e3][:a.max]
    for i in shown:
        moved = int(v[i]) ^ int(v[i - 1])
        print(f"{i * 1e3 / rate:12.6f} ms  " + " ".join(f"{n}={(int(v[i]) >> b) & 1}" for n, b in order if moved >> b & 1))
    if len(chg) > len(shown):
        print(f"... {len(chg) - len(shown)} changes not listed")
    busy = np.bincount((chg / rate * 10).astype(int)) if len(chg) else []
    print("changes per 100 ms: " + (", ".join(f"{i / 10:g} s: {c}" for i, c in enumerate(busy) if c) or "none"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
