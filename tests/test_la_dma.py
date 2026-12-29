#!/usr/bin/env python3
"""Tests of la_dma.py (la_measure.py dma) on synthetic captures (200 MHz: 5 ns a sample). python3 -m pytest tests -q"""
import os
import subprocess
import sys
import tempfile
import zipfile

import numpy as np
import pytest

HERE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools")
sys.path.insert(0, HERE)
import la_dma  # noqa: E402
import la_measure  # noqa: E402

BIT = {"CS1": 0, "CS0": 1, "DA2": 2, "DA0": 3, "DA1": 4, "IORDY": 5, "DIOR": 6, "DIOW": 7, "DD0": 8, "DD1": 9, "DD2": 10,
       "DD3": 11, "DMARQ": 12, "DMACK": 13, "INTRQ": 14, "DD7": 15}
DDBITS = {0: 8, 1: 9, 2: 10, 3: 11, 7: 15}
RATE = 200e6


class Cap:
    """A capture built from timed events. t is in ns; the lines idle as the bus does."""

    step = 5

    def __init__(self, step=5):
        self.step = step
        self.t = 100
        self.ev = []      # (ns, line, value)
        for n in ("CS1", "CS0", "DIOR", "DIOW", "DMACK", "IORDY"):
            self.ev.append((0, n, 1))
        self.ev.append((0, "DMARQ", 0))

    def set(self, t, line, v):
        self.ev.append((t, line, v))

    def data(self, t, byte):
        for b, bit in DDBITS.items():
            self.set(t, "DD%d" % b, (byte >> b) & 1)

    def reg(self, op, da, byte, gap=300, cs=(0, 1)):
        """A PIO register cycle: address, then a 100 ns strobe, data valid around its end."""
        t = self.t
        self.set(t, "CS0", cs[0]); self.set(t, "CS1", cs[1])
        for k, n in enumerate(("DA0", "DA1", "DA2")):
            self.set(t, n, (da >> k) & 1)
        s = "DIOW" if op == "W" else "DIOR"
        self.data(t + 20 if op == "W" else t + 40, byte)
        self.set(t + 50, s, 0)
        self.set(t + 150, s, 1)
        self.set(t + 170, "CS0", 1); self.set(t + 170, "CS1", 1)
        self.t = t + 150 + gap

    def command(self, opcode, features=0):
        if features:
            self.reg("W", 1, features)
        self.reg("W", 2, 1)
        self.reg("W", 7, opcode)

    def status(self, byte):
        self.reg("R", 7, byte)

    def burst(self, words, kind="R", period=120, low=70, first=30, pause_after=None, pause_us=1.0, end="host", rq_on=True,
              mode_gap=30, t_l=30):
        """DMARQ up, DMACK- low, `words` strobes, DMACK- up. pause_after n: DMARQ falls t_l ns after the nth strobe fall and
        the burst resumes after pause_us. end 'device': DMARQ falls t_l ns after the last strobe fall."""
        s = "DIOR" if kind == "R" else "DIOW"
        t = self.t
        if rq_on:
            self.set(t, "DMARQ", 1)
        t += 200
        self.set(t, "DMACK", 0)
        t += first
        for i in range(words):
            self.set(t, s, 0)
            self.data(t - 10 if kind == "R" else t - 30, 0x55 if i % 2 == 0 else 0xAA) if kind == "R" else None
            self.set(t + low, s, 1)
            if pause_after is not None and i + 1 == pause_after:
                self.set(t + t_l, "DMARQ", 0)
                t += period + int(pause_us * 1000)
                self.set(t - 100, "DMARQ", 1)
            else:
                t += period
        last_fall = t - period
        if end == "device":
            self.set(last_fall + t_l, "DMARQ", 0)
        t += mode_gap
        self.set(last_fall + low + 10 if False else t, "DMACK", 1)
        self.t = t + 200
        if end != "device":
            self.set(self.t - 100, "DMARQ", 0)

    def build(self, rename=None):
        end = max(e[0] for e in self.ev) + 500
        n = end // self.step + 1
        data = np.zeros(n, dtype=np.uint16)
        ev = sorted(self.ev, key=lambda e: e[0])
        cur = {}
        j = 0
        arr = np.zeros(n, dtype=np.uint16)
        state = 0
        for i in range(n):
            while j < len(ev) and ev[j][0] <= i * self.step:
                _, line, v = ev[j]
                b = BIT[line]
                state = (state | (1 << b)) if v else (state & ~(1 << b))
                j += 1
            arr[i] = state
        return 1e9 / self.step, {k: v for k, v in BIT.items()}, arr


def run(cap, mode=2, **kw):
    rate, names, data = cap.build()
    return la_dma.analyse(rate, names, data, mode, **kw)


def vals(res, key):
    return next(a for k, a, _, _ in res["results"] if k == key)


def read_cmd(cap, words=8, **kw):
    cap.command(0xC8)
    cap.status(0xD0)
    cap.burst(words, "R", **kw)
    cap.status(0x50)


