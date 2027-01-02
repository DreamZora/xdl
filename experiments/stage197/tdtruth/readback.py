"""Audit only self-authored LUT4 controls. Never create programming files."""
from itertools import combinations
import json
from pathlib import Path
import re

if not __package__:
    from frames import Difference, check, crc16, crc32


# Input addresses that set F0, independent of the masks submitted to TD.
FIRST = {1, 5, 6, 8, 11}
FUNCTIONS = dict(first=FIRST, single=FIRST | {10}, other={0, 2, 3, 5, 10, 11},
                 inverse=set(range(16)) - FIRST, restore=FIRST)


def truth(rows):
    check(all(any((i in rows) != (i ^ b in rows) for i in range(16))
              for b in (1, 2, 4, 8)), "unused input")
    for a, b in combinations((1, 2, 4, 8), 2):
        check(any((i in rows) != (i ^ a ^ b in rows)
                  for i in range(16) if i & a and not i & b), "symmetric pair")
    return "16'b" + "".join("1" if i in rows else "0" for i in reversed(range(16)))


def payload(raw):
    """Count complete blocks from their bit lengths and verify each CRC scope."""
    header, sep, body = raw.partition(b"\n\n")
    check(sep and len(body) == 629337, "file length")
    for tag in (b"Architecture: eagle_s20", b"Package: EG4S20NG88", b"Design name: truth_probe"):
        check(header.splitlines().count(b"# " + tag) == 1, "identity")
    blocks = []
    cursor = 0
    while cursor < len(body):
        size = int.from_bytes(body[cursor:cursor+2], "big")
        check(size > 0 and size % 8 == 0, "block length")
        begin = cursor + 2
        cursor = begin + size // 8
        check(cursor <= len(body), "truncated block")
        blocks.append(body[begin:cursor])
    check(len(blocks) == 1280, "block count")
    pad = b"\xff" * 16
    check(blocks[:3] == [pad, pad, bytes.fromhex("cc55aa33")], "sync")
    check(blocks[-8] == bytes(15) and blocks[-6:] == [pad, pad] + [bytes(1162)]*4, "tail")
    packets = blocks[3:12] + [blocks[-7]]
    for code, packet in zip(bytes.fromhex("f0c2c3c7c8c1cac4f1f7"), packets, strict=True):
        size = 8 if code in (0xf1, 0xf7) else 10
        check(len(packet) == size and packet[:4] == bytes((code, 0, 0, size-4)), "command")
        check(crc16(packet[:-2]) == int.from_bytes(packet[-2:], "big"), "command CRC")
    check(packets[0][4:8] == bytes.fromhex("06014c35") and
          packets[3][4:8] == bytes.fromhex("04eb01e8") and
          packets[4][4:8] == bytes.fromhex("00000480"), "part and geometry")
    ec = blocks[12]
    check(ec == bytes.fromhex("ecf004eb"), "EC")
    frames = []
    for i, part in enumerate(blocks[13:-8]):
        check(len(part) == 494 and part[-4:] == bytes(4), "frame shape")
        check(crc16((ec if i == 0 else b"") + part[:488]) == int.from_bytes(part[488:490], "big"),
              f"frame {i} CRC")
        frames.append(part[:488])
    for key, data in ((b"Bitstream CRC", b"".join(blocks)), (b"Transfer CRC", body)):
        match = re.findall(rb"^# " + key + rb": ([01]{32})$", header, re.M)
        check(len(match) == 1 and int(match[0][::-1], 2) == crc32(data), key.decode())
    return frames


def netlist(text, init):
    check(text.count("EG_PHY_MSLICE #(") == 1 and text.count("EG_PHY_PAD #(") == 5, "cells")
    check(text.count(f".INIT_LUT0({init})") == 1 and ".INIT_LUT1(16'b0000000000000000)" in text,
          "truth")
    for pin in "abcd":
        check(f".ipad({pin}),\n    .di({pin}_dup_1)" in text and
              f".{pin}({{1'b0,{pin}_dup_1}})" in text, "input pin " + pin)
    check(re.search(r"\.f\(\{open_n\d+,y_dup_1\}\)", text) and
          re.search(r"\.do\(\{(?:open_n\d+,){3}y_dup_1\}\),\s*\.opad\(y\)", text), "output pin")
    # Ignore only the dated preamble and the field already checked above.
    return text[text.index("module truth_probe"):].replace(f".INIT_LUT0({init})", ".INIT_LUT0")


