#!/usr/bin/env python3
"""Multiword DMA timing from a logic-analyser capture: `la_measure.py dma CAPTURE.sr [--mode mw0|mw1|mw2]`.

Needs the interposer names of docs/GUIDE.md section 4 with DMARQ and DMACK- swapped in (section 5). For a capture whose
channels were never named, `--dmarq D12 --dmack D13` says which channels carry them. The data timings use the DD lines that
are sampled.

What it finds (ATA/ATAPI-6 Table 68, ns; every time is a whole number of samples, 5 ns at 200 MHz):
  burst        a DMACK- low interval. Strobes per burst: DIOR- falls (data in) and DIOW- falls (data out).
  t0 tD tK     strobe fall to next fall, strobe low time, strobe high time, within a burst and not across a DMARQ pause.
  tI tJ        DMACK- fall to the first strobe fall, last strobe rise to DMACK- rise.
  tLR tLW      last strobe fall before DMARQ falls inside a burst (device pause or end), to that DMARQ fall. A gap over
               TL_WINDOW_NS means the host simply did not strobe again: counted as `host paused`, not judged.
  tZ proxy     DMACK- rise to the next register strobe fall (DMACK- high). Reported; judged only against --tz-min, when
               given, because ATA sets no limit for it. This is the host's side of the DD release, not Table 68's tZ.
  tE, tF       DIOR- fall to the last DD change (signed: a change before the fall means the data was already there), and the
               first DD change after DIOR- rise to that rise. Only cycles where the data changed can be timed.
  ERRORS       DMARQ asserted outside a DMA command window; DIOR- and DIOW- in one burst; a Table 68 limit missed;
               tZ proxy under --tz-min. A DMA command window runs from a write of a DMA opcode (C8 CA 25 35, or A0 after a Features
               write with bit 0; compared on DD0-3 and DD7 only, so that it works with channels 12 to 14 swapped; a few PIO
               opcodes look the same) to the Command register to the first Status read with BSY and DRQ clear after DMARQ was seen.
               --window-from-start treats the start of the capture as inside a command (a capture armed on DMACK-).
--tolerance NS widens every limit. Use one sample (5 ns at 200 MHz) to stop a true 120 ns cycle that reads 115 from counting.
Exit status 0 when it ran; --check makes it 1 when there are errors or when no burst was found.
"""
import argparse
import sys

import numpy as np

from la_measure import changes, channel, deglitch, edges, load_sr

# ATA/ATAPI-6 Table 68, modes 0-2 (ns). kind: min or max.
MW_LIMITS = {
    "t0": ("min", (480, 150, 120)), "tD": ("min", (215, 80, 70)), "tE": ("max", (150, 60, 50)),
    "tF": ("min", (5, 5, 5)), "tI": ("min", (0, 0, 0)), "tJ": ("min", (20, 5, 5)),
    "tKR": ("min", (50, 50, 25)), "tKW": ("min", (215, 50, 25)),
    "tLR": ("max", (120, 40, 35)), "tLW": ("max", (40, 40, 35)),
}
TL_WINDOW_NS = 500
# DD4-DD6 are usually not sampled (channels 12-14 carry DMARQ, DMACK-, INTRQ), so opcodes are compared on bits 0-3 and 7:
# C8 -> 88, CA -> 8A, 25 and 35 -> 05, A0 -> 80 (PACKET, with Features bit 0 set).
DMA_OPCODES = {0x88, 0x8A, 0x05}
MODES = {"mw0": 0, "mw1": 1, "mw2": 2}


def resolve(names, want):
    """The bit of a channel: its name, or Dn for channel n."""
    if want in names:
        return names[want]
    if want[:1] == "D" and want[1:].isdigit():
        return int(want[1:])
    return None


