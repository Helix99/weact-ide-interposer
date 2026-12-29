#!/usr/bin/env python3
"""Check that the logic analyser and the interposer work, and that the bus traffic makes sense (docs/GUIDE.md section 7).

  la_check.py idle    Host on and idle. Checks the USB 3 link, 200 MHz and a 1 s stream, then the idle levels: IORDY, DIOR-
                      and DIOW- must read high. That proves the 3.3 V supply and the channel order.
  la_check.py reset   Arms a trigger on the first write to the Command register, then waits for someone to reset the host. The
                      BIOS's IDENTIFY must be decoded: an IDENTIFY command (ECh or A1h) to device 0, Status reads, and 256
                      data reads. With --model TEXT the model string must start with TEXT, which proves the sampled data
                      lines, the address lines and both strobes end to end. The drive must be device 0 (master).
  la_check.py blocks  Arms the same trigger and takes a capture (--ms) while the host reads or writes. No IDENTIFY is needed.
                      Checks every DRQ block of device 0 (la_blocks.py): its word count, DRQ and no BSY inside a block, and
                      BSY or DRQ clear right after its last word. The reset part runs the same block checks.

  la_check.py idle|reset|blocks --file CAPTURE.sr   checks an existing capture instead of taking one.

A new capture and its .txt report go to captures/ (--out). Exit status 0 only when every check passed.
"""
import argparse
import datetime
import os
import sys
import tempfile

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import la_capture  # noqa: E402
from la_blocks import block_checks  # noqa: E402
from la_measure import channel, deglitch, edges, load_sr, strobe_cycles  # noqa: E402

SWAPS = {}      # channels rewired through J2 (--swap or LA_SWAPS). A DDn that gave up its channel is not sampled: decoded bytes
                # carry that bit as 0, and dd_mask() says which bits are known.
MODEL = None    # --model


def dd_mask(names):
    """Bits of DD0-7 that the capture sampled (0xFF with no swap, 0xBF with INTRQ in place of DD6)."""
    return sum(1 << i for i in range(8) if f"DD{i}" in names)


def not_sampled(mask):
    return " ".join(f"DD{i}" for i in range(8) if not mask >> i & 1)


def byte_text(b, mask):
    """A decoded byte; '?' marks one with bits that were not sampled (they read 0)."""
    return f"{b:02X}h" + ("" if mask == 0xFF else "?")


OUT = "captures"
# Idle, the strobes are negated and IORDY is pulled up. CS0-/CS1-/DA keep the host's last address, which may
# be asserted, so they are reported, not checked.
IDLE_HIGH = ["IORDY", "DIOR", "DIOW"]   # channels 5, 6, 7
REVERSED = ["DD2", "DD1", "DD0"]        # channels 10, 9, 8: where they land if the order is reversed
COMMANDS = {0x08: "DEVICE RESET", 0x10: "RECALIBRATE", 0x20: "READ SECTORS", 0x90: "EXECUTE DEVICE DIAGNOSTIC",
            0x91: "INITIALIZE DEVICE PARAMETERS", 0xA0: "PACKET", 0xA1: "IDENTIFY PACKET DEVICE",
            0xC4: "READ MULTIPLE", 0xC6: "SET MULTIPLE MODE", 0xE5: "CHECK POWER MODE",
            0xEC: "IDENTIFY DEVICE", 0xEF: "SET FEATURES"}

lines = []
results = []


def say(text=""):
    print(text, flush=True)
    lines.append(text)


def check(ok, what):
    results.append((bool(ok), what))
    say(f"  [{'PASS' if ok else 'FAIL'}] {what}")
    return ok