def connections(log, init, *, site=("1", "56", "0"), pips=32):
    check("Build number = 6.2.3.218141" in log and
          'start command "import_device eagle_s20.db -package EG4S20NG88 -speed NA"' in log and
          'start command "set_param flow thread 1"' in log and
          'start command "set_param place seed 1"' in log, "tool")
    check(" ERROR:" not in log and "WARNING:" not in log and "Warning:" not in log, "diagnostics")
    check("1 mslices, 0 lslices, 5 pads, 0 brams, 0 dsps" in log and
          re.findall(r"Init pips completely, net num: 6, pip num: (\d+)",log) == [str(pips)], "route counts")
    props = dict(re.findall(r"^(\w+)\s+\w+\s+true\s+(\S+)", log, re.M))
    check(props["INIT_LUT0"] == init and props["INIT_LUT1"] == "16'b0000000000000000"
          and props["MODE"] == "LOGIC", "read-only table")
    check(tuple(props[key] for key in ("PLACED_COL", "PLACED_ROW", "PLACED_OFFSET")) == site,
          "position")
    reports = log.partition('start command "report_cells')[2].partition('start command "write_sdf')[0]
    pins = re.findall(r"^RUN-1001 :\s+\d+\s+\|\s+(\S+)\s+\|\s+\[\s*\d+\s+\d+\]\s+\|\s+(\S+)",
                      reports, re.M)
    check(len(pins) == len(dict(pins)) == 30, "pin count")
    for pin in "abcd":
        check(dict(pins)[pin+"[0]"] == pin+"_dup_1" and dict(pins)[pin+"[1]"] == "_al_n0", pin)
    check(dict(pins)["f[0]"] == "y_dup_1" and dict(pins)["f[1]"] == "Nil", "output")
    nets = re.split(r"^RUN-1001 : Net: ", reports, flags=re.M)[1:]
    check(len(nets) == 12, "net count")
    for pin in "abcdy":
        wire, = [row for row in nets if row.startswith(pin+"_dup_1\n")]
        ends = re.findall(r"^RUN-1001 :\s+\d+\s+\|\s+(\S+)\s+\|", wire, re.M)
        expected = ["element.f[0]", "y_syn_2.do[0]"] if pin == "y" else [
            f"{pin}_syn_2.di", f"element.{pin}[0]"]
        check(ends == expected and re.search(r"Route Type\s+\|\s+detail", wire), "net " + pin)
    return reports


def hardware(root, init, *, site=("1", "56", "0"), pips=32):
    log = (root / "td.log").read_text(errors="replace")
    result = [connections(log, init, site=site, pips=pips)]
    for stage in ("gate", "route"):
        area = (root / "td" / (stage+".area")).read_text()
        counts = dict(re.findall(r"^#(\w+)\s+(\d+)", area, re.M))
        check(dict(lut="2", reg="0", pad="5", bram="0").items() <= counts.items(), "area")
        if stage == "route":
            pads = re.findall(r"^\s*(\w+)\s+(INPUT|OUTPUT)\s+P(\d+)\s+LVCMOS33\s", area, re.M)
            check(sorted(pads) == [(pin, "INPUT", str(i)) for i,pin in enumerate("abcd", 2)]
                  + [("y","OUTPUT","10")], "pads")
        result.append(netlist((root / "td" / (stage+".v")).read_text(), init))
    sdf = (root / "td/route.sdf").read_text()
    check(sdf.count("INTERCONNECT") == 10 and sdf.count("IOPATH") == 9 and
          "(TIMESCALE 1ps)" in sdf, "delays")
    result.append(re.sub(r"^\s*\(DATE [^\n]+$", "", sdf, flags=re.M))
    return result


