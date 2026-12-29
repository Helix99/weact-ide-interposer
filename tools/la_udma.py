#!/usr/bin/env python3
"""Ultra DMA data-in and data-out timing from a logic-analyser capture: `la_udma.py CAPTURE.sr [--mode 0|1|2] [--check]`.

Needs the interposer names of docs/GUIDE.md section 4 with DMARQ and DMACK- swapped in (section 5). The data timings use the DD lines
that are sampled. In an Ultra DMA data-in burst the lines mean: IORDY = DSTROBE (device), DIOR- = HDMARDY- (host),
DIOW- = STOP (host).

What it checks, the device's side of ATA/ATAPI-6 Table 69 (ns; every time is a whole number of samples, 5 ns at 200 MHz, taken at
the interposer, not at the device's connector):
  burst      a DMACK- low interval wholly inside the capture. Words = DSTROBE edges in it.
  tCYC       DSTROBE edge to the next edge (min). Not across a host pause: a pair with HDMARDY- negated or asserted between them
             is left out.
  t2CYC      DSTROBE edge to the next edge of the same direction (min), on the same rule.
  tDVS       last DD change before a DSTROBE edge, to that edge (min). Only edges whose data changed on the sampled lines count.
  tDVH       a DSTROBE edge to the first DD change after it (min), on the same rule.
  tFS        STOP negation and HDMARDY- assertion (the later) to the first DSTROBE edge of the burst (max).
  tRFS       HDMARDY- negation to the last DSTROBE edge before HDMARDY- is asserted again (max).
  tLI        host end (STOP asserted while DMARQ is still asserted): STOP assertion to DMARQ negation (max).
  tSS        device end (DMARQ negated before STOP): last DSTROBE edge to DMARQ negation (min).
  DSTROBE    must be high (negated by the device) when DMACK- is negated. Edges after STOP is asserted are not words: at most one,
             a rise (the DSTROBE return).
Data-out (analyse_out): the lines mean IORDY = DDMARDY- (device), DIOR- = HSTROBE (host), DIOW- = STOP (host).
A burst is data-out when IORDY falls in it before DIOR- does (the device asserts DDMARDY-, then the host strobes); data-in when DIOR-
falls first (the host asserts HDMARDY-, then the device strobes). Each function judges only its own bursts, so a WRITE step's capture,
which holds both its writes and its read-back, is judged by both.
  burst      as data-in. Words = HSTROBE edges before DMARQ is negated; at most one edge after it, a rise (HSTROBE's return).
  tCYC/t2CYC the host's HSTROBE edges, as data-in (no pause rule: a host pause is only a longer gap).
  tDS        last DD change before an HSTROBE edge, to the edge (min): the receiver's setup limit, seen at the interposer. Only edges whose data changed on the sampled lines count.
  tDH        an HSTROBE edge to the first DD change after it (min): the receiver's hold limit.
  tLI        STOP negated to DDMARDY- asserted; host end: STOP asserted to DMARQ negated, and to DDMARDY- negated (max).
  tRP        device end (DMARQ negated before STOP): DDMARDY- negation to DMARQ negation (min).
  tRFS       device end: DDMARDY- negation to the host's last HSTROBE edge (max; the host's limit).
  tSS        host end: last HSTROBE edge to STOP assertion (min; the host's limit).
  DDMARDY-   must be high when DMACK- is negated, and never asserted with STOP asserted.
A gap in the stream (a dropped USB payload) cannot be seen in the file: it shows as an impossible interval, so a measurement far below
the mode's own cycle is printed with its sample index for a look. --tolerance NS widens every limit (one sample is 5 ns at 200 MHz).
Exit status 0 when it ran; --check makes it 1 when there are errors or when no burst was found.
"""
import argparse
import sys

import numpy as np

from la_measure import changes, channel, deglitch, edges, load_sr