def link_checks(stream=True):
    say("Analyser")
    r = la_capture.info()
    if not check(r["found"], f"found: {r['device']} at {r['conn']}" if r["found"] else f"found ({r['message']})"):
        return False
    if not check(r["usb3"], f"USB 3 link: {r['message']}"):
        return False
    if not stream:
        return True
    # A trigger keeps the analyser streaming until it fires, so the link must hold for more than a moment. A link through a
    # hub has passed a 10 ms capture and then dropped after about 114 ms.
    with tempfile.TemporaryDirectory() as tmp:
        return capture(f"{tmp}/stream.sr", "200M", 1000, "none", 60, "1 s stream at 200 MHz")


def capture(path, rate, ms, trigger, timeout, label=None):
    r = la_capture.capture(path, rate, ms, trigger=trigger, timeout=timeout, swaps=SWAPS)
    label = label or f"capture {path}"
    if r.retried:
        say(f"  {label}: no data on the first start (the analyser does this after a long capture); started again")
    return check(r.ok, f"{label}: {r.message}")


def idle_checks(path):
    rate, names, data = load_sr(path)
    say(f"Idle levels ({len(data)} samples at {rate / 1e6:g} MHz)")
    high = {n: bool(channel(data, names[n]).min()) for n in names}
    say("  always high: " + (" ".join(n for n in names if high[n]) or "none"))
    if not any(channel(data, b).max() for b in names.values()):
        check(False, "some channel high (all read 0: is J3 powered and the host on?)")
        return
    ok = check(all(high[n] for n in IDLE_HIGH), f"{', '.join(IDLE_HIGH)} high (channels 5, 6, 7)")
    if not ok and all(high.get(n) for n in REVERSED):
        say("  The pattern sits on channels 10, 9, 8: the channel order is reversed (docs/GUIDE.md section 6).")
    if all(n in names for n in ("CS0", "CS1", "DA2", "DA1", "DA0")):
        v = int(data[-1])
        bit = lambda n: (v >> names[n]) & 1  # noqa: E731
        say(f"  address at rest: CS0- {bit('CS0')}, CS1- {bit('CS1')}, DA {bit('DA2') * 4 + bit('DA1') * 2 + bit('DA0')} (the host's last access)")
    activity = [n for n in ("DIOR", "DIOW") if channel(data, names[n]).min() == 0 and channel(data, names[n]).max() == 1]
    if activity:
        say(f"  Note: {' and '.join(activity)} pulsed during the capture, so the host was not idle.")


def cycles(data, names, strobe):
    """Strobe cycles as (fall, rise, cs0, cs1, da, byte at the last low sample)."""
    level, spikes = deglitch(channel(data, names[strobe]))
    f, r = strobe_cycles(*edges(level))
    v = data[r - 1].astype(np.int64)
    bit = lambda n: (v >> names[n]) & 1  # noqa: E731
    da = (bit("DA2") << 2) | (bit("DA1") << 1) | bit("DA0")
    byte = sum(bit(f"DD{i}") << i for i in range(8) if f"DD{i}" in names)  # a bit not sampled reads 0
    return f, r, bit("CS0"), bit("CS1"), da, byte, spikes


def decode_events(data, names):
    events = []
    for strobe in ("DIOR", "DIOW"):
        f, r, cs0, cs1, da, byte, spikes = cycles(data, names, strobe)
        events += [(int(f[i]), strobe, int(cs0[i]), int(cs1[i]), int(da[i]), int(byte[i])) for i in range(len(f))]
    events.sort()
    return events


def drq_block_checks(events, rate, mask=0xFF, required=False):
    if mask != 0xFF:
        # Command codes and PACKET byte counts need all eight bits, so block lengths cannot be judged. In the blocks part they are
        # the whole test, so it fails rather than passing on nothing.
        why = f"{not_sampled(mask)} not sampled, so command codes and byte counts are not known"
        if required:
            check(False, f"DRQ block checks: {why}. Undo the swap (docs/GUIDE.md section 5)")
        else:
            say(f"  DRQ block checks skipped: {why}")
        return
    problems, notes = block_checks(events, rate)
    for n in notes:
        say("  " + n)
    for p in problems[:20]:
        say("  !! " + p)
    if len(problems) > 20:
        say(f"  !! ... {len(problems) - 20} more")
    blocks = int(notes[0].split(" DRQ blocks")[0].split(", ")[-1]) if notes else 0
    check(blocks > 0 and not problems, f"DRQ blocks: {blocks} checked, word counts right, BSY or DRQ clear after each last word")


