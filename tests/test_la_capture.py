"""Tests of la_capture.py against a stand-in sigrok-cli (fake_sigrok_cli.py): no analyser is needed."""
import json
import os
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(os.path.dirname(HERE), "tools")
sys.path.insert(0, TOOLS)
import la_capture  # noqa: E402


@pytest.fixture
def cli(tmp_path):
    def go(*args, fake="good", **env):
        e = dict(os.environ, SIGROK_CLI=os.path.join(HERE, "fake_sigrok_cli.py"), FAKE=fake, FAKE_LOG=str(tmp_path / "log"), LA_SWAPS="")
        e.update(env)
        p = subprocess.run([sys.executable, os.path.join(TOOLS, "la_capture.py"), *args], capture_output=True, text=True, env=e, cwd=tmp_path)
        log = tmp_path / "log"
        return p, [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []
    return go


def test_a_good_capture_and_its_json(cli, tmp_path):
    p, runs = cli("take", "--out", "a.sr", "--samples", "3000", "--json")
    r = json.loads(p.stdout)
    assert p.returncode == 0 and r["ok"] and r["got"] == r["wanted"] == 3000 and r["channels"][14] == "DD6"
    assert "-t" not in runs[0] and len(runs) == 1 and (tmp_path / "a.sr").exists()


def test_trigger_preset_swap_and_ms(cli):
    p, runs = cli("take", "--out", "a.sr", "--ms", "0.1", "--trigger", "dma", "--swap", "12=DMARQ,13=DMACK", "--swap", "14=INTRQ")
    a = runs[0]
    assert p.returncode == 0 and a[a.index("-t") + 1] == "DMACK=f" and a[a.index("--samples") + 1] == "20000"
    assert "D12=DMARQ,D13=DMACK,D14=INTRQ,D15=DD7" in a[a.index("-C") + 1]


def test_swaps_from_the_environment(cli):
    p, runs = cli("take", "--out", "a.sr", "--samples", "10", LA_SWAPS="14=INTRQ")
    assert p.returncode == 0 and "D14=INTRQ" in runs[0][runs[0].index("-C") + 1]


def test_bad_arguments_exit_2_before_anything_runs(cli, tmp_path):
    (tmp_path / "old.sr").write_bytes(b"x")
    for args in (["--out", "old.sr"], ["--out", "a.sr", "--trigger", "dma"], ["--out", "a.sr", "--swap", "14"],
                 ["--out", "a.sr", "--swap", "14=DD5"], ["--out", "a.sr", "--rate", "fast"]):
        p, runs = cli("take", *args)
        assert p.returncode == 2 and not runs, (args, p.stderr)
    assert (tmp_path / "old.sr").read_bytes() == b"x"


def test_no_data_on_the_first_start_is_tried_again(cli):
    p, runs = cli("take", "--out", "a.sr", "--samples", "3000", fake="first")
    assert p.returncode == 0 and len(runs) == 2 and "second start" in p.stdout


@pytest.mark.parametrize("fake, code, starts", [("nodata", 5, 2), ("short", 5, 1), ("absent", 3, 1)])
def test_failures_are_not_hidden(cli, fake, code, starts):
    p, runs = cli("take", "--out", "a.sr", "--samples", "3000", fake=fake)
    assert p.returncode == code and len(runs) == starts and "FAILED" in p.stdout


def test_a_trigger_that_never_fires(cli):
    p, _ = cli("take", "--out", "a.sr", "--samples", "3000", "--trigger", "command", "--timeout", "1", fake="never")
    assert p.returncode == 4 and "never fired" in p.stdout


def test_no_sigrok_cli(cli):
    p, _ = cli("take", "--out", "a.sr", "--samples", "10", SIGROK_CLI="/nonexistent/sigrok-cli")
    assert p.returncode == 3


def test_info(cli):
    p, _ = cli("info", "--json")
    assert p.returncode == 0 and json.loads(p.stdout)["usb3"] is True
    p, _ = cli("info", "--json", fake="usb2")
    assert p.returncode == 0 and json.loads(p.stdout)["usb3"] is False
    p, _ = cli("info", fake="absent")
    assert p.returncode == 3


def test_swap_errors():
    with pytest.raises(ValueError):
        la_capture.parse_swaps(["16=INTRQ"])
    assert la_capture.parse_swaps([]) == {} and la_capture.parse_swaps(["D14=intrq"]) == {14: "INTRQ"}


def test_la_check_idle_end_to_end(cli, tmp_path):
    e = dict(os.environ, SIGROK_CLI=os.path.join(HERE, "fake_sigrok_cli.py"), FAKE_LOG=str(tmp_path / "log"), LA_SWAPS="")
    p = subprocess.run([sys.executable, os.path.join(TOOLS, "la_check.py"), "idle", "--skip-stream"], capture_output=True, text=True, env=e,
                       cwd=tmp_path)
    assert p.returncode == 0 and "RESULT: PASS" in p.stdout, p.stdout + p.stderr
    assert "0123abcd" not in p.stdout    # reports get shared: no serial number in them
    assert len(list((tmp_path / "captures").glob("*_idle.txt"))) == 1
