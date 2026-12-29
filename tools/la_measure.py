#!/usr/bin/env python3
"""IDE PIO timing from a logic-analyser capture (docs/MEASURING.md).

Reads a sigrok session file (.sr) taken through the WeAct interposer, with the channel names of
docs/GUIDE.md section 4 (CS1 CS0 DA2 DA0 DA1 IORDY DIOR DIOW DD0-DD7). A capture whose
channels still have the default names D0-D15 is read with the same map. A channel that was swapped
through J2 must be renamed in the capture: a missing DDn is left out of the data checks, and a
missing strobe or address line stops the script.

Every time is a whole number of samples (5 ns at 200 MHz), measured at the interposer, so it includes
the interposer's own delay (docs/MEASURING.md section 4). One-sample spikes on the strobes and
IORDY are treated as ringing and removed before the edges are found; the count is printed.

usage: la_measure.py CAPTURE.sr [--mode 0-4] [--cycles N]
       la_measure.py dma CAPTURE.sr [--mode mw0|mw1|mw2] [--check]   (Multiword DMA, see la_dma.py)

Needs numpy. Exit status 0 when it ran, whatever the timings show: it reports, it does not judge.
"""
import argparse
import re
import sys
import zipfile

import numpy as np

# Interposer channel order (docs/GUIDE.md section 4).
DEFAULT_NAMES = ["CS1", "CS0", "DA2", "DA0", "DA1", "IORDY", "DIOR", "DIOW",
                 "DD0", "DD1", "DD2", "DD3", "DD4", "DD5", "DD6", "DD7"]

# ATA/ATAPI-6 Table 67 (T13 1410D), modes 0-4, ns. "min" or "max".
LIMITS = {
    "t0": ("min", [600, 383, 240, 180, 120]),
    "t1": ("min", [70, 50, 30, 30, 25]),
    "t2": ("min", [165, 125, 100, 80, 70]),
    "t2i": ("min", [0, 0, 0, 70, 25]),
    "t3": ("min", [60, 45, 30, 30, 20]),
    "t5": ("min", [50, 35, 20, 20, 20]),
    "tRD": ("min", [0, 0, 0, 0, 0]),
    "tA": ("max", [35, 35, 35, 35, 35]),
    "tB": ("max", [1250, 1250, 1250, 1250, 1250]),
    # Not an ATA parameter: the time a device has to put data out (t2 - t5), for a cycle IORDY does not extend.
    "F1": ("max", [115, 90, 80, 60, 50]),
}


def load_sr(path):
    """Return (sample rate in Hz, {channel name: bit}, samples as a numpy array)."""
    with zipfile.ZipFile(path) as z:
        meta = z.read("metadata").decode()
        m = re.search(r"samplerate=([\d.]+)\s*([kMG]?)Hz", meta)
        if not m:
            sys.exit(f"{path}: no sample rate in metadata")
        rate = float(m.group(1)) * {"": 1, "k": 1e3, "M": 1e6, "G": 1e9}[m.group(2)]
        unit = int(re.search(r"unitsize=(\d+)", meta).group(1))
        names = {name: int(n) - 1 for n, name in re.findall(r"probe(\d+)=(\S+)", meta)}
        chunks = sorted((n for n in z.namelist() if re.fullmatch(r"logic-1-\d+", n)),
                        key=lambda n: int(n.rsplit("-", 1)[1]))
        raw = b"".join(z.read(n) for n in chunks)
    if unit not in (1, 2):
        sys.exit(f"{path}: unit size {unit} not handled (16 channels at most)")
    data = np.frombuffer(raw, dtype="<u2" if unit == 2 else "u1").astype(np.uint16)
    if "DIOR" not in names and names.get("D6") == 6:
        names = {DEFAULT_NAMES[bit]: bit for name, bit in names.items()
                 if re.fullmatch(r"D\d+", name) and bit < len(DEFAULT_NAMES)}
    return rate, names, data


def channel(data, bit):
    return ((data >> bit) & 1).astype(np.int8)


def deglitch(level):
    """Remove one-sample spikes. Returns (cleaned copy, number removed)."""
    v = level.copy()
    spike = np.nonzero((v[1:-1] != v[:-2]) & (v[1:-1] != v[2:]))[0] + 1
    v[spike] = v[spike - 1]
    return v, len(spike)


