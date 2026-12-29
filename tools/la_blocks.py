"""DRQ block checks on decoded bus events (docs/GUIDE.md section 7).

Input: events (sample, strobe, cs0, cs1, da, byte) in time order, as la_check.py decodes them; byte is DD0-7.
Device 0 only. For every data command it checks, at the connector:

  A. each DRQ block has the words its command implies (READ/WRITE SECTORS (EXT): one sector; READ/WRITE MULTIPLE (EXT):
     the count of the last SET MULTIPLE; IDENTIFY: 256; PACKET: 6 for the command packet, then the byte count the host read
     from LBA Mid and LBA High). A command that ends early is not a fault if a Status read shows ERR.
  B. a Status or Alternate Status read inside a block (after its first word, before its last) shows DRQ and not BSY.
  C. after a block's last word, the first Status read shows BSY or DRQ clear, unless it comes END_WINDOW_US or more later and
     shows DRQ: that is taken as the next block (assumed: no device is that fast). The shortest turnaround seen is reported.

It reports and the caller judges: block_checks() returns (problems, notes).
"""

END_WINDOW_US = 2.0

DATA_IN = {0xEC: "one", 0xA1: "one", 0x20: "single", 0x21: "single", 0x24: "single48", 0xC4: "multiple", 0x29: "multiple48"}
DATA_OUT = {0x30: "single", 0x31: "single", 0x34: "single48", 0xC5: "multiple", 0x39: "multiple48"}


def _status(s):
    return "+".join(n for b, n in ((7, "BSY"), (6, "DRDY"), (3, "DRQ"), (0, "ERR")) if s >> b & 1) or "-"


class _Cmd:
    def __init__(self, code, t, sc, sc_prev, multiple):
        self.code, self.t = code, t
        self.packet = code == 0xA0
        self.dir = "W" if code in DATA_OUT or self.packet else "R"
        kind = DATA_IN.get(code) or DATA_OUT.get(code) or ("packet" if self.packet else None)
        self.kind = kind
        if kind == "one":
            self.total, self.per = 256, 256
        elif kind in ("single", "multiple"):
            n = sc or 256
            self.total, self.per = n * 256, (256 if kind == "single" else (multiple or 0) * 256)
        elif kind in ("single48", "multiple48"):
            n = ((sc_prev << 8) | sc) or 65536
            self.total, self.per = n * 256, (256 if kind == "single48" else (multiple or 0) * 256)
        elif kind == "packet":
            self.total, self.per = None, 6
        else:
            self.total = self.per = None
        self.words = 0          # in the current block
        self.done = 0           # words in finished blocks
        self.blocks = 0
        self.ended_at = None    # sample of the last word of the block just finished, until a Status read settles it
        self.err = False
        self.bsy_after = False  # a Status read since the block ended showed BSY or DRQ clear
        self.phase = 0          # PACKET: 0 the command packet, 1 the data phase
        self.bc = [None, None]  # PACKET: byte count low (LBA Mid) and high (LBA High) as last read by the host
        self.size = self._next_size()

    def _next_size(self):
        if self.packet:
            if self.phase == 0:
                return 6
            if None in self.bc:
                return None
            return ((self.bc[1] << 8 | self.bc[0]) + 1) // 2 or None
        if self.per is None or self.per == 0:
            return None
        return min(self.per, self.total - self.done)


