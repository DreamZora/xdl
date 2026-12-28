"""Replay HX1K mapping, initialization and pad tests without installing device code."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from ..stage33b.__main__ import digest
from ..stage36a.audit import elaborated
from ..stage39b.shared import prepare, require
from ..stage52mapping.__main__ import portable_digests
from ..stage52ram import CASES
from ..stage52cold.__main__ import base
from . import HERE, IO, LOCK, RAM, execute, install, launch
from .io import io_cases


def map_design(args, root, ref):
    prepare(root, 256, manual=True)
    (root/"oracle.log").write_text(base(256)[1])
    common = ["Ram.xdl", "--compiler", args.compiler, "--image", "DATA=data.hex"]
    rows = {}
    for name, options in [("ram-hard", []), ("ram-logic", ["--logic"])]:
        cmd = ["ice40.ram:map", *common, "--out", name, *options]
        report = execute(root, *cmd)
        require(execute(root, *cmd, "--check") == report, "stale delivery")
        old = ref["cases"][name]
        work = root/name
        require(portable_digests(work, report) == old["artifacts"] and report["cells"] == old["cells"]
                and report["matches"] == old["matches"] and report["profile_sha256"] == old["profile"]
                and report["image_sha256"] == old["inputs"], "52m mapping changed")
        replay = execute(root, "ice40.io:replay", "--mode", "verilog-2005", "--model", args.model,
                         "--netlist", work/"mapped.v", "--bench", "bench.sv",
                         "--input", "stimulus.txt", "--expected", "oracle.log", "--out", name+"-run")
        require(replay["trace"] == old["replay"]["sha256"] and
                elaborated(root/(name+"-run")/"run.vvp") == old["cells"], "52m replay changed")
        rows[name] = dict(trace=replay["trace"], netlist=report["artifacts"]["mapped.v"])
    check = ["ice40.ram:inspect", "ram-hard/mapped.json", "--top", "Ram", "--image"]
    audit = execute(root, *check, "data.hex")
    require(audit["known_bits"] == 4096 and audit["image_checked"], "incomplete image")
    rows["audit"] = {k:v for k,v in audit.items() if k != "netlist"}
    errors = {}
    for opt, argument in (("--target", "other.toml"), ("--req", "product")):
        errors[opt] = execute(root, "ice40.ram:map", *common, "--out", "unused", opt, argument,
                              code=2, error="E_PROFILE")
    for case, message in (("256_forward_sv", "unsupported ram read_new [16, 256]"),
                          ("512_manual_sv", "unsupported ram read_old [16, 512]")):
        folder = args.build/case
        errors[case] = execute(root, "ice40.ram:map", folder/"Ram.xdl", "--image",
                               f"DATA={folder/'data.hex'}", "--compiler", args.compiler,
                               "--out", "unused", code=1, error=message)
    require(not (root/"unused").exists(), "wrong target published")
    lines = (root/"data.hex").read_text().splitlines()
    lines[173] = f"{int(lines[173], 16) ^ (1 << 11):04x}"
    (root/"fault.hex").write_text("\n".join(lines)+"\n")
    errors["wrong_init"] = execute(root, *check, "fault.hex", code=2, error="INIT_A[221] row=173 bit=11")
    errors["logic"] = execute(root, "ice40.ram:inspect", "ram-logic/mapped.json", "--top", "Ram",
                              code=2, error="expected one memory block")
    for name, profile in (("profile", RAM/"hx1k.toml"), ("probe", IO/"pin.v")):
        file = root/profile
        raw = file.read_bytes()
        file.write_bytes(raw+b"\n")
        errors[name] = execute(root, *check, "data.hex", code=2, error="changed extension lock")
        file.write_bytes(raw)
    require(execute(root, *check, "data.hex") == audit, "failed lock recovery")
    rows["rejected"] = errors
    return rows


def check_ram(args, root):
    old = json.loads((HERE.parent/"stage52ram"/"results.json").read_bytes())
    results = json.loads((args.ram/"results.json").read_bytes())
    build = json.loads((args.build/"results.json").read_bytes())
    require(dict(results, compilers=old["compilers"]) == old and results["compilers"] == build["compilers"]
            and results["compilers"]["default"] == digest(args.compiler), "different RAM run")
    modes = {}
    for depth, _, key in CASES:
        work = args.build/key
        sub = args.ram/key
        row = results["cases"][key]
        require(digest(work/"ram.bin") == row["hx"]["bitstream"] and
                digest(sub/"init"/"bad.bin") == row["faults"]["bitstream"], "wrong bitstream")
        for trace, checksum in row["extra"]["trace"].items():
            file = sub/"warm"/"routed.log" if trace == "warm_io" else sub/(trace+".log")
            require(digest(file) == checksum, f"wrong {file} trace")
        require(digest(sub/"routed.log") == row["extra"]["raw_io"]["sha256"], "raw IO changed")
        cmd = ["ice40.ram:inspect", work/"mapped.json", "--top", "Ram", "--image", work/"data.hex"]
        if depth == 256:
            report = execute(root, *cmd)
            require(report["image_checked"] and report["known_bits"] == row["layout"]["bits"], "INIT bits")
            modes[key] = report["known_bits"]
        else:
            modes[key] = execute(root, *cmd, code=2, error="expected one memory block")
    return modes


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("out", "build", "io", "ram", "compiler", "model"):
        cli.add_argument("--"+name, required=True, type=lambda p: Path(p).resolve())
    cli.add_argument("--jobs", type=int, default=1)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    args.out.mkdir(parents=True)
    root, record = install(args.out)
    sources = {k:digest(HERE.parent/k/"results.json") for k in ("stage52mapping", "stage52ram", "stage53io")}
    ref = json.loads((HERE.parent/"stage52mapping"/"results.json").read_bytes())
    with ThreadPoolExecutor(2) as pool:
        # Lock tampering is performed only after all concurrent consumers exit.
        io = pool.submit(io_cases, args, root)
        ram = check_ram(args, root)
        io = io.result()
    mapping = map_design(args, root, ref)
    require(launch(root, "--locked", LOCK) == record, "package lock drift")
    report = dict(extensions=record, sources=sources, io=io, ram=ram, mapping=mapping)
    (args.out/"results.json").write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")
    if args.compare:
        require(report == json.loads((HERE/"results.json").read_bytes()), "different 54d RAM results")


if __name__ == "__main__":
    main()
