"""Tests of la_udma.py on synthetic Ultra DMA data-in bursts (pytest tests)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))

import la_udma  # noqa: E402
from la_measure import load_sr  # noqa: E402
from test_la_dma import Cap, sr_file  # noqa: E402


def ubursts(c, words, period=60, dvs=40, end="device", pause_at=None, rfs=0, strobe_end=1, stop_first_ns=60):
    """One data-in burst: DMARQ, DMACK-, STOP and HDMARDY- low, `words` DSTROBE edges each `period` ns apart with the data changing
    `dvs` ns before the edge; then a device end (DMARQ falls, STOP rises) or a host end (STOP rises, DMARQ falls)."""
    t = c.t
    c.set(t, "DMARQ", 1)
    c.set(t + 100, "DMACK", 0)
    c.set(t + 100, "DIOW", 1)
    c.set(t + 140, "DIOW", 0)        # STOP negated
    c.set(t + 140, "DIOR", 0)        # HDMARDY- asserted
    e = t + 140 + stop_first_ns
    lvl = 1
    for i in range(words):
        c.data(e - dvs, (i * 37 + 1) & 0xFF)
        lvl ^= 1
        c.set(e, "IORDY", lvl)
        if pause_at == i:
            c.set(e - rfs - 1, "DIOR", 1)
            e += 400
            c.set(e - 200, "DIOR", 0)
        e += period
    last = e - period
    if end == "device":
        c.set(last + 100, "DMARQ", 0)
        c.set(last + 150, "DIOW", 1)
    else:
        c.set(last + 100, "DIOR", 1)
        c.set(last + 220, "DIOW", 1)
        c.set(last + 260, "DMARQ", 0)
    if lvl == 0 and strobe_end:
        c.set(last + 280, "IORDY", 1)    # the DSTROBE return, after STOP
    c.set(last + 300, "DMACK", 1)
    c.set(last + 300, "DIOR", 1)
    c.t = last + 600


def run(tmp_path, mode=2, words=(16, 9), **kw):
    c = Cap()
    for n in words:
        ubursts(c, n, **kw)
    p = str(tmp_path / "u.sr")
    sr_file(c, p, names={"CS1": 0, "CS0": 1, "DA2": 2, "DA0": 3, "DA1": 4, "IORDY": 5, "DIOR": 6, "DIOW": 7, "DD0": 8, "DD1": 9,
                         "DD2": 10, "DD3": 11, "DMARQ": 12, "DMACK": 13, "INTRQ": 14, "DD7": 15})
    rate, names, data = load_sr(p)
    return la_udma.analyse(rate, names, data, mode)


def test_a_clean_udma2_capture_has_no_errors(tmp_path):
    res = run(tmp_path)
    assert res["errors"] == [] and res["words"] == 25 and len(res["bursts"]) == 2
    assert res["m"]["tCYC"][0].min() == 60 and res["m"]["tDVS"][0].min() == 40 and len(res["m"]["tSS"][0]) == 2


def test_short_setup_and_a_strobe_left_low_are_errors(tmp_path):
    res = run(tmp_path, dvs=25)
    assert any(e.startswith("tDVS 25.0") for e in res["errors"])
    res = run(tmp_path, strobe_end=0)
    assert any("DSTROBE low" in e for e in res["errors"])


def test_fast_strobes_and_a_slow_first_strobe(tmp_path):
    res = run(tmp_path, period=50, dvs=30, mode=2)
    assert any(e.startswith("tCYC 50.0") for e in res["errors"])
    res = run(tmp_path, stop_first_ns=200, mode=2)
    assert any(e.startswith("tFS 200.0") for e in res["errors"])


def test_host_end_is_timed_as_tli(tmp_path):
    res = run(tmp_path, end="host")
    assert [b[3] for b in res["bursts"]] == ["host", "host"] and res["m"]["tLI"][0].tolist() == [40.0, 40.0]


def test_a_host_pause_is_left_out_of_the_cycle_and_timed_as_trfs(tmp_path):
    res = run(tmp_path, pause_at=4, rfs=20)
    assert res["errors"] == [] and len(res["m"]["tRFS"][0]) == 2 and res["m"]["tRFS"][0].max() <= 25
    assert res["m"]["tCYC"][0].max() == 60


def test_the_dstrobe_return_after_stop_is_not_a_word(tmp_path):
    res = run(tmp_path, words=(9, 7), end="host")
    assert res["errors"] == [] and res["words"] == 16


def obursts(c, words, period=60, ds=20, dh=30, end="device", rp=210, ret=True, rdy_late=None):
    """One data-out burst: DMARQ, DMACK-, STOP negated, DDMARDY- asserted by the device, `words` HSTROBE (DIOR-) edges each `period`
    ns apart, the data changing `ds` ns before each edge (and so `period - ds` after the edge before); then a device end (DDMARDY-
    negated, DMARQ `rp` ns later, STOP) or a host end (STOP, then DMARQ and DDMARDY- negated); HSTROBE returns high if low."""
    t = c.t
    c.set(t, "DMARQ", 1)
    c.set(t + 100, "DMACK", 0)
    c.set(t + 100, "DIOW", 1)
    c.set(t + 140, "DIOW", 0)        # STOP negated
    rdy = t + 175 if rdy_late is None else t + 140 + rdy_late
    c.set(rdy, "IORDY", 0)           # DDMARDY- asserted
    e = max(t + 300, rdy + 60)       # the host strobes only once it sees DDMARDY-
    lvl = 1
    for i in range(words):
        c.data(e - ds, (i * 37 + 1) & 0xFF)
        lvl ^= 1
        c.set(e, "DIOR", lvl)
        e += period
    last = e - period
    if end == "device":
        c.set(last + 20, "IORDY", 1)
        c.set(last + 20 + rp, "DMARQ", 0)
        c.set(last + 20 + rp + 40, "DIOW", 1)
        tail = last + 20 + rp + 60
    else:
        c.set(last + 100, "DIOW", 1)
        c.set(last + 130, "DMARQ", 0)
        c.set(last + 135, "IORDY", 1)
        tail = last + 160
    if lvl == 0 and ret:
        c.set(tail, "DIOR", 1)       # HSTROBE's return, no data
    c.set(tail + 100, "DMACK", 1)
    c.t = tail + 400


def run_out(tmp_path, mode=2, words=(16, 9), inb=0, **kw):
    c = Cap()
    for n in words:
        obursts(c, n, **kw)
    for _ in range(inb):
        ubursts(c, 2)
    p = str(tmp_path / "o.sr")
    sr_file(c, p, names={"CS1": 0, "CS0": 1, "DA2": 2, "DA0": 3, "DA1": 4, "IORDY": 5, "DIOR": 6, "DIOW": 7, "DD0": 8, "DD1": 9,
                         "DD2": 10, "DD3": 11, "DMARQ": 12, "DMACK": 13, "INTRQ": 14, "DD7": 15})
    rate, names, data = load_sr(p)
    return la_udma.analyse_out(rate, names, data, mode), la_udma.analyse(rate, names, data, mode)


def test_a_clean_data_out_capture(tmp_path):
    out, inn = run_out(tmp_path, inb=2)
    assert out["errors"] == [] and out["words"] == 25 and [b[3] for b in out["bursts"]] == ["device", "device"]
    assert out["m"]["tDS"][0].min() == 20 and out["m"]["tDH"][0].min() == 40 and out["m"]["tRP"][0].tolist() == [210.0, 210.0]
    assert out["m"]["tLI"][0].tolist() == [35.0, 35.0] and out["m"]["tCYC"][0].min() == 60
    # the two 2-word data-in bursts are analyse's, and the data-out ones are not
    assert inn["errors"] == [] and inn["words"] == 4 and len(inn["bursts"]) == 2


def test_data_out_short_hold_and_short_trp_are_errors(tmp_path):
    # the data changes on each edge: at 5 ns a sample, the change is in the edge's own sample (setup 0) or the next (hold 5)
    out, _ = run_out(tmp_path, ds=60)
    assert any(e.startswith("tDH ") or e.startswith("tDS 0.0") for e in out["errors"])
    out, _ = run_out(tmp_path, rp=90)
    assert any(e.startswith("tRP 90.0") for e in out["errors"])
    out, _ = run_out(tmp_path, rdy_late=200)
    assert any(e.startswith("tLI 200.0") for e in out["errors"])


def test_data_out_host_end_and_the_return_edge(tmp_path):
    out, _ = run_out(tmp_path, end="host")
    assert out["errors"] == [] and [b[3] for b in out["bursts"]] == ["host", "host"] and out["words"] == 25
    assert out["m"]["tSS"][0].tolist() == [100.0, 100.0] and max(out["m"]["tLI"][0]) == 35.0
