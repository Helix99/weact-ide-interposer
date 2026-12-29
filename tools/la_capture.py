#!/usr/bin/env python3
"""Take a capture with the WeAct Logic Analyzer V2 and make sure that it really holds what was asked for.

  la_capture.py info                                      the analyser, its USB link and its top sample rate
  la_capture.py take --out x.sr --ms 20                   20 ms at 200 MHz, now
  la_capture.py take --out x.sr --ms 50 --trigger command start at the next write to the ATA Command register

It wraps sigrok-cli because sigrok-cli exits 0 when the USB link drops, when the analyser sends nothing, and when a capture
is short. This program counts the samples, retries the one start that is known to fail, and never waits for ever.

--trigger takes a preset (none, write, command, data-read, data-write, dma) or a raw sigrok condition such as DIOR=f,CS0=0.
--swap 14=INTRQ says that an interposer channel was rewired through J2 (docs/GUIDE.md section 5). It can be repeated, and
LA_SWAPS="12=DMARQ,13=DMACK,14=INTRQ" in the environment sets the default for every tool here.
--json prints one JSON object on standard output in place of text.

sigrok-cli is found in this order: SIGROK_CLI, vendor/install/bin/ (scripts/build_sigrok_cli.sh puts it there), PATH.

Exit status: 0 the capture is complete; 2 bad arguments; 3 sigrok-cli or the analyser was not found; 4 the trigger never
fired; 5 no data, or fewer samples than asked for (the USB link dropped).
"""
import argparse
import dataclasses
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile

DRIVER = "wch-ch32h417-libusb"
THRESHOLD = "1.5-1.5"      # volts at the analyser's pins: the "3.3 V input level", right for the interposer's buffers

# What each channel carries on an interposer built as drawn.
BASE_CHANNELS = ("CS1", "CS0", "DA2", "DA0", "DA1", "IORDY", "DIOR", "DIOW",
                 "DD0", "DD1", "DD2", "DD3", "DD4", "DD5", "DD6", "DD7")

TRIGGERS = {
    "none": "",
    "write": "DIOW=f",
    "command": "DIOW=f,CS0=0,CS1=1,DA2=1,DA1=1,DA0=1",
    "data-read": "DIOR=f,CS0=0,CS1=1,DA2=0,DA1=0,DA0=0",
    "data-write": "DIOW=f,CS0=0,CS1=1,DA2=0,DA1=0,DA0=0",
    "dma": "DMACK=f",      # needs DMACK- swapped in
}

OK, NOT_FOUND, NO_TRIGGER, NO_DATA = 0, 3, 4, 5


@dataclasses.dataclass
class Capture:
    ok: bool
    code: int
    message: str
    path: str = ""
    wanted: int = 0
    got: int = 0
    retried: bool = False


def parse_swaps(items):
    """["12=DMARQ,13=DMACK", "14=INTRQ"] -> {12: "DMARQ", ...}. Raises ValueError."""
    swaps = {}
    for part in ",".join(items or []).split(","):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"D?(\d+)=([A-Za-z][A-Za-z0-9_]*)", part)
        if not m or int(m.group(1)) > 15:
            raise ValueError(f"bad swap {part!r}: write it as CHANNEL=NAME, for example 14=INTRQ")
        swaps[int(m.group(1))] = m.group(2).upper()
    names = channel_names(swaps)
    if len(set(names)) != 16:
        raise ValueError("two channels would have the same name: " + " ".join(names))
    return swaps


def default_swaps():
    return parse_swaps([os.environ.get("LA_SWAPS", "")])


def channel_names(swaps=None):
    return [(swaps or {}).get(i, name) for i, name in enumerate(BASE_CHANNELS)]


def channel_string(swaps=None):
    return ",".join(f"D{i}={name}" for i, name in enumerate(channel_names(swaps)))


def add_swap_option(ap):
    ap.add_argument("--swap", action="append", metavar="CH=NAME",
                    help="an interposer channel rewired through J2, for example 14=INTRQ; repeatable (default: LA_SWAPS)")


def swaps_from(ap, args):
    try:
        return parse_swaps(args.swap) if args.swap else default_swaps()
    except ValueError as e:
        ap.error(str(e))


def sigrok_cli():
    """The path of a sigrok-cli to use, or None."""
    env = os.environ.get("SIGROK_CLI")
    if env:
        return env if os.path.exists(env) else shutil.which(env)
    built = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "vendor", "install", "bin", "sigrok-cli")
    return built if os.path.exists(built) else shutil.which("sigrok-cli")