def reject(reason, operation, *args):
    try:
        operation(*args)
    except Difference as error:
        check(str(error) == reason, f"{reason}: got {error}")
        return reason
    raise Difference("undetected " + reason)


def delta(frames, baseline):
    return {i: x for i, (p, q) in enumerate(zip(frames, baseline, strict=True))
            if (x := int.from_bytes(p, "big") ^ int.from_bytes(q, "big"))}


def audit():
    raw = {}
    frames = {}
    views = {}
    changes = {}
    summary = {}
    for name, rows in FUNCTIONS.items():
        root = Path("/samples") / name
        init = truth(rows)
        check(json.loads((root / "sample.json").read_text())["steps"][0]["exit_code"] == 0, "TD exit")
        views[name] = hardware(root, init)
        check(views[name] == views["first"], f"{name}: different endpoints, nets or delays")
        raw[name] = (root / "td/design.bit").read_bytes()
        frames[name] = payload(raw[name])
        changes[name] = delta(frames[name], frames["first"])
        bits = sum(n.bit_count() for n in changes[name].values())
        check(bits == len(rows ^ FIRST), f"{name}: unexpected change count")
        summary[name] = dict(bytes=len(raw[name]), changed_frames=len(changes[name]), changed_bits=bits)
    for smaller, larger in (("single","other"), ("other","inverse")):
        check(all(not mask & ~changes[larger].get(i, 0) for i, mask in changes[smaller].items()),
              "not nested")
    first = Path("/samples/first")
    log = (first / "td.log").read_text(errors="replace")
    moved = re.sub(r"^PLACED_OFFSET\s+int\s+true\s+0$", "PLACED_OFFSET int true 1", log, flags=re.M)
    rtl = (first / "td/route.v").read_text()
    swapped = rtl.replace("a_dup_1}", "temp}").replace("b_dup_1}", "a_dup_1}").replace("temp}", "b_dup_1}")
    raw0 = raw["first"]
    pos = raw0.index(b"\n\n") + 2 + 156
    damaged = raw0[:pos] + bytes([raw0[pos] ^ 1]) + raw0[pos+1:]
    rejected = [reject("input pin a", netlist, swapped, truth(FIRST)),
                reject("position", connections, moved, truth(FIRST)),
                reject("truth", netlist, rtl, truth(FUNCTIONS["single"])),
                reject("frame 0 CRC", payload, damaged)]
    check(hardware(first, truth(FIRST)) == views["first"] and payload(raw0) == frames["restore"], "restore")
    return dict(samples=summary, same_net_reports=True, same_delays=True, exact_route="not_verified",
                rejected=rejected, restored=True)


def main():
    import argparse
    import os
    import subprocess
    from ...evidence_output import save_report
    from ..td.__main__ import BOX

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--samples", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    os.umask(0o077)
    args.out.mkdir()
    here = Path(__file__).resolve()
    mounts = ["--ro-bind", args.samples.resolve(), "/samples",
              "--ro-bind", here, "/reader.py",
              "--ro-bind", here.parent.parent / "td/frames.py", "/frames.py",
              "--ro-bind", "/usr/bin", "/usr/bin", "--ro-bind", "/usr/lib", "/usr/lib",
              "--ro-bind", "/usr/lib64", "/usr/lib64", "--symlink", "usr/bin", "/bin",
              "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64", "--chdir", "/tmp"]
    result = subprocess.run([*BOX, *mounts, "/usr/bin/python3", "-SB", "/reader.py"],
                            env={"PATH": "/usr/bin:/bin"}, stdin=subprocess.DEVNULL,
                            text=True, capture_output=True, timeout=120)
    save_report(args.out / "report.json", result.stdout)
    save_report(args.out / "diagnostics.log", result.stderr)
    print("TD table audit exit", result.returncode)
    return result.returncode


if __name__ == "__main__":
    if __package__:
        raise SystemExit(main())
    if __file__ != "/reader.py":
        raise SystemExit("run python3 -B -m experiments.stage197.tdtruth.readback")
    print(json.dumps(audit(), indent=2))