# ATA/ATAPI-6 Table 69, modes 0-2.
U_LIMITS = {
    "tCYC": ("min", (112, 73, 54)), "t2CYC": ("min", (230, 153, 115)), "tDVS": ("min", (70.0, 48.0, 31.0)),
    "tDVH": ("min", (6.2, 6.2, 6.2)), "tFS": ("max", (230, 200, 170)), "tRFS": ("max", (75, 70, 60)),
    "tLI": ("max", (150, 150, 150)), "tSS": ("min", (50, 50, 50)),
}


# ATA/ATAPI-6 Table 69, modes 0-2, data-out (tDS, tDH: the receiver's; tRP: the device's)
UO_LIMITS = {
    "tCYC": ("min", (112, 73, 54)), "t2CYC": ("min", (230, 153, 115)), "tDS": ("min", (15.0, 10.0, 7.0)),
    "tDH": ("min", (5.0, 5.0, 5.0)), "tLI": ("max", (150, 150, 150)), "tRP": ("min", (160, 125, 100)),
    "tRFS": ("max", (75, 70, 60)), "tSS": ("min", (50, 50, 50)),
}


def burst_dir(a, b, dior_f, iordy_f):
    """'in', 'out' or None (neither line falls in the burst): whichever of DIOR- and IORDY falls first after DMACK- (sample a)."""
    d = dior_f[(dior_f > a) & (dior_f < b)]
    r = iordy_f[(iordy_f > a) & (iordy_f < b)]
    if not len(d) and not len(r):
        return None
    if not len(r) or (len(d) and d[0] < r[0]):
        return "in"
    return "out"


def resolve(names, want):
    if want in names:
        return names[want]
    if want.startswith("D") and want[1:].isdigit():
        return int(want[1:])
    sys.exit("no channel %s in the capture: UDMA timing needs DMARQ and DMACK- swapped in (docs/GUIDE.md section 5)" % want)