def register_events(data, names, lv_r, lv_w, dmack_lv):
    """[(sample, 'R'|'W', da, byte)] of command-block register strobes while DMACK- is high (rise of the strobe = data time)."""
    need = ("CS0", "CS1", "DA0", "DA1", "DA2")
    if any(n not in names for n in need):
        return []
    dd = [(i, names[f"DD{i}"]) for i in range(8) if f"DD{i}" in names]
    ev = []
    for op, lv in (("R", lv_r), ("W", lv_w)):
        f, r = edges(lv)
        i = np.searchsorted(r, f, side="right")
        for fi, ri in zip(f, i):
            if ri >= len(r) or dmack_lv[fi] == 0:
                continue
            v = int(data[fi])
            cs0, cs1 = (v >> names["CS0"]) & 1, (v >> names["CS1"]) & 1
            da = (((v >> names["DA2"]) & 1) << 2) | (((v >> names["DA1"]) & 1) << 1) | ((v >> names["DA0"]) & 1)
            if (cs0, cs1) not in ((0, 1), (1, 0)):
                continue
            d = int(data[max(r[ri] - 1, 0)])
            byte = sum(((d >> b) & 1) << i2 for i2, b in dd)
            ev.append((int(fi), op, (cs0, cs1, da), byte))
    ev.sort()
    return ev


def windows_from_events(ev, rq_rises, n, from_start):
    """DMA command windows (start, end) from the register events."""
    wins, feat = [], 0
    start = 0 if from_start else None
    for t, op, (cs0, cs1, da), byte in ev:
        if op == "W" and cs0 == 0 and cs1 == 1 and da == 1:
            feat = byte
        elif op == "W" and cs0 == 0 and cs1 == 1 and da == 7:
            if start is not None and start != t:
                wins.append((start, t))
            is_dma = (byte & 0x8F) in DMA_OPCODES or ((byte & 0x8F) == 0x80 and feat & 1)
            start = t if is_dma else None
        elif op == "R" and start is not None and ((cs0 == 0 and cs1 == 1 and da == 7) or (cs0 == 1 and cs1 == 0 and da == 6)):
            if not (byte & 0x88) and any(start < q < t for q in rq_rises):
                wins.append((start, t))
                start = None
    if start is not None:
        wins.append((start, n))
    return wins


