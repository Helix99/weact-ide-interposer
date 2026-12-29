"""The example captures (real hardware) give the results that examples/README.md states."""
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def tool(name, *args):
    p = subprocess.run([sys.executable, os.path.join(ROOT, "tools", name), *args], capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr


def ex(name):
    return os.path.join(ROOT, "examples", name)


def test_idle():
    rc, out = tool("la_check.py", "idle", "--file", ex("idle.sr"))
    assert rc == 0 and "always high: CS1 IORDY DIOR DIOW" in out


def test_reset_identify():
    rc, out = tool("la_check.py", "reset", "--file", ex("reset-identify.sr"), "--model", "IDEPCB")
    assert rc == 0 and "ECh IDENTIFY DEVICE (dev 0)" in out and "DRQ blocks: 2 checked" in out, out
    rc, out = tool("la_check.py", "reset", "--file", ex("reset-identify.sr"), "--model", "OTHER")
    assert rc == 1


def test_pio_timing():
    rc, out = tool("la_measure.py", ex("reset-identify.sr"), "--mode", "0")
    assert rc == 0 and "DIOR- cycles: 781" in out and ": 0 outside" in out


def test_timeline(tmp_path):
    f = shutil.copy(ex("reset-identify.sr"), tmp_path)
    rc, _ = tool("la_driver.py", "--file", f)
    text = (tmp_path / "reset-identify_timeline.txt").read_text()
    assert rc == 0 and "W Stat/Cmd     ECh" in text


def test_mwdma2():
    rc, out = tool("la_measure.py", "dma", ex("mwdma2-read.sr"), "--window-from-start", "--check")
    assert rc == 1 and "t0: 8269 of 160170" in out        # 120 ns cycles that read 115: sampling, not a fault
    rc, out = tool("la_measure.py", "dma", ex("mwdma2-read.sr"), "--window-from-start", "--check", "--tolerance", "5")
    assert rc == 0 and "162752 DIOR- words" in out, out


def test_udma2():
    rc, out = tool("la_udma.py", ex("udma2-read.sr"), "--check")
    assert rc == 0 and "data-in" in out and "(words) 49152" in out, out
    rc, out = tool("la_udma.py", ex("udma2-write.sr"), "--check")
    assert rc == 0 and "data-out" in out and "(words) 28672" in out, out


def test_a_capture_without_the_dma_swap_is_refused():
    assert tool("la_measure.py", "dma", ex("reset-identify.sr"))[0] == 1
    assert tool("la_udma.py", ex("reset-identify.sr"))[0] == 1


def test_edges():
    rc, out = tool("la_edges.py", ex("udma2-read.sr"), "--only", "DMARQ,DMACK", "--max", "4")
    assert rc == 0 and "changes" in out, out