def analyse(rate, names, data, mode=2, dmarq="DMARQ", dmack="DMACK", tolerance=0):
    ns = 1e9 / rate
    removed = {}

    def line(name, bit=None):
        v, k = deglitch(channel(data, names[name] if bit is None else bit))
        removed[name] = k
        return v

    strobe = line("IORDY")
    hdmardy = line("DIOR")
    stop = line("DIOW")
    rq = line("DMARQ", resolve(names, dmarq))
    ack = line("DMACK", resolve(names, dmack))
    own = (resolve(names, dmarq), resolve(names, dmack))
    dd_bits = [names[n] for n in ("DD%d" % i for i in range(8)) if n in names and names[n] not in own]
    dch = changes(data, sum(1 << b for b in dd_bits))

    ack_f, ack_r = edges(ack)
    s_f, s_r = edges(strobe)
    s_all = np.sort(np.concatenate([s_f, s_r]))
    h_f, h_r = edges(hdmardy)
    st_f, st_r = edges(stop)
    rq_f, _ = edges(rq)

    m = {k: [] for k in U_LIMITS}
    where = {k: [] for k in U_LIMITS}
    errors = []
    bursts = []
    words = 0
    for a in ack_f:
        j = np.searchsorted(ack_r, a)
        if j >= len(ack_r):
            break
        b = ack_r[j]
        e = s_all[(s_all > a) & (s_all < b)]
        if burst_dir(a, b, h_f, s_f) == "out":  # a data-out burst: analyse_out's
            continue
        # edges after STOP is asserted are the DSTROBE return, not words: at most one, a rise
        st_up = st_r[(st_r > a) & (st_r < b)]
        if len(st_up):
            ret = e[e >= st_up[0]]
            e = e[e < st_up[0]]
            if len(ret) > 1 or (len(ret) == 1 and strobe[ret[0]] == 0):
                errors.append("burst at sample %d: %d DSTROBE edge(s) after STOP, not one return to high" % (a, len(ret)))
        bursts.append((a, b, len(e)))
        words += len(e)
        if len(e) == 0:
            continue
        # host pauses: HDMARDY- rises inside the burst
        hr = h_r[(h_r > a) & (h_r < b)]
        hf = h_f[(h_f > a) & (h_f < b)]
        # tCYC / t2CYC, not across a pause: HDMARDY- negated or asserted again between the two edges
        hx = np.sort(np.concatenate([hr, hf]))

        def paused(t0, t1):
            return np.any((hx > t0) & (hx < t1))

        for i in range(1, len(e)):
            if paused(e[i - 1], e[i]):
                continue
            m["tCYC"].append((e[i] - e[i - 1]) * ns)
            where["tCYC"].append(e[i - 1])
            if i >= 2 and not paused(e[i - 2], e[i]):
                m["t2CYC"].append((e[i] - e[i - 2]) * ns)
                where["t2CYC"].append(e[i - 2])
        # tDVS / tDVH
        prev = a
        for i, t in enumerate(e):
            c = dch[(dch > prev) & (dch <= t)]
            if len(c) and i > 0:
                m["tDVS"].append((t - c[-1]) * ns)
                where["tDVS"].append(t)
            nxt = e[i + 1] if i + 1 < len(e) else b
            c = dch[(dch > t) & (dch < nxt)]
            if len(c) and i + 1 < len(e):
                m["tDVH"].append((c[0] - t) * ns)
                where["tDVH"].append(t)
            prev = t
        # tFS: the later of STOP negation and HDMARDY- assertion, in the burst, before the first edge
        sf = st_f[(st_f > a) & (st_f < e[0])]
        hff = hf[hf < e[0]]
        start = max(sf[-1] if len(sf) else a, hff[-1] if len(hff) else a)
        m["tFS"].append((e[0] - start) * ns)
        where["tFS"].append(start)
        # tRFS: each HDMARDY- negation to the last edge before HDMARDY- is asserted again
        for r in hr:
            again = hf[hf > r]
            lim = again[0] if len(again) else b
            after = e[(e > r) & (e < lim)]
            m["tRFS"].append(((after[-1] - r) if len(after) else 0) * ns)
            where["tRFS"].append(r)
        # termination
        rqd = rq_f[(rq_f > a) & (rq_f < b)]
        sr = st_r[(st_r > a) & (st_r < b)]
        if len(rqd) and (not len(sr) or rqd[0] < sr[0]):
            m["tSS"].append((rqd[0] - e[e < rqd[0]][-1]) * ns if np.any(e < rqd[0]) else float("inf"))
            where["tSS"].append(rqd[0])
            kind = "device"
        elif len(sr):
            if rq[sr[0]]:
                m["tLI"].append(((rqd[0] - sr[0]) if len(rqd) else (b - sr[0])) * ns)
                where["tLI"].append(sr[0])
            kind = "host"
        else:
            kind = "?"
        if strobe[b - 1] == 0:
            errors.append("burst at sample %d: DSTROBE low when DMACK- negated" % a)
        bursts[-1] = (a, b, len(e), kind)

    res = {"ns": ns, "mode": mode, "bursts": bursts, "words": words, "removed": removed, "errors": errors, "m": {}, "samples": len(data)}
    for k, (kind, lim) in U_LIMITS.items():
        v = np.array(m[k], dtype=float)
        w = np.array(where[k], dtype=np.int64)
        res["m"][k] = (v, w)
        if not len(v):
            continue
        bad = v < lim[mode] - tolerance if kind == "min" else v > lim[mode] + tolerance
        for x, s in zip(v[bad][:5], w[bad][:5]):
            errors.append("%s %.1f ns at sample %d (mode %d %s %s)" % (k, x, s, mode, kind, lim[mode]))
        if bad.sum() > 5:
            errors.append("%s: %d more outside" % (k, bad.sum() - 5))
    return res