def analyse(rate, names, data, mode=2, dmarq="DMARQ", dmack="DMACK", window_from_start=False, tz_min=None, tolerance=0):
    """Returns a dict: bursts (list of dicts), series (list), errors (list), notes (list)."""
    ns = 1e9 / rate
    errors, notes, series = [], [], []
    bq, bk = resolve(names, dmarq), resolve(names, dmack)
    if bq is None or bk is None or "DIOR" not in names or "DIOW" not in names:
        raise SystemExit("channels missing: need DIOR, DIOW, %s and %s (have: %s). Captures without the DMA swap have no DMARQ or DMACK" % (dmarq, dmack, " ".join(sorted(names))))
    rq = channel(data, bq)
    ack = channel(data, bk)
    lv_r, sp_r = deglitch(channel(data, names["DIOR"]))
    lv_w, sp_w = deglitch(channel(data, names["DIOW"]))
    if sp_r + sp_w:
        notes.append("%d one-sample spikes removed from DIOR-/DIOW-" % (sp_r + sp_w))
    ack_f, ack_r = edges(ack)
    rq_f, rq_r = edges(rq)
    # bursts: complete DMACK- low intervals
    starts = ack_f
    bursts = []
    if len(ack) and ack[0] == 0 and (len(ack_r) and (not len(ack_f) or ack_r[0] < ack_f[0])):
        notes.append("capture starts inside a burst: that burst is skipped")
    for a in starts:
        j = np.searchsorted(ack_r, a, side="right")
        if j >= len(ack_r):
            notes.append("capture ends inside a burst: that burst is skipped")
            continue
        bursts.append((int(a), int(ack_r[j])))
    sf_r, sr_r = edges(lv_r)
    sf_w, sr_w = edges(lv_w)
    dd_bits = [names[n] for n in ("DD%d" % i for i in range(8)) if n in names and names[n] not in (bq, bk)]
    dmask = sum(1 << b for b in dd_bits)
    dchg = changes(data, dmask) if dmask else np.array([], dtype=np.int64)

    lim = {k: v[1][mode] for k, v in MW_LIMITS.items()}
    acc = {k: [] for k in ("t0", "tD", "tKR", "tKW", "tI", "tJ", "tLR", "tLW", "tZ", "tE", "tF")}
    info, words_r, words_w, pauses, host_end, dev_end, host_paused = [], 0, 0, 0, 0, 0, 0
    tE_cycles = tE_unmeasured = 0
    for a, b in bursts:
        row = {"start": a, "end": b, "dior": 0, "diow": 0, "end_by": "host", "pauses": 0}
        strobes = []
        for kind, f_, r_ in (("R", sf_r, sr_r), ("W", sf_w, sr_w)):
            sel = (f_ >= a) & (f_ < b)
            for fi in f_[sel]:
                j = np.searchsorted(r_, fi, side="right")
                if j >= len(r_):
                    continue
                strobes.append((int(fi), int(r_[j]), kind))
        strobes.sort()
        row["dior"] = sum(s[2] == "R" for s in strobes)
        row["diow"] = sum(s[2] == "W" for s in strobes)
        if row["dior"] and row["diow"]:
            errors.append("burst at sample %d has both DIOR- (%d) and DIOW- (%d) strobes" % (a, row["dior"], row["diow"]))
        words_r += row["dior"]
        words_w += row["diow"]
        if strobes:
            acc["tI"].append(strobes[0][0] - a)
            acc["tJ"].append(b - strobes[-1][1])
        for (f0, r0, k0), (f1, r1, k1) in zip(strobes, strobes[1:]):
            paused = bool(f1 > r0 and rq[r0:f1].min() == 0)
            if paused:
                row["pauses"] += 1
                continue
            acc["t0"].append(f1 - f0)
            acc["tKR" if k1 == "R" else "tKW"].append(f1 - r0)
        for f0, r0, k0 in strobes:
            acc["tD"].append(r0 - f0)
        # DMARQ falling inside the burst: device pause or end
        inside = rq_f[(rq_f > a) & (rq_f < b)]
        for q in inside:
            prior = [s for s in strobes if s[0] <= q]
            if not prior:
                continue
            f0, _, k0 = prior[-1]
            gap = (q - f0) * ns
            if gap > TL_WINDOW_NS:
                host_paused += 1
            else:
                acc["tLR" if k0 == "R" else "tLW"].append(q - f0)
        if len(inside):
            row["end_by"] = "device"
        # tE and tF on data-in cycles
        prev = a
        rs = [s for s in strobes if s[2] == "R"]
        for f0, r0, _ in rs:
            c = dchg[(dchg > prev) & (dchg <= r0)]
            tE_cycles += 1
            if len(c):
                acc["tE"].append(int(c[-1]) - f0)
            else:
                tE_unmeasured += 1
            after = dchg[(dchg > r0) & (dchg < min(r0 + 40, b))]   # within 200 ns at 200 MHz
            if len(after):
                acc["tF"].append(int(after[0]) - r0)
            prev = r0
        info.append(row)
        if row["end_by"] == "device":
            dev_end += 1
        else:
            host_end += 1
        pauses += row["pauses"]
    # tZ proxy: DMACK- rise to the next register strobe fall with DMACK- high
    ev = register_events(data, names, lv_r, lv_w, ack)
    ev_t = np.array([e[0] for e in ev], dtype=np.int64)
    for a, b in bursts:
        k = np.searchsorted(ev_t, b, side="left")
        if k < len(ev_t) and 0 < ev_t[k] - b < 200:     # a register cycle close behind the burst
            acc["tZ"].append(int(ev_t[k]) - b)
    # DMARQ outside command windows
    wins = windows_from_events(ev, rq_r, len(data), window_from_start)
    outside = []
    for q in rq_r:
        if not any(s <= q <= e for s, e in wins):
            outside.append(int(q))
    if outside:
        errors.append("DMARQ asserted outside any DMA command window %d time(s), first at sample %d (%.3f us)"
                      % (len(outside), outside[0], outside[0] * ns / 1e3))
    # judge against Table 68
    results = []
    for key, vals in acc.items():
        if not vals:
            results.append((key, np.array([]), None, 0))
            continue
        arr = np.array(vals, dtype=float) * ns
        bad = 0
        if key in lim:
            kind = MW_LIMITS[key][0]
            bad = int((arr < lim[key] - tolerance).sum() if kind == "min" else (arr > lim[key] + tolerance).sum())
            if bad:
                errors.append("%s: %d of %d outside the mode %d limit (%s %d ns), worst %.0f ns"
                              % (key, bad, len(arr), mode, kind, lim[key], arr.min() if kind == "min" else arr.max()))
        if key == "tZ" and tz_min is not None and arr.min() < tz_min:
            errors.append("tZ proxy min %.0f ns is under %g ns" % (arr.min(), tz_min))
        results.append((key, arr, lim.get(key), bad))
    return {"ns": ns, "mode": mode, "bursts": info, "results": results, "errors": errors, "notes": notes,
            "words_in": words_r, "words_out": words_w, "device_end": dev_end, "host_end": host_end, "pauses": pauses,
            "host_paused": host_paused, "dmarq_outside": len(outside), "windows": len(wins),
            "te_cycles": tE_cycles, "te_unmeasured": tE_unmeasured}