def edges(level):
    """Sample indices of the first sample after each falling and each rising edge."""
    d = np.diff(level)
    return np.nonzero(d < 0)[0] + 1, np.nonzero(d > 0)[0] + 1


def changes(data, mask):
    """Sample indices where any bit of mask changes."""
    v = data & mask
    return np.nonzero(v[1:] != v[:-1])[0] + 1


def strobe_cycles(falls, rises):
    """Pair each fall with the next rise. Returns (falls, rises) of complete cycles."""
    i = np.searchsorted(rises, falls, side="right")
    ok = i < len(rises)
    return falls[ok], rises[i[ok]]


def last_before(points, start, end):
    """For each window (start, end], the last point inside it, or -1."""
    i = np.searchsorted(points, end, side="right") - 1
    out = np.full(len(end), -1, dtype=np.int64)
    ok = i >= 0
    p = np.where(ok, points[np.clip(i, 0, None)] if len(points) else 0, -1)
    hit = ok & (p > start)
    out[hit] = p[hit]
    return out


def first_in(points, start, end):
    """For each window [start, end), the first point inside it, or -1."""
    i = np.searchsorted(points, start, side="left")
    out = np.full(len(start), -1, dtype=np.int64)
    ok = i < len(points)
    p = np.where(ok, points[np.clip(i, 0, len(points) - 1)] if len(points) else 0, -1)
    hit = ok & (p < end)
    out[hit] = p[hit]
    return out