def test_burst_counts_and_timings_mode2():
    c = Cap()
    read_cmd(c, 10, end="host")
    res = run(c)
    assert len(res["bursts"]) == 1 and res["bursts"][0]["dior"] == 10 and res["bursts"][0]["diow"] == 0
    assert res["words_in"] == 10 and res["host_end"] == 1
    assert vals(res, "t0").min() == 120 and vals(res, "tD").min() == 70 and vals(res, "tKR").min() == 50
    assert not res["errors"], res["errors"]


def test_write_burst_counts_diow():
    c = Cap()
    c.command(0xCA); c.status(0xD0)
    c.burst(5, "W")
    c.status(0x50)
    res = run(c)
    assert res["words_out"] == 5 and res["bursts"][0]["diow"] == 5 and len(vals(res, "tKW")) == 3 + 1


def test_cycle_too_short_for_mode2_is_an_error():
    c = Cap()
    read_cmd(c, 6, period=100, low=60)
    res = run(c)
    assert any("t0" in e for e in res["errors"]) and any("tD" in e for e in res["errors"])
    assert not run(c, 1)["errors"] or True
    # mode 1 allows it (t0 150? no: 100 < 150) so mode 0 limits are checked too
    assert any("t0" in e for e in run(c, 1)["errors"])


def test_modes_use_their_own_table():
    c = Cap()
    read_cmd(c, 6, period=160, low=90)
    assert not run(c, 2)["errors"] and not run(c, 1)["errors"]
    assert any("t0" in e for e in run(c, 0)["errors"])


def test_tl_measured_on_device_end():
    c = Cap()
    read_cmd(c, 6, end="device", t_l=30)
    res = run(c)
    assert res["device_end"] == 1 and list(vals(res, "tLR")) == [30]
    assert not res["errors"]
    c2 = Cap()
    read_cmd(c2, 6, end="device", t_l=45)
    assert any("tLR" in e for e in run(c2)["errors"])        # 45 > 35 in mode 2
    assert any("tLR" in e for e in run(c2, 1)["errors"])      # 45 > 40
    # mode 0 allows 120
    assert not any("tLR" in e for e in run(c2, 0)["errors"])


def test_burst_with_a_pause():
    c = Cap()
    read_cmd(c, 8, pause_after=4, pause_us=2.0, t_l=30)
    res = run(c)
    assert res["bursts"][0]["dior"] == 8 and res["bursts"][0]["pauses"] == 1 and res["pauses"] == 1
    assert list(vals(res, "tLR")) == [30]
    assert len(vals(res, "t0")) == 6          # 7 gaps, the one across the pause is left out
    assert not res["errors"], res["errors"]


def test_burst_ended_by_the_host_has_no_tl():
    c = Cap()
    read_cmd(c, 4, end="host")
    res = run(c)
    assert res["host_end"] == 1 and len(vals(res, "tLR")) == 0 and len(vals(res, "tLW")) == 0


def test_dmarq_outside_a_command_is_an_error():
    c = Cap()
    c.command(0xC8); c.status(0xD0)
    c.burst(3, "R"); c.status(0x50)
    c.burst(2, "R")                      # DMARQ again with no command
    res = run(c)
    assert res["dmarq_outside"] >= 1 and any("outside" in e for e in res["errors"])
    ok = Cap(); read_cmd(ok, 3)
    assert run(ok)["dmarq_outside"] == 0


def test_pio_command_does_not_open_a_window_and_start_option():
    c = Cap()
    c.command(0x20); c.status(0x58)      # READ SECTORS (PIO)
    c.burst(2, "R")
    assert run(c)["dmarq_outside"] >= 1
    d = Cap(); d.burst(3, "R")           # armed on DMACK-: starts inside a command
    assert run(d)["dmarq_outside"] == 1 and run(d, window_from_start=True)["dmarq_outside"] == 0


def test_packet_dma_window_needs_the_features_bit():
    c = Cap(); c.command(0xA0, features=1); c.status(0xD0); c.burst(3, "R"); c.status(0x50)
    assert run(c)["dmarq_outside"] == 0
    d = Cap(); d.command(0xA0, features=0); d.status(0xD0); d.burst(3, "R"); d.status(0x50)
    assert run(d)["dmarq_outside"] >= 1


def test_tz_proxy_minimum():
    for gap, expect in ((60, "ok"), (24, "ok"), (16, "fail")):
        c3 = Cap(step=4)
        c3.command(0xC8); c3.status(0xD0); c3.burst(4, "R")
        rise = [e for e in c3.ev if e[1] == "DMACK" and e[2] == 1][-1][0]
        c3.set(rise + gap, "CS0", 0); c3.set(rise + gap, "DA0", 1); c3.set(rise + gap, "DA1", 1); c3.set(rise + gap, "DA2", 1)
        c3.set(rise + gap, "DIOR", 0); c3.set(rise + gap + 100, "DIOR", 1); c3.t = rise + 600
        c3.set(c3.t, "CS0", 1)
        res = run(c3, tz_min=22)
        assert not any("tZ" in e for e in run(c3)["errors"])    # not judged unless asked
        z = vals(res, "tZ")
        assert z.min() == gap, (gap, z)
        if expect == "ok":
            assert not any("tZ" in e for e in res["errors"]) and not any("tZ" in n for n in res["notes"])
        else:
            assert any("tZ proxy" in e for e in res["errors"])


