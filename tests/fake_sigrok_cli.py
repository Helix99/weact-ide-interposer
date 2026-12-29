#!/usr/bin/env python3
"""Stands in for sigrok-cli in test_la_capture.py. FAKE says how it behaves; FAKE_LOG gets one JSON line of arguments per run."""
import json
import os
import sys
import time
import zipfile

args, mode, log = sys.argv[1:], os.environ.get("FAKE", "good"), os.environ["FAKE_LOG"]
with open(log, "a") as f:
    f.write(json.dumps(args) + "\n")
starts = sum(1 for _ in open(log))

if "--scan" in args:
    if mode != "absent":
        print("The following devices were found:\nwch-ch32h417-libusb:conn=usb/2-1 - WeAct Studio Logic Analyzer V2 [S/N: 0123abcd]")
elif "--show" in args:
    print("    samplerate - supported samplerates:\n" + ("      20 MHz\n" if mode == "usb2" else "      200 MHz\n      20 MHz\n"))
else:
    want, out = int(args[args.index("--samples") + 1]), args[args.index("-o") + 1]
    if mode == "never":
        time.sleep(30)
    if mode == "absent":
        sys.exit("No devices found.")
    if mode == "nodata" or (mode == "first" and starts == 1):
        sys.exit(0)      # as the real one does: no file, no error
    names = [c.split("=")[1] for c in args[args.index("-C") + 1].split(",")]
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("metadata", "[device 1]\nsamplerate=200 MHz\nunitsize=2\n" + "".join(f"probe{i + 1}={n}\n" for i, n in enumerate(names)))
        z.writestr("logic-1-1", b"\xff\xff" * (want // 3 if mode == "short" else want))
