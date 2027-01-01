"""Compare native LUT projection with the fixed-site TD controls, offline only."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess

REVISION = "c029a582f0a8ba0d7c4ff12b25ca41d78895678c301a91621ab1ef458a782856"
TABLES = dict(first=0x0962, single=0x0D62, v1=0xA6C5, v2=0x3F65, v3=0xDC10,
              v4=0x62D9, v5=0xC271, v6=0x83B2, v7=0xF0A7, restore=0x0962)
if not __package__:
    import check as reference
    import readback
    from frames import check, crc16


def model():
    locations, inverted, *_ = reference.calibration()
    check(not any(inverted), "polarity")
    rows = [frame * 3904 + 3903 - bit for frame, bit in locations]
    sdf = Path("/planes/first/td/route.sdf").read_text()

    def delay(arc):
        value, = re.findall(r"\(" + re.escape(arc) + r" \(\d+:\d+:(\d+)\)\)", sdf)
        return int(value)

    paths = re.findall(r"\(IOPATH ipad di \(\d+:\d+:(\d+)\)\)", sdf)
    check(len(paths) == 4 and len(set(paths)) == 1, "input pads")
    fields = dict(rows=rows, input=int(paths[0]), output=delay("IOPATH do[0] opad"),
                  net_y=delay("INTERCONNECT element/f[0] y_syn_2/do[0]"))
    for pin in "abcd":
        fields["lut_"+pin] = delay(f"IOPATH {pin}[0] f[0]")
        fields["net_"+pin] = delay(f"INTERCONNECT {pin}_syn_2/di element/{pin}[0]")
    source = Path("/window.toml").read_text()
    for name, value in fields.items():
        source = source.replace(f'"@{name}"', json.dumps(value))
    check("@" not in source, "model fields")
    with Path("/model/device.toml").open("x") as file:
        file.write(source)


def frames(raw):
    check(len(raw) == 624470 and raw[:6] == bytes.fromhex("0020ecf004eb"), "projection")
    data = []
    for index in range(1259):
        pos = 6 + index * 496
        packet = raw[pos:pos+496]
        check(packet[:2] == b"\x0f\x70" and packet[-4:] == bytes(4), "packet")
        payload = packet[2:490]
        prefix = raw[2:6] if index == 0 else b""
        check(crc16(prefix + payload) == int.from_bytes(packet[490:492], "big"), f"CRC {index}")
        data.append(payload)
    return data


def paths(cells, timing):
    delays = {}
    for row in timing["paths"]:
        check(row["class"] == "feedthrough" and row["status"] == "unconstrained", "path class")
        check(cells[row["to"]]["name"] == "y", "destination")
        check(len(row["arcs"]) == 3 and len(row["routes"]) == 2, "segments")
        delays[cells[row["from"]]["name"]] = row["delay_ps"]
    check(len(timing["paths"]) == 4, "path count")
    check(delays == dict(a=8584, b=8365, c=8403, d=8081), "path delays")
    return delays


def circuit(folder, table):
    cells = json.loads((folder / "circuit.json").read_bytes())["cells"]
    pins = {c["name"]: c["outputs"]["O"] for c in cells if c["kind"] == "input"}
    check(len(cells) == 6 and len(set(pins.values())) == 4, "native inputs")
    lut, = [c for c in cells if c["kind"] == "lut"]
    output, = [c for c in cells if c["kind"] == "output"]
    check(lut["inputs"] == {f"I{i}": pins[name] for i, name in enumerate("abcd")}, "pin order")
    check(lut["params"] == [(table >> i) & 1 for i in range(16)], "native function")
    check(output["inputs"]["I"] == lut["outputs"]["O"] and output["name"] == "y", "output")
    report = json.loads((folder / "report.json").read_bytes())
    check(report["board"] == "not_run" and report["switches"] == 5, "fixed links")
    return cells, report["timing_analysis"]


def audit():
    pnl = reference.audit()
    planes = reference.planes()
    positions, *_ = reference.calibration()
    changes = {}
    rejected = []

    def verify(native, vendor, locations, table):
        for row, (frame, bit) in enumerate(locations):
            expected = (table >> row) & 1
            check((native[frame][-1-bit//8] >> (bit % 8)) & 1 == expected, "row position")
            f, b = positions[row]
            check((vendor[f][-1-b//8] >> (b % 8)) & 1 == expected, "reference position")
        check(sum(int.from_bytes(x, "big").bit_count() for x in native) == table.bit_count(),
              "unexpected field")
        diff = readback.delta(native, base)
        check(diff == readback.delta(vendor, original), "whole payload delta")
        return sum(x.bit_count() for x in diff.values())

    for name, table in TABLES.items():
        root = Path("/native") / name / "delivery"
        raw = (root / "image.bit").read_bytes()
        cells, timing = circuit(root, table)
        delays = paths(cells, timing)
        native = frames(raw)
        source = Path("/samples" if name == "single" else "/planes")
        vendor = readback.payload((source / name / "td/design.bit").read_bytes())
        if name == "first":
            original, base, start = vendor, native, raw
        if name == "single":
            swapped = positions.copy()
            swapped[9], swapped[10] = swapped[10], swapped[9]
            rejected.append(readback.reject("row position", verify, native, vendor, swapped, table))
            wrong = bytearray(raw)
            offset = next(i for i in range(8, 496)
                          if (0, 3903 - 8*(i-8) - 7) not in positions)
            wrong[offset] ^= 1
            wrong[496:498] = crc16(raw[2:6] + wrong[8:496]).to_bytes(2, "big")
            rejected.append(readback.reject("unexpected field", verify, frames(wrong), vendor, positions, table))
            wrong = bytearray(raw)
            wrong[-6] ^= 1
            rejected.append(readback.reject("CRC 1258", frames, wrong))
            bad = {**timing, "paths": [p.copy() for p in timing["paths"]]}
            b, c = [next(p for p in bad["paths"] if cells[p["from"]]["name"] == pin) for pin in "bc"]
            b["from"], c["from"] = c["from"], b["from"]
            rejected.append(readback.reject("path delays", paths, cells, bad))
        changes[name] = verify(native, vendor, positions, table)
    check(start == raw, "rollback")
    check(planes["held_out_bit_changes"].items() <= changes.items(), "observations")
    return dict(revision=REVISION, verified_networks=pnl["nets"], ordered_links=pnl["route_records"],
                cases=len(TABLES), rows_per_table=16, frames_per_table=1259,
                bytes_per_projection=len(start), changed_bits=changes,
                unconstrained_max_ps=delays, rejected=rejected, restored=True)


def main():
    from ...evidence_output import save_report
    from ...stage133bind.sandbox import libs
    from ..td.__main__ import BOX

    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("out", "kit", "samples", "planes", "package"):
        parser.add_argument("--"+key, type=Path, required=True)
    args = parser.parse_args()
    if (args.kit / "revision.txt").read_text().strip() != REVISION:
        parser.error("use the pinned Actions artifact " + REVISION)
    os.umask(0o077)
    args.out.mkdir()
    data = args.out.resolve() / "model"
    native = args.out.resolve() / "native"
    data.mkdir()
    native.mkdir()
    here = Path(__file__).resolve().parent
    reader = ["--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
              "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
              "--ro-bind", here / "compare.py", "/compare.py",
              "--ro-bind", here / "check.py", "/check.py",
              "--ro-bind", here.parent / "tdtruth/readback.py", "/readback.py",
              "--ro-bind", here.parent / "td/frames.py", "/frames.py",
              "--ro-bind", args.package.resolve(strict=True) / "td.log", "/package/td.log",
              "--chdir", "/tmp"]

    def run(command, log):
        proc = subprocess.run([*BOX, *command], stdin=subprocess.DEVNULL,
                              env={"PATH": "/usr/bin:/bin"}, capture_output=True,
                              text=True, timeout=180)
        save_report(log, proc.stderr)
        if proc.returncode:
            raise ValueError(f"offline process failed: see {log}")
        return proc.stdout

    calibration = [*reader, "--ro-bind", here / "window.toml", "/window.toml", "--bind", data, "/model"]
    for key in ("first", *(f"plane{i}" for i in range(5))):
        calibration.extend(["--ro-bind", (args.planes / key).resolve(strict=True), "/planes/"+key])
    run([*calibration, "/usr/bin/python3", "-SB", "/compare.py", "calibrate"], args.out / "model.log")
    exe = (args.kit / "xumi").resolve(strict=True)
    producer = ["--ro-bind", exe, "/xumi", *libs([exe]), "--ro-bind", data, "/data",
                "--ro-bind", here / "truth_probe.xum", "/probe.xum",
                "--ro-bind", here / "pins.json", "/pins.json"]
    for name, table in TABLES.items():
        work = native / name
        work.mkdir()
        result = run([*producer, "--bind", work, "/work", "--chdir", "/work", "/xumi",
                      "implement", "/probe.xum", "-P", f"T={table}", "--device-data", "/data",
                      "--pins", "/pins.json", "--seed", "1", "--out", "delivery"], work / "stderr.log")
        if json.loads(result)["implementation"] != "native":
            raise ValueError("expected native delivery")
    report = run([*reader, "--ro-bind", native, "/native",
                  "--ro-bind", args.samples.resolve(strict=True), "/samples",
                  "--ro-bind", args.planes.resolve(strict=True), "/planes",
                  "/usr/bin/python3", "-SB", "/compare.py", "compare"], args.out / "compare.log")
    save_report(args.out / "report.json", report)


if __name__ == "__main__":
    if __package__:
        raise SystemExit(main())
    import sys
    if __file__ != "/compare.py":
        raise SystemExit("run python3 -B -m experiments.stage197.tddata.compare")
    if sys.argv[1] == "calibrate":
        model()
    elif sys.argv[1] == "compare":
        print(json.dumps(audit(), indent=2))