def run(args, timeout):
    """(exit status, output) of sigrok-cli with the analyser's driver. Status None: it was stopped at the timeout."""
    exe = sigrok_cli()
    if not exe:
        return 127, "no sigrok-cli: run scripts/build_sigrok_cli.sh, or set SIGROK_CLI"
    try:
        p = subprocess.run([exe, "--driver", DRIVER] + args, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout + p.stderr
    except subprocess.TimeoutExpired:
        return None, ""
    except OSError as e:
        return 127, str(e)


def info():
    """What is connected: {"found", "device", "conn", "serial", "rates", "usb3", "message"}."""
    out = {"found": False, "sigrok_cli": sigrok_cli(), "device": None, "conn": None, "serial": None, "rates": [], "usb3": False}
    rc, text = run(["--scan"], 30)
    m = re.search(r"conn=(\S+) - (.*?) \[S/N: (\w+)\]", text or "")
    if not m:
        out["message"] = (text.strip()[-300:] if rc not in (0, None) else "") or \
            "no analyser found: lsusb must show 1a86:5537, the udev rule must be installed and the GUI closed"
        return out
    out.update(found=True, conn=m.group(1), device=m.group(2), serial=m.group(3))
    rc, text = run(["--show"], 30)
    out["rates"] = re.findall(r"^\s+([\d.]+ [kMG]?Hz)", text or "", re.M)
    out["usb3"] = "200 MHz" in out["rates"]
    out["message"] = "200 MHz offered on 16 channels" if out["usb3"] else \
        "200 MHz is not offered: this is a USB 2 link (check the cable, the port and any hub)"
    return out


def sample_count(path):
    with zipfile.ZipFile(path) as z:
        unit = int(re.search(r"unitsize=(\d+)", z.read("metadata").decode()).group(1))
        return sum(z.getinfo(n).file_size for n in z.namelist() if re.fullmatch(r"logic-1-\d+", n)) // unit


def rate_hz(text):
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([kMG]?)(?:Hz)?", text.strip())
    if not m:
        raise ValueError(f"bad sample rate {text!r}: write it as 200M or 20M")
    return float(m.group(1)) * {"": 1, "k": 1e3, "M": 1e6, "G": 1e9}[m.group(2)]


def capture(path, rate="200M", ms=None, samples=None, trigger="none", timeout=120, swaps=None, pretrigger=10):
    """Takes one capture into `path` (which must not exist) and returns a Capture."""
    if os.path.exists(path):
        raise FileExistsError(path)    # an old file must never be taken for this capture
    want = int(samples if samples is not None else rate_hz(rate) * ms / 1000)
    cond = TRIGGERS.get(trigger, trigger)
    unknown = [n for n in re.findall(r"([A-Za-z_]\w*)=", cond) if n not in channel_names(swaps)]
    if unknown:
        raise ValueError(f"the trigger uses {' '.join(unknown)}, which no channel carries (channels: {' '.join(channel_names(swaps))})")
    config = f"samplerate={rate}:voltage_threshold={THRESHOLD}" + (f":captureratio={pretrigger}" if cond else "")
    args = ["-c", config, "-C", channel_string(swaps)] + (["-t", cond] if cond else []) + ["--samples", str(want), "-o", path]
    retried = False
    rc, out = run(args, timeout)
    if rc == 0 and not os.path.exists(path):
        # After a capture of about 100 ms or more the next start gets no data for 500 ms, the driver gives up and
        # sigrok-cli exits 0 with no file. Waiting does not help; the start after that works.
        retried = True
        rc, out = run(args, timeout)
    if rc is None:
        why = "the trigger never fired" if cond else "it did not finish"
        return Capture(False, NO_TRIGGER if cond else NO_DATA, f"{why} within {timeout} s", path, want, 0, retried)
    if rc != 0 or not os.path.exists(path):
        missing = rc == 127 or re.search(r"no devices? found", out, re.I)
        return Capture(False, NOT_FOUND if missing else NO_DATA,
                       f"no capture written (sigrok-cli exit {rc}: {out.strip()[-300:] or 'no message'})", path, want, 0, retried)
    try:
        got = sample_count(path)
    except (zipfile.BadZipFile, KeyError, AttributeError):
        return Capture(False, NO_DATA, "the capture file is damaged", path, want, 0, retried)
    if got < 0.99 * want:    # a dropped link leaves far less; 1 % allows for rounding before the trigger
        return Capture(False, NO_DATA, f"{got} of {want} samples: the USB link dropped (use a USB 3 port on the PC itself, no hub)",
                       path, want, got, retried)
    return Capture(True, OK, f"{got} of {want} samples", path, want, got, retried)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="what", required=True)
    i = sub.add_parser("info", help="show the analyser and its link")
    t = sub.add_parser("take", help="take a capture")
    for p in (i, t):
        p.add_argument("--json", action="store_true", help="print one JSON object")
    t.add_argument("--out", required=True, help="the capture file to write (.sr); it must not exist")
    t.add_argument("--ms", type=float, default=20, help="length in ms (default 20)")
    t.add_argument("--samples", type=int, help="length in samples, in place of --ms")
    t.add_argument("--rate", default="200M", help="sample rate (default 200M; USB 2 allows 20M on 16 channels)")
    t.add_argument("--trigger", default="none", help="a preset (%s) or a raw condition (default none)" % ", ".join(TRIGGERS))
    t.add_argument("--pretrigger", type=int, default=10, help="percent of the capture kept from before the trigger (default 10)")
    t.add_argument("--timeout", type=float, default=120, help="seconds to wait for the trigger and the data (default 120)")
    add_swap_option(t)
    a = ap.parse_args(argv)

    if a.what == "info":
        r = info()
        if a.json:
            print(json.dumps(r))
        else:
            print(f"{r['device']} at {r['conn']}: {r['message']}" if r["found"] else r["message"])
        return OK if r["found"] else NOT_FOUND

    swaps = swaps_from(ap, a)
    folder = os.path.dirname(os.path.abspath(a.out))
    os.makedirs(folder, exist_ok=True)
    try:
        r = capture(a.out, a.rate, a.ms, a.samples, a.trigger, a.timeout, swaps, a.pretrigger)
    except FileExistsError:
        ap.error(f"{a.out} exists already: choose another name")
    except ValueError as e:
        ap.error(str(e))
    if a.json:
        print(json.dumps(dict(dataclasses.asdict(r), channels=channel_names(swaps), rate=a.rate, trigger=a.trigger)))
    else:
        print(f"{'OK' if r.ok else 'FAILED'}: {a.out}: {r.message}" + (" (second start)" if r.retried else ""))
    return r.code


if __name__ == "__main__":
    sys.exit(main())