def analyse_out(rate, names, data, mode=2, dmarq="DMARQ", dmack="DMACK", tolerance=0):
    ns = 1e9 / rate
    removed = {}

    def line(name, bit=None):
        v, k = deglitch(channel(data, names[name] if bit is None else bit))
        removed[name] = k
        return v

    rdy = line("IORDY")
    hs = line("DIOR")
    stop = line("DIOW")
    rq = line("DMARQ", resolve(names, dmarq))
    ack = line("DMACK", resolve(names, dmack))
    own = (resolve(names, dmarq), resolve(names, dmack))
    dd_bits = [names[n] for n in ("DD%d" % i for i in range(8)) if n in names and names[n] not in own]
    dch = changes(data, sum(1 << b for b in dd_bits))
    ack_f, ack_r = edges(ack)
    r_f, r_r = edges(rdy)
    h_f, h_r = edges(hs)
    h_all = np.sort(np.concatenate([h_f, h_r]))
    st_f, st_r = edges(stop)
    rq_f, _ = edges(rq)
    m = {k: [] for k in UO_LIMITS}
    where = {k: [] for k in UO_LIMITS}
    errors, bursts, words = [], [], 0

    def put(k, v, at):
        m[k].append(v * ns)
        where[k].append(at)

    for a in ack_f:
        j = np.searchsorted(ack_r, a)
        if j >= len(ack_r):
            break
        b = ack_r[j]
        e = h_all[(h_all > a) & (h_all < b)]
        if burst_dir(a, b, h_f, r_f) != "out":  # a data-in burst, or no data: analyse's
            continue
        rqd = rq_f[(rq_f > a) & (rq_f < b)]
        end = rqd[0] if len(rqd) else b
        ret = e[e > end]
        e = e[e < end]
        if len(ret) > 1 or (len(ret) == 1 and hs[ret[0]] == 0):
            errors.append("burst at sample %d: %d HSTROBE edge(s) after DMARQ negated, not one return to high" % (a, len(ret)))
        words += len(e)
        for i in range(1, len(e)):
            put("tCYC", e[i] - e[i - 1], e[i - 1])
            if i >= 2:
                put("t2CYC", e[i] - e[i - 2], e[i - 2])
        prev = a
        for i, t in enumerate(e):
            c = dch[(dch > prev) & (dch <= t)]
            if len(c) and i > 0:
                put("tDS", t - c[-1], t)
            nxt = e[i + 1] if i + 1 < len(e) else end
            c = dch[(dch > t) & (dch < nxt)]
            if len(c) and i + 1 < len(e):
                put("tDH", c[0] - t, t)
            prev = t
        # DDMARDY- asserted after STOP negated
        sf = st_f[(st_f > a) & (st_f < b)]
        rf = r_f[(r_f > a) & (r_f < b)]
        if len(sf) and len(rf):
            put("tLI", rf[0] - sf[0], sf[0])
            if len(rf) > 1:
                errors.append("burst at sample %d: DDMARDY- asserted %d times" % (a, len(rf)))
        sr = st_r[(st_r > a) & (st_r < b)]
        rr = r_r[(r_r > a) & (r_r < b)]
        if len(rqd) and (not len(sr) or rqd[0] < sr[0]):  # the device's end
            kind = "device"
            if len(rr) and rr[0] <= rqd[0]:
                put("tRP", rqd[0] - rr[0], rr[0])
                after = e[e > rr[0]]
                put("tRFS", (after[-1] - rr[0]) if len(after) else 0, rr[0])
            else:
                errors.append("burst at sample %d: DMARQ negated with DDMARDY- still asserted" % a)
        elif len(sr):
            kind = "host"
            if len(e):
                put("tSS", sr[0] - e[-1], sr[0])
            put("tLI", ((rqd[0] - sr[0]) if len(rqd) else (b - sr[0])), sr[0])
            if len(rr) and rdy[sr[0]] == 0:
                put("tLI", rr[0] - sr[0], sr[0])
        else:
            kind = "?"
        if rdy[b - 1] == 0 or (b + 1 < len(rdy) and rdy[b + 1] == 0):
            errors.append("burst at sample %d: DDMARDY- low when DMACK- negated" % a)
        bursts.append((a, b, len(e), kind))
    res = {"ns": ns, "mode": mode, "bursts": bursts, "words": words, "removed": removed, "errors": errors, "m": {}, "samples": len(data),
           "limits": UO_LIMITS, "dir": "out"}
    for k, (kind, lim) in UO_LIMITS.items():
        v = np.array(m[k], dtype=float)
        w = np.array(where[k], dtype=np.int64)
        res["m"][k] = (v, w)
        if not len(v):
            continue
        bad = v < lim[mode] - tolerance if kind == "min" else v > lim[mode] + tolerance
        for x, s_ in zip(v[bad][:5], w[bad][:5]):
            errors.append("%s %.1f ns at sample %d (mode %d %s %s)" % (k, x, s_, mode, kind, lim[mode]))
        if bad.sum() > 5:
            errors.append("%s: %d more outside" % (k, bad.sum() - 5))
    return res


