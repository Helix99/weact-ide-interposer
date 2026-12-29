#!/usr/bin/env python3
"""Tests for la_blocks.block_checks on hand-made event lists (200 MHz: 200 samples a microsecond)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
from la_blocks import block_checks  # noqa: E402

R = 200e6
fails = []


class Bus:
    def __init__(self):
        self.t, self.ev = 1000, []

    def acc(self, strobe, cs0, cs1, da, byte, gap=120):
        self.ev.append((self.t, strobe, cs0, cs1, da, byte))
        self.t += gap  # 0.6 us a cycle

    def w(self, da, b): self.acc("DIOW", 0, 1, da, b)
    def st(self, b, gap=120): self.acc("DIOR", 0, 1, 7, b, gap)
    def alt(self, b): self.acc("DIOR", 1, 0, 6, b)
    def rd(self, n): [self.acc("DIOR", 0, 1, 0, i & 0xFF) for i in range(n)]
    def wr(self, n): [self.acc("DIOW", 0, 1, 0, i & 0xFF) for i in range(n)]
    def wait(self, us): self.t += int(us * 200)
    def cmd(self, code, count=1, dev=0xE0):
        self.w(2, count); self.w(6, dev); self.w(7, code)


def case(name, bus, want_problem, contains=""):
    p, n = block_checks(bus.ev, R)
    ok = bool(p) == want_problem and (not contains or any(contains in x for x in p))
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f": problems {p}, notes {n}"))
    if not ok:
        fails.append(name)


def good_read(sectors, bsy=0xD0, late_drq=True):
    b = Bus(); b.cmd(0x20, sectors)
    for k in range(sectors):
        b.wait(20); b.st(0x58); b.rd(256); b.alt(bsy)
    b.wait(20); b.st(0x50)
    return b


case("read 3 sectors, BSY after each block", good_read(3), False)
case("read: DRQ still set right after the last word", good_read(2, bsy=0x58), True, "DRQ still set")
b = Bus(); b.cmd(0x20, 2); b.wait(20); b.st(0x58); b.rd(256); b.wait(30); b.st(0x58); b.rd(256); b.st(0x50)
case("read: the next block's DRQ 30 us later is fine", b, False)
b = Bus(); b.cmd(0x20, 1); b.wait(20); b.st(0x58); b.rd(100); b.st(0xD0); b.rd(156); b.st(0x50)
case("read: BSY in the middle of a block", b, True, "a block in progress")
b = Bus(); b.cmd(0x20, 1); b.wait(20); b.st(0x58); b.rd(255); b.st(0x50); b.wait(20); b.cmd(0xE5)
case("read: one word short, no ERR", b, True, "255 words moved")
b = Bus(); b.cmd(0x20, 2); b.wait(20); b.st(0x58); b.rd(256); b.st(0x80); b.wait(20); b.st(0x51); b.cmd(0xE5)
case("read: ends early with ERR is not a fault", b, False)
b = Bus(); b.cmd(0x20, 1); b.wait(20); b.st(0x58); b.rd(257); b.st(0x50); b.cmd(0xE5)
case("read: one word too many", b, True, "257 words")
b = Bus(); b.cmd(0xC6, 8); b.st(0x50); b.cmd(0xC4, 20)
for n in (8, 8, 4):
    b.wait(20); b.st(0x58); b.rd(n * 256); b.alt(0xD0)
b.wait(20); b.st(0x50); b.cmd(0xE5)
case("READ MULTIPLE 20 with multiple 8: blocks 8, 8, 4", b, False)
b = Bus(); b.cmd(0xC6, 8); b.st(0x50); b.cmd(0xC4, 20); b.wait(20); b.st(0x58); b.rd(2048); b.st(0x58); b.rd(10); b.st(0x58)
case("READ MULTIPLE: DRQ right after a block of 8", b, True, "DRQ still set")
b = Bus(); b.cmd(0xEC); b.wait(20); b.st(0x58); b.rd(256); b.alt(0xD0); b.wait(20); b.st(0x50)
case("IDENTIFY", b, False)
b = Bus(); b.cmd(0x30, 2); b.st(0x58); b.wr(256); b.alt(0xD0); b.wait(500); b.st(0x58); b.wr(256); b.alt(0xD0); b.wait(500); b.st(0x50); b.cmd(0xE5)
case("WRITE SECTORS 2", b, False)
b = Bus(); b.cmd(0x30, 1); b.st(0x58); b.wr(256); b.alt(0x58); b.st(0x50)
case("WRITE: DRQ still set after the last word", b, True, "DRQ still set")
b = Bus(); b.cmd(0xA0, 0); b.st(0x58); b.wr(6); b.alt(0xD0); b.wait(30); b.st(0x58)
b.acc("DIOR", 0, 1, 4, 0x00); b.acc("DIOR", 0, 1, 5, 0x08); b.rd(1024); b.alt(0xD0); b.wait(30); b.st(0x50)
case("PACKET: 6 words, then a 2048-byte data-in block", b, False)
b = Bus(); b.cmd(0xA0, 0); b.st(0x58); b.wr(6); b.alt(0x58)
case("PACKET: DRQ still set after the 6th word", b, True, "DRQ still set")
b = Bus(); b.cmd(0xA0, 0); b.st(0x58); b.wr(6); b.alt(0xD0); b.wait(30); b.st(0x58)
b.acc("DIOR", 0, 1, 4, 0x00); b.acc("DIOR", 0, 1, 5, 0x08); b.rd(1024); b.alt(0x58)
case("PACKET: DRQ still set after the data block", b, True, "DRQ still set")
b = Bus(); b.cmd(0x20, 2); b.wait(20); b.st(0x58); b.rd(100); b.w(6, 0xF0); b.st(0x00); b.rd(5); b.w(6, 0xE0); b.rd(156); b.alt(0xD0); b.wait(20)
b.st(0x58); b.rd(256); b.st(0x50)
case("device 1 accesses in between are ignored", b, False)
b = Bus(); b.cmd(0x20, 2); b.wait(20); b.st(0x58); b.rd(100); b.acc("DIOW", 1, 0, 6, 0x04); b.acc("DIOW", 1, 0, 6, 0x00); b.wait(3000); b.cmd(0xE5)
case("SRST in the middle ends the command without a fault", b, False)
b = good_read(4); b.ev = b.ev[:600]
case("capture ends mid-command: a note, not a fault", b, False)

b = Bus(); b.cmd(0x20, 1); b.wait(20); b.st(0x58); b.rd(100); b.st(0x50); b.rd(156); b.st(0x50)
case("read: DRQ clear in the middle of a block", b, True, "a block in progress")
b = Bus(); b.cmd(0x20, 2); b.wait(20); b.st(0x58); b.rd(256); b.alt(0xD0); b.st(0x58); b.rd(256); b.alt(0xD0); b.st(0x50)
p, n = block_checks(b.ev, R)
ok = not p and any("shortest 1.2 us" in x for x in n)
print(("ok   " if ok else "FAIL ") + "BSY seen, then the next block's DRQ 1.2 us after the end: fine, and reported" + ("" if ok else f": {p} {n}"))
if not ok:
    fails.append("bsy then drq")

# la_check's IORDY checks on synthetic channels (200 MHz, 5 ns a sample). DIOR- is bit 6, IORDY bit 5 (the interposer map).
import numpy as np  # noqa: E402
import la_check  # noqa: E402


def iordy_case(label, expect, strobes, lows, want_pass):
    data = np.full(20000, (1 << 6) | (1 << 5), dtype=np.uint16)
    for f0, f1 in strobes:
        data[f0:f1] &= ~np.uint16(1 << 6)
    for i0, i1 in lows:
        data[i0:i1] &= ~np.uint16(1 << 5)
    la_check.results.clear()
    la_check.IORDY_EXPECT = expect
    la_check.iordy_checks(data, {"DIOR": 6, "IORDY": 5}, 200e6)
    passed = all(ok for ok, _ in la_check.results)
    ok = passed == want_pass
    print(("ok   " if ok else "FAIL ") + "IORDY: " + label)
    if not ok:
        fails.append("iordy " + label + ": " + str(la_check.results))


reads = [(1000 + 60 * k, 1000 + 60 * k + 40) for k in range(10)]          # 200 ns strobes every 300 ns
good = [(f0 + 6, f0 + 22) for f0, _ in reads]                             # low 30 ns after DIOR- falls, for 80 ns
iordy_case("never, and never low: pass", "never", reads, [], True)
iordy_case("never, but low once: fail", "never", reads, good[:1], False)
iordy_case("reads, 30 ns then 80 ns low on every read: pass", "reads", reads, good, True)
iordy_case("reads, falls 45 ns after DIOR-: fail (tA)", "reads", reads, [(f0 + 9, f0 + 25) for f0, _ in reads], False)
iordy_case("reads, low 1300 ns: fail (tB)", "reads", [(1000, 1400)], [(1006, 1266)], False)
iordy_case("reads, low between strobes: fail", "reads", reads, good + [(1045, 1050)], False)
la_check.results.clear()

# INTRQ on channel 14 (DD6 not sampled). Synthetic 200 MHz capture: bits as the interposer map, DD7..DD0 on 15..8, INTRQ on 14.
NAMES = {"CS1": 0, "CS0": 1, "DA2": 2, "DA0": 3, "DA1": 4, "IORDY": 5, "DIOR": 6, "DIOW": 7, "DD0": 8, "DD1": 9, "DD2": 10, "DD3": 11,
         "DD4": 12, "DD5": 13, "INTRQ": 14, "DD7": 15}


def intrq_case(label, fall_after_read, read_status, want_pass):
    idle = (1 << 0) | (1 << 5) | (1 << 6) | (1 << 7)          # CS1- high, IORDY high, strobes high, CS0- low, DA 0
    data = np.full(4000, idle, dtype=np.uint16)
    data[1000:3000] |= 1 << 14                                  # INTRQ high from sample 1000
    if read_status:                                              # Status read: CS0- 0, CS1- 1, DA 7, DIOR- low 1500-1540, byte 50h
        data[1490:1560] |= (1 << 2) | (1 << 3) | (1 << 4) | ((0x50 & ~0x40) << 8)
        data[1500:1540] &= ~np.uint16(1 << 6)
    data[1500 + fall_after_read:] &= ~np.uint16(1 << 14)       # INTRQ falls this many samples after the read starts
    events = la_check.decode_events(data, NAMES)
    la_check.results.clear()
    la_check.intrq_checks(data, NAMES, 200e6, events)
    passed = bool(la_check.results) and all(ok for ok, _ in la_check.results)
    ok = passed == want_pass
    print(("ok   " if ok else "FAIL ") + "INTRQ: " + label)
    if not ok:
        fails.append("intrq " + label + ": " + str(la_check.results))


intrq_case("falls 300 ns after a Status read: pass", 60, True, True)
intrq_case("falls with no access before it: fail", 60, False, False)
intrq_case("falls 3 us after the read: fail", 600, True, False)
assert la_check.dd_mask(NAMES) == 0xBF and la_check.byte_text(0x10, 0xBF) == "10h?"
la_check.results.clear()

def test_all_cases():
    """pytest entry: every case above ran at import time."""
    assert not fails, fails


if __name__ == "__main__":
    print("PASS" if not fails else f"FAIL: {len(fails)}")
    sys.exit(1 if fails else 0)