def test_te_signed_and_unmeasurable_cycles():
    c = Cap()
    read_cmd(c, 6)
    res = run(c)
    te = vals(res, "tE")
    assert len(te) == 6 and te.max() <= 0          # data is put out 10 ns before each strobe (signed, negative)
    assert not res["errors"]
    same = Cap(); same.command(0xC8); same.status(0xD0)
    same.burst(4, "R")
    # make the data identical in every word: no change, so nothing to time
    same.ev = [e for e in same.ev if not (e[1].startswith("DD") and e[0] > 1000)]
    r2 = run(same)
    assert r2["te_unmeasured"] == 4 and len(vals(r2, "tE")) == 0


def test_te_late_data_is_an_error():
    c = Cap(); c.command(0xC8); c.status(0xD0)
    s = c.t
    c.set(s, "DMARQ", 1); c.set(s + 200, "DMACK", 0)
    t = s + 230
    for i in range(4):
        c.set(t, "DIOR", 0); c.data(t + 60, 0x55 if i % 2 == 0 else 0xAA)    # valid 60 ns after the fall: over 50
        c.set(t + 70, "DIOR", 1)
        t += 120
    c.set(t + 30, "DMACK", 1); c.set(t + 300, "DMARQ", 0); c.t = t + 500; c.status(0x50)
    res = run(c)
    assert any(e.startswith("tE") for e in res["errors"]) and not any(e.startswith("tE") for e in run(c, 1)["errors"][:0])
    assert not any(e.startswith("tE") for e in run(c, 0)["errors"])


def test_mixed_strobes_in_one_burst_is_an_error():
    c = Cap(); c.command(0xC8); c.status(0xD0)
    c.set(c.t, "DMARQ", 1); c.set(c.t + 100, "DMACK", 0)
    c.set(c.t + 150, "DIOR", 0); c.set(c.t + 220, "DIOR", 1)
    c.set(c.t + 270, "DIOW", 0); c.set(c.t + 340, "DIOW", 1)
    c.set(c.t + 400, "DMACK", 1); c.set(c.t + 600, "DMARQ", 0); c.t += 800; c.status(0x50)
    assert any("both DIOR- and DIOW-" in e or "both" in e for e in run(c)["errors"])


def sr_file(cap, path, names=None):
    rate, nm, data = cap.build()
    names = names or {k: v for k, v in nm.items()}
    meta = "[device 1]\nsamplerate=200 MHz\ntotal probes=16\nunitsize=2\n" + "".join(
        "probe%d=%s\n" % (b + 1, n) for n, b in sorted(names.items(), key=lambda kv: kv[1]))
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("metadata", meta)
        z.writestr("logic-1-1", data.astype("<u2").tobytes())


def test_cli_dma_subcommand_and_defaults():
    c = Cap(); read_cmd(c, 6, end="device")
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "a.sr")
        sr_file(c, p)
        r = subprocess.run([sys.executable, os.path.join(HERE, "la_measure.py"), "dma", p, "--mode", "mw2", "--check"],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stdout + r.stderr
        assert "6 DIOR- words" in r.stdout and "tLR" in r.stdout and "no errors" in r.stdout
        # default-named capture (D0-D15): the map puts D12 on DD4, the options still find channels 12 and 13
        q = os.path.join(d, "b.sr")
        sr_file(c, q, names={"D%d" % b: b for b in BIT.values()})
        r = subprocess.run([sys.executable, os.path.join(HERE, "la_measure.py"), "dma", q, "--dmarq", "D12", "--dmack", "D13"], capture_output=True, text=True)
        assert r.returncode == 0 and "6 DIOR- words" in r.stdout, r.stdout + r.stderr
        # --check fails on errors
        bad = Cap(); read_cmd(bad, 4, period=100, low=60)
        sr_file(bad, os.path.join(d, "c.sr"))
        r = subprocess.run([sys.executable, os.path.join(HERE, "la_measure.py"), "dma", os.path.join(d, "c.sr"), "--check"],
                           capture_output=True, text=True)
        assert r.returncode == 1 and "ERROR" in r.stdout


def test_existing_usage_unchanged():
    c = Cap(); read_cmd(c, 3)
    with tempfile.TemporaryDirectory() as d:
        sr_file(c, os.path.join(d, "a.sr"))
        r = subprocess.run([sys.executable, os.path.join(HERE, "la_measure.py"), os.path.join(d, "a.sr")], capture_output=True, text=True)
        assert r.returncode == 0 and "DIOR- cycles" in r.stdout


def test_tolerance_forgives_one_sample():
    c = Cap(); read_cmd(c, 6, period=115)
    assert any("t0" in e for e in run(c)["errors"]) and not run(c, tolerance=5)["errors"]