def print_report(res, path=""):
    mode = res["mode"]
    limits = res.get("limits", U_LIMITS)
    edge = "HSTROBE edges" if res.get("dir") == "out" else "DSTROBE edges"
    kinds = {}
    for b in res["bursts"]:
        kinds[b[3] if len(b) > 3 else "empty"] = kinds.get(b[3] if len(b) > 3 else "empty", 0) + 1
    print("%s: %d samples (%.2f ms), UDMA mode %d, data-%s" % (path, res["samples"], res["samples"] * res["ns"] / 1e6, mode,
                                                                res.get("dir", "in")))
    print("  bursts %d (%s), %s (words) %d" % (len(res["bursts"]), ", ".join("%s %d" % kv for kv in sorted(kinds.items())), edge,
                                              res["words"]))
    print("  one-sample spikes removed: %s" % ", ".join("%s %d" % kv for kv in res["removed"].items()))
    for k, (kind, lim) in limits.items():
        v, _ = res["m"][k]
        if not len(v):
            print("  %-6s n=0" % k)
            continue
        bad = (v < lim[mode]).sum() if kind == "min" else (v > lim[mode]).sum()
        print("  %-6s n=%-7d min %7.1f  median %7.1f  max %7.1f ns   %s %s: %d outside" % (
            k, len(v), v.min(), float(np.median(v)), v.max(), kind, lim[mode], bad))
    print("  ERRORS: %s" % ("none" if not res["errors"] else ""))
    for e in res["errors"]:
        print("    " + e)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("capture")
    ap.add_argument("--mode", type=int, choices=(0, 1, 2), default=2)
    ap.add_argument("--dmarq", default="DMARQ", help="channel that carries DMARQ (default DMARQ; Dn is channel n)")
    ap.add_argument("--dmack", default="DMACK", help="channel that carries DMACK- (default DMACK; Dn is channel n)")
    ap.add_argument("--tolerance", type=float, default=0, metavar="NS", help="widen every limit by this much (default 0)")
    ap.add_argument("--check", action="store_true", help="exit 1 when there are errors, or no burst")
    a = ap.parse_args(argv)
    rate, names, data = load_sr(a.capture)
    res = analyse(rate, names, data, a.mode, a.dmarq, a.dmack, a.tolerance)
    out = analyse_out(rate, names, data, a.mode, a.dmarq, a.dmack, a.tolerance)
    if res["bursts"] or not out["bursts"]:
        print_report(res, a.capture)
    if out["bursts"]:
        print_report(out, a.capture)
    return 1 if (a.check and (res["errors"] or out["errors"] or not (res["bursts"] or out["bursts"]))) else 0


if __name__ == "__main__":
    sys.exit(main())