def block_checks(events, rate):
    us = 1e6 / rate
    problems, notes = [], []
    dev, sc, sc_prev, multiple = 0, 0, 0, None
    cmd = None
    turnaround = []   # block end to the first Status read showing DRQ for the next block, us
    bsy_seen = []     # block end to the first Status read showing BSY or DRQ clear, us
    counts = {"blocks": 0, "words": 0, "commands": 0, "stray": 0}

    def close(reason, t):
        nonlocal cmd
        if cmd is None:
            return
        if cmd.total is not None and cmd.kind and not cmd.packet:
            got = cmd.done + cmd.words
            if reason == "end of capture":
                notes.append(f"{cmd.code:02X}h at {cmd.t * us:.1f} us: {got} of {cmd.total} words when the capture ended")
            elif got != cmd.total and not cmd.err:
                problems.append(f"{cmd.code:02X}h at {cmd.t * us:.1f} us: {got} words moved, {cmd.total} expected, no ERR seen ({reason})")
        cmd = None

    for (t, strobe, cs0, cs1, da, byte) in events:
        cmdblk = cs0 == 0 and cs1 == 1
        ctlblk = cs0 == 1 and cs1 == 0 and da == 6
        if strobe == "DIOW" and cmdblk and da == 6:
            dev = (byte >> 4) & 1
            continue
        if strobe == "DIOW" and ctlblk and byte & 0x04:
            if cmd is not None and dev == 0:
                got = cmd.done + cmd.words
                if cmd.total is None or got != cmd.total:
                    notes.append(f"{cmd.code:02X}h at {cmd.t * us:.1f} us: ended by SRST after {got} words")
                cmd = None
            continue
        if strobe == "DIOW" and cmdblk and da == 2:
            sc_prev, sc = sc, byte
            continue
        if strobe == "DIOW" and cmdblk and da == 7:
            if dev != 0:
                continue
            close("next command", t)
            counts["commands"] += 1
            if byte == 0xC6:
                multiple = sc
            if byte in DATA_IN or byte in DATA_OUT or byte == 0xA0:
                cmd = _Cmd(byte, t, sc, sc_prev, multiple)
            continue
        if dev != 0 or cmd is None:
            if cmdblk and da == 0:
                counts["stray"] += dev == 0
            continue
        if strobe == "DIOR" and cmdblk and da in (4, 5) and cmd.packet and cmd.phase == 1 and cmd.words == 0:
            cmd.bc[da - 4] = byte
            cmd.size = cmd._next_size()
            continue
        status = strobe == "DIOR" and ((cmdblk and da == 7) or ctlblk)
        if status:
            s = byte
            if s & 1 and not s >> 7 & 1:
                cmd.err = True
            if cmd.size and 0 < cmd.words < cmd.size and (s >> 7 & 1 or not s >> 3 & 1):
                problems.append(f"{cmd.code:02X}h block {cmd.blocks + 1}: Status {s:02X}h ({_status(s)}) after word "
                                f"{cmd.words} of {cmd.size}, at {t * us:.1f} us: a block in progress must show DRQ, not BSY")
            if cmd.ended_at is not None:
                dt = (t - cmd.ended_at) * us
                if s >> 3 & 1 and not s >> 7 & 1:
                    if not cmd.bsy_after and dt < END_WINDOW_US:
                        problems.append(f"{cmd.code:02X}h block {cmd.blocks}: Status {s:02X}h ({_status(s)}) {dt:.2f} us after "
                                        f"its last word: no BSY and DRQ still set")
                    else:
                        turnaround.append(dt)
                    cmd.ended_at = None
                elif not cmd.bsy_after:
                    bsy_seen.append(dt)
                    cmd.bsy_after = True
            continue
        data = cmdblk and da == 0
        if not data:
            continue
        if (strobe == "DIOW") != (cmd.dir == "W"):
            if cmd.packet and cmd.phase == 1 and cmd.words == 0 and cmd.blocks == 1:
                cmd.dir = "R" if strobe == "DIOR" else "W"
            else:
                counts["stray"] += 1
                continue
        if cmd.words == 0:
            cmd.ended_at = None
            cmd.size = cmd._next_size()
        cmd.words += 1
        counts["words"] += 1
        if cmd.size and cmd.words == cmd.size:
            cmd.done += cmd.words
            cmd.words = 0
            cmd.blocks += 1
            counts["blocks"] += 1
            cmd.ended_at = t
            cmd.bsy_after = False
            if cmd.packet and cmd.phase == 0:
                cmd.phase = 1
                cmd.bc = [None, None]
                cmd.dir = "R"   # settled by the first data access
    if cmd is not None:
        close("end of capture", events[-1][0] if events else 0)
    notes.insert(0, f"{counts['commands']} commands to device 0, {counts['blocks']} DRQ blocks checked, {counts['words']} data words, "
                    f"{counts['stray']} Data accesses outside a block")
    tested = sum(1 for d in bsy_seen if d < END_WINDOW_US)
    ends = len(bsy_seen) + len(turnaround)
    notes.append(f"{tested} of {ends} block ends had a Status read within {END_WINDOW_US:g} us of the last word: only those test the "
                 f"BSY at block end (a later read can find the next block already offered)")
    if bsy_seen:
        notes.append(f"block end to the first Status read with BSY or DRQ clear: {min(bsy_seen):.2f} to {max(bsy_seen):.2f} us "
                     f"({len(bsy_seen)} blocks; host timing, an upper bound for the hardware BSY)")
    if turnaround:
        notes.append(f"block end to the next block's DRQ seen: shortest {min(turnaround):.1f} us ({len(turnaround)} times; "
                     f"the check assumes over {END_WINDOW_US:g} us)")
    return problems, notes