IORDY_EXPECT = None  # --iordy: None (not checked), "never" or "reads"


def iordy_checks(data, names, rate):
    """never: IORDY is not low in the capture. reads: IORDY goes low only inside a DIOR- strobe, falls within
    tA (35 ns, plus one sample of resolution) of DIOR- falling, and is low for at most tB (1250 ns); the low times are reported.
    Times are at the interposer, a whole number of samples."""
    if IORDY_EXPECT is None or "IORDY" not in names:
        return
    ns = 1e9 / rate
    lvl, spikes = deglitch(channel(data, names["IORDY"]))
    ifall, irise = edges(lvl)
    say(f"  IORDY: {len(ifall)} times low, {spikes} one-sample spikes removed")
    if IORDY_EXPECT == "never":
        check(len(ifall) == 0, "IORDY never low")
        return
    dl, _ = deglitch(channel(data, names["DIOR"]))
    f, r = strobe_cycles(*edges(dl))
    outside, ta, tb = 0, [], []
    for x in ifall:
        k = np.searchsorted(f, x, side="right") - 1
        if k < 0 or x >= r[k]:
            outside += 1
            continue
        ta.append((x - f[k]) * ns)
        up = irise[np.searchsorted(irise, x)] if np.searchsorted(irise, x) < len(irise) else None
        if up is not None:
            tb.append((up - x) * ns)
    if ta:
        say(f"  DIOR- fall to IORDY fall: {min(ta):.0f} to {max(ta):.0f} ns; IORDY low {min(tb) if tb else 0:.0f} to {max(tb) if tb else 0:.0f} ns, "
            f"over {len(ta)} read strobes of {len(f)}")
    check(outside == 0, f"IORDY low only inside DIOR- strobes ({outside} outside)")
    check(bool(ta) and max(ta) <= 35 + ns, "IORDY falls within tA (35 ns, one sample of resolution) of DIOR- falling")
    check(bool(tb) and max(tb) <= 1250, "IORDY low for at most tB (1250 ns)")


def intrq_checks(data, names, rate, events):
    """INTRQ, when it is swapped in (docs/GUIDE.md section 5). Reports each rise and fall. A pending interrupt is cleared by a device 0 Status read (ATA-6),
    released when the host selects device 1 or sets nIEN, and dropped by SRST, so every fall must follow one of those within FALL_WINDOW_US."""
    if "INTRQ" not in names:
        return
    us = 1e6 / rate
    lvl, spikes = deglitch(channel(data, names["INTRQ"]))
    falls, rises = edges(lvl)  # edges() gives (falls, rises)
    say(f"  INTRQ: {len(rises)} rises, {len(falls)} falls, {spikes} one-sample spikes removed; "
        f"level {int(lvl[0])} at the start, {int(lvl[-1])} at the end")
    causes = [e for e in events if e[2] == 0 and e[3] == 1 and ((e[1] == "DIOR" and e[4] == 7) or (e[1] == "DIOW" and e[4] == 6))]
    causes += [e for e in events if e[1] == "DIOW" and e[2] == 1 and e[3] == 0 and e[4] == 6]
    causes.sort()
    starts = [c[0] for c in causes]
    unexplained, lag = [], []
    for f in falls:
        k = np.searchsorted(starts, f, side="right") - 1
        if k < 0 or (f - starts[k]) * us > FALL_WINDOW_US:
            unexplained.append(f)
        else:
            lag.append(((f - starts[k]) * us, causes[k]))
    for f in falls[:8]:
        k = np.searchsorted(starts, f, side="right") - 1
        what = "nothing" if k < 0 else ("Status read" if causes[k][1] == "DIOR" else
                                        "Device write" if causes[k][2] == 0 else "Device Control write")
        say(f"    fall at {f * us:12.2f} us, {((f - starts[k]) * us) if k >= 0 else 0:.2f} us after the last {what}")
    if lag:
        say(f"  INTRQ fall after its cause: {min(g for g, _ in lag):.2f} to {max(g for g, _ in lag):.2f} us")
    check(len(rises) + len(falls) > 0, "INTRQ moved during the capture (its channel sees the line)")
    check(not unexplained, f"every INTRQ fall comes within {FALL_WINDOW_US} us of a Status read, Device write or Device Control write"
          + (f" ({len(unexplained)} do not, first at {unexplained[0] * us:.2f} us)" if unexplained else ""))