def report(label, key, samples_ns, mode):
    if len(samples_ns) == 0:
        print(f"  {label:50s} n=0")
        return
    lo, hi, med = samples_ns.min(), samples_ns.max(), float(np.median(samples_ns))
    line = f"  {label:50s} n={len(samples_ns):<6d} min {lo:7.1f}  median {med:7.1f}  max {hi:7.1f} ns"
    if key in LIMITS:
        kind, values = LIMITS[key]
        limit = values[mode]
        bad = (samples_ns < limit).sum() if kind == "min" else (samples_ns > limit).sum()
        line += f"   mode {mode} {kind} {limit}: {bad} outside"
    print(line)


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "dma":      # Multiword DMA timing (la_dma.py)
        import la_dma
        return la_dma.main(sys.argv[2:])
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("capture")
    ap.add_argument("--mode", type=int, default=4, choices=range(5), help="PIO mode for the limits (default 4)")
    ap.add_argument("--cycles", type=int, default=0, help="also list the first N read cycles")
    a = ap.parse_args()

    rate, names, data = load_sr(a.capture)
    ns = 1e9 / rate
    need = ["CS0", "CS1", "DA0", "DA1", "DA2", "DIOR", "DIOW"]
    missing = [n for n in need if n not in names]
    if missing:
        sys.exit(f"channels missing from the capture: {' '.join(missing)} (have: {' '.join(sorted(names))})")
    dd = [n for n in (f"DD{i}" for i in range(16)) if n in names]
    dd_mask = sum(1 << names[n] for n in dd)
    addr_mask = sum(1 << names[n] for n in ("CS0", "CS1", "DA0", "DA1", "DA2"))

    print(f"{a.capture}: {len(data)} samples at {rate / 1e6:g} MHz ({len(data) * ns / 1e6:.3f} ms), "
          f"{ns:g} ns per sample")
    print(f"  data lines: {' '.join(dd) if dd else 'none'}")

    levels = {}
    for n in ("DIOR", "DIOW", "IORDY"):
        if n in names:
            levels[n], spikes = deglitch(channel(data, names[n]))
            if spikes:
                print(f"  {n}: {spikes} one-sample spikes removed")
    for n, bit in sorted(names.items(), key=lambda kv: kv[1]):
        lv = channel(data, bit)
        f, r = edges(lv)
        print(f"  ch{bit:<2d} {n:6s} starts {lv[0]} ends {lv[-1]}  {len(f)} falling, {len(r)} rising")

    dchg = changes(data, dd_mask) if dd else np.array([], dtype=np.int64)
    achg = changes(data, addr_mask)

    def addr_at(idx):
        v = data[idx]
        cs0 = (v >> names["CS0"]) & 1
        cs1 = (v >> names["CS1"]) & 1
        da = (((v >> names["DA2"]) & 1) << 2) | (((v >> names["DA1"]) & 1) << 1) | ((v >> names["DA0"]) & 1)
        return cs0, cs1, da

    for strobe in ("DIOR", "DIOW"):
        falls, rises = edges(levels[strobe])
        f, r = strobe_cycles(falls, rises)
        print(f"\n{strobe}- cycles: {len(f)}")
        if not len(f):
            continue
        cs0, cs1, da = addr_at(f)
        data_reg = (cs0 == 0) & (cs1 == 1) & (da == 0)
        status = (cs0 == 0) & (cs1 == 1) & (da == 7)
        alt = (cs0 == 1) & (cs1 == 0) & (da == 6)
        print(f"  Data register {data_reg.sum()}, Status/Command {status.sum()}, "
              f"Alternate Status/Device Control {alt.sum()}, other {len(f) - data_reg.sum() - status.sum() - alt.sum()}")
        report(f"t2  {strobe}- low", "t2", (r - f) * ns, a.mode)
        if len(f) > 1:
            report(f"t2i {strobe}- high, between cycles", "t2i", (f[1:] - r[:-1]) * ns, a.mode)
            report(f"t0  {strobe}- fall to next fall", "t0", (f[1:] - f[:-1]) * ns, a.mode)
        # Only cycles whose address changed since the previous strobe: a repeated address has no t1.
        prev_r = np.concatenate(([-1], r[:-1]))
        ac = last_before(achg, prev_r, f)
        ok = ac >= 0
        report("t1  address change to strobe fall", "t1", (f[ok] - ac[ok]) * ns, a.mode)
        if not dd:
            continue
        if strobe == "DIOW":
            c = last_before(dchg, prev_r, r)
            ok = c >= 0
            report("t3  last DD change to DIOW- rise", "t3", (r[ok] - c[ok]) * ns, a.mode)
            continue
        # IORDY: did the device extend the cycle? (Table 67 note 3: then tRD applies, not t5.)
        ext = np.zeros(len(f), dtype=bool)
        ir_rise = np.full(len(f), -1, dtype=np.int64)
        if "IORDY" in levels:
            ifall, irise = edges(levels["IORDY"])
            w = first_in(ifall, f, r)
            ext = w >= 0
            print(f"  cycles where IORDY fell while DIOR- was low: {ext.sum()}")
            report("tA  DIOR- fall to IORDY fall", "tA", (w[ext] - f[ext]) * ns, a.mode)
            if ext.any():
                ir_rise[ext] = first_in(irise, w[ext], np.full(ext.sum(), len(data)))
                ok2 = ext & (ir_rise >= 0)
                report("tB  IORDY low", "tB", (ir_rise[ok2] - w[ok2]) * ns, a.mode)
        c = last_before(dchg, f, r)
        changed = c >= 0
        print(f"  cycles where DD changed while DIOR- was low: {changed.sum()} of {len(f)}"
              " (no change means the data repeated, so it cannot be timed)")
        plain = changed & ~ext
        for cls, sel in (("all reads", np.ones(len(f), dtype=bool)), ("Data register", data_reg),
                         ("other registers", ~data_reg)):
            k = plain & sel
            if cls == "all reads" or (k.any() and k.sum() != plain.sum()):
                report(f"F1  {cls}: DIOR- fall to last DD change", "F1", (c[k] - f[k]) * ns, a.mode)
        report("t5  last DD change to DIOR- rise", "t5", (r[plain] - c[plain]) * ns, a.mode)
        k = changed & ext & (ir_rise >= 0)
        if k.any():
            report("tRD last DD change to IORDY rise", "tRD", (ir_rise[k] - c[k]) * ns, a.mode)
        if a.cycles:
            print(f"  first {min(a.cycles, len(f))} DIOR- cycles (sample of fall, CS0 CS1 DA, low ns, DD at rise):")
            for i in range(min(a.cycles, len(f))):
                v = int(data[r[i] - 1]) if r[i] > 0 else 0
                byte = sum(((v >> names[n]) & 1) << int(n[2:]) for n in dd)
                print(f"    {f[i]:>10d}  {cs0[i]} {cs1[i]} {da[i]}  {(r[i] - f[i]) * ns:6.1f}  {byte:#06x}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