LABELS = {"t0": "t0  strobe fall to next fall", "tD": "tD  strobe low", "tKR": "tKR DIOR- high", "tKW": "tKW DIOW- high",
          "tI": "tI  DMACK- fall to first strobe", "tJ": "tJ  last strobe rise to DMACK- rise",
          "tLR": "tLR DIOR- fall to DMARQ fall", "tLW": "tLW DIOW- fall to DMARQ fall",
          "tZ": "tZ proxy DMACK- rise to next register strobe", "tE": "tE  DIOR- fall to last DD change (signed)",
          "tF": "tF  DIOR- rise to first DD change"}


def print_report(res, path=""):
    say = print
    say("%s: Multiword DMA mode %d, %d burst(s): %d DIOR- words, %d DIOW- words, %d ended by the device, %d by the host, "
        "%d pause(s), %d command window(s)" % (path, res["mode"], len(res["bursts"]), res["words_in"], res["words_out"],
                                                  res["device_end"], res["host_end"], res["pauses"], res["windows"]))
    for i, b in enumerate(res["bursts"][:20]):
        say("  burst %d: samples %d-%d, DIOR- %d DIOW- %d, ended by %s, %d pause(s)"
            % (i, b["start"], b["end"], b["dior"], b["diow"], b["end_by"], b["pauses"]))
    if len(res["bursts"]) > 20:
        say("  ... %d more bursts" % (len(res["bursts"]) - 20))
    for key, arr, limit, bad in res["results"]:
        if not len(arr):
            say("  %-46s n=0" % LABELS[key])
            continue
        line = "  %-46s n=%-6d min %7.1f  median %7.1f  max %7.1f ns" % (LABELS[key], len(arr), arr.min(), np.median(arr), arr.max())
        if limit is not None:
            line += "   limit %s %d: %d outside" % (MW_LIMITS[key][0], limit, bad)
        say(line)
    if res["host_paused"]:
        say("  host paused after the last strobe (DMARQ fell more than %d ns later, not judged): %d" % (TL_WINDOW_NS, res["host_paused"]))
    say("  tE: %d DIOR- cycles, %d with no DD change (repeated data cannot be timed)" % (res["te_cycles"], res["te_unmeasured"]))
    for n in res["notes"]:
        say("  note: " + n)
    for e in res["errors"]:
        say("  ERROR: " + e)
    say("  %s" % ("%d error(s)" % len(res["errors"]) if res["errors"] else "no errors"))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="la_measure.py dma", description=__doc__.split("\n\n")[0])
    ap.add_argument("capture")
    ap.add_argument("--mode", choices=sorted(MODES), default="mw2")
    ap.add_argument("--dmarq", default="DMARQ", help="channel that carries DMARQ (default DMARQ; Dn is channel n)")
    ap.add_argument("--dmack", default="DMACK", help="channel that carries DMACK- (default DMACK; Dn is channel n)")
    ap.add_argument("--window-from-start", action="store_true", help="the capture starts inside a DMA command")
    ap.add_argument("--tolerance", type=float, default=0, metavar="NS", help="widen every limit by this much (default 0)")
    ap.add_argument("--tz-min", type=float, metavar="NS", help="call a tZ proxy below this an error")
    ap.add_argument("--check", action="store_true", help="exit 1 when there are errors, or no burst")
    a = ap.parse_args(argv)
    rate, names, data = load_sr(a.capture)
    res = analyse(rate, names, data, MODES[a.mode], a.dmarq, a.dmack, a.window_from_start, a.tz_min, a.tolerance)
    print_report(res, a.capture)
    return 1 if (a.check and (res["errors"] or not res["bursts"])) else 0


if __name__ == "__main__":
    sys.exit(main())