FALL_WINDOW_US = 2.0


def blocks_checks(path):
    rate, names, data = load_sr(path)
    say(f"Block capture ({len(data)} samples at {rate / 1e6:g} MHz, {len(data) * 1e3 / rate:.0f} ms)")
    events = decode_events(data, names)
    drq_block_checks(events, rate, dd_mask(names), required=True)
    iordy_checks(data, names, rate)
    intrq_checks(data, names, rate, events)


def reset_checks(path):
    rate, names, data = load_sr(path)
    ns = 1e9 / rate
    mask = dd_mask(names)
    if mask != 0xFF:
        say(f"  {not_sampled(mask)} not sampled: those bits read 0 in bytes marked ?")
    if not mask & 0x10:
        say("  Without DD4 device 0 and device 1 cannot be told apart: every command is shown as device 0")
    say(f"Reset capture ({len(data)} samples at {rate / 1e6:g} MHz, {len(data) * ns / 1e6:.0f} ms)")
    events = []
    for strobe in ("DIOR", "DIOW"):
        f, r, cs0, cs1, da, byte, spikes = cycles(data, names, strobe)
        widths = (r - f) * ns
        say(f"  {strobe}-: {len(f)} cycles, low {widths.min() if len(f) else 0:.0f} to {widths.max() if len(f) else 0:.0f} ns, "
            f"{spikes} one-sample spikes removed")
        check(len(f) and widths.min() >= 25, f"{strobe}- cycles present, none shorter than 25 ns")
        events += [(int(f[i]), strobe, int(cs0[i]), int(cs1[i]), int(da[i]), int(byte[i])) for i in range(len(f))]
    events.sort()

    dev = 0
    commands = []   # (index in events, code, device)
    status = {}
    for i, (_, strobe, cs0, cs1, da, byte) in enumerate(events):
        if cs0 == 0 and cs1 == 1 and strobe == "DIOW" and da == 6:
            dev = (byte >> 4) & 1
        elif cs0 == 0 and cs1 == 1 and strobe == "DIOW" and da == 7:
            commands.append((i, byte, dev))
        elif cs0 == 0 and cs1 == 1 and strobe == "DIOR" and da == 7 and dev == 0:
            status[byte] = status.get(byte, 0) + 1
    name = lambda c: " or ".join(n for k, n in COMMANDS.items() if k & mask == c) or "?"  # noqa: E731
    say("  commands: " + (", ".join(f"{byte_text(c, mask)} {name(c)} (dev {d})" for _, c, d in commands) or "none"))
    check(commands, "a Command register write decoded")
    top = sorted(status.items(), key=lambda kv: -kv[1])[:6]
    flags = lambda s: "+".join(n for b, n in ((7, "BSY"), (6, "DRDY"), (3, "DRQ"), (0, "ERR")) if s >> b & 1) or "-"  # noqa: E731
    say("  device 0 Status reads: " + (", ".join(f"{byte_text(s, mask)} {flags(s)} x{n}" for s, n in top) or "none"))
    check(any(not s >> 7 & 1 and s >> 3 & 1 for s in status), "a device 0 Status read with BSY clear and DRQ set")

    found = False
    for k, (i, code, d) in enumerate(commands):
        if code not in (0xEC & mask, 0xA1 & mask) or d != 0:
            continue
        end = commands[k + 1][0] if k + 1 < len(commands) else len(events)
        words = [e[5] for e in events[i + 1:end] if e[1] == "DIOR" and e[2] == 0 and e[3] == 1 and e[4] == 0]
        say(f"  {byte_text(code, mask)} to device 0: {len(words)} data reads")
        if len(words) >= 256:
            model = "".join("_" + (chr(b) if 32 <= b < 127 else "?") for b in words[27:47]).rstrip("_ ")
            say(f"  model, low bytes of words 27-46 (each _ is a high byte not sampled): {model}")
            # An ATA string holds its first character in a word's high byte, so the low bytes are every second character.
            want = [c & mask for c in (MODEL or "").encode()[1::2]]
            found = found or [w & mask for w in words[27:27 + len(want)]] == want
    check(found, "IDENTIFY data from device 0: 256 words read" + (f", model starts \"{MODEL}\" (every second character)" if MODEL else "")
          + (f", {not_sampled(mask)} not compared" if MODEL and mask != 0xFF else ""))
    drq_block_checks(events, rate, mask)
    iordy_checks(data, names, rate)
    intrq_checks(data, names, rate, events)


def main():
    global IORDY_EXPECT, MODEL, SWAPS
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("part", choices=("idle", "reset", "blocks"))
    ap.add_argument("--file", help="check this capture instead of taking one")
    ap.add_argument("--ms", type=int, default=500, help="length of a reset or blocks capture (default 500 ms)")
    ap.add_argument("--wait", type=int, default=600, help="seconds to wait for the reset (default 600)")
    ap.add_argument("--out", default=OUT, help=f"folder for captures and reports (default {OUT})")
    ap.add_argument("--iordy", choices=("never", "reads"), help="check IORDY: never low, or low only on reads and "
                    "within tA and tB")
    ap.add_argument("--rate", help="sample rate, for example 50M, in place of the top rate: a longer capture for the same "
                    "number of samples (mode 0 strobes are 16 samples wide at 50 MHz)")
    ap.add_argument("--model", help="the model string that the drive's IDENTIFY data must start with (part reset)")
    ap.add_argument("--skip-stream", action="store_true", help="leave out the 1 s stream test of the USB link")
    la_capture.add_swap_option(ap)
    a = ap.parse_args()
    IORDY_EXPECT = a.iordy
    MODEL = a.model
    SWAPS = la_capture.swaps_from(ap, a)

    stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    say(f"la_check {a.part} {stamp}" + ("" if a.file else f" (channels: {' '.join(la_capture.channel_names(SWAPS))})"))
    path = a.file
    if not path:
        os.makedirs(a.out, exist_ok=True)
        path = f"{a.out}/{stamp}_{a.part}.sr"
        if not link_checks(stream=not a.skip_stream):
            return finish(path)
        rate = a.rate or "200M"
        if a.part == "idle":
            ok = capture(path, rate, 10, "none", 60)
        else:
            say(f"Armed: trigger on the first Command register write, {a.ms} ms at {rate}Hz. "
                + ("Start the disk test on the host now." if a.part == "blocks" else "Reset the host now."))
            ok = capture(path, rate, a.ms, "command", a.wait)
        if not ok:
            return finish(path)
    {"idle": idle_checks, "reset": reset_checks, "blocks": blocks_checks}[a.part](path)
    return finish(None if a.file else path)


def finish(path):
    failed = [w for ok, w in results if not ok]
    say(f"RESULT: {'PASS' if results and not failed else 'FAIL'} ({len(results) - len(failed)} of {len(results)} checks)")
    if path:    # a new capture; a --file check only prints
        report = os.path.splitext(path)[0] + ".txt"
        with open(report, "w") as fh:
            fh.write("\n".join(lines) + "\n")
        print(f"report: {report}")
    return 0 if results and not failed else 1


if __name__ == "__main__":
    sys.exit(main())
