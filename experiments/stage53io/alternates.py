"""Optional upstream investigation. Requires a trusted CVC build and local snapshots."""
import argparse
import json
from pathlib import Path
import re
from shutil import copyfile
import subprocess

from xumi_tools.iceio import MODEL, MODES, PIN, digest, simulate
from ..stage36a.oracle import require
from ..stage52ram import hash_text
from . import COLD, HERE

UPSTREAM = "7ad132685c7055fa57f624a8c727eb4b8ec04ce58364bcb679d0aef62723e34b"


def cvc_compare(work, binary):
    def call(label, *args, error=None):
        proc = subprocess.run(args, cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, timeout=60)
        (work/(label+".log")).write_text(proc.stdout)
        if error:
            require(proc.returncode != 0 and error in proc.stdout, "unexpected failure")
        else:
            require(proc.returncode == 0, proc.stdout[-500:])
        return proc.stdout.splitlines()

    cvc = (binary.resolve(strict=True), "-sv", "+interp", "+define+NO_ICE40_DEFAULT_ASSIGNMENTS")
    pin = call("pin", *cvc, "Pin.sv", "-v", "cells_sim.v")
    require(pin[0].startswith("OSS_CVC_7.00b-"), "unexpected CVC release")
    samples = [s for s in pin if re.fullmatch(r"\d+ [01xz] [01xz] [01xz]", s)]
    require(samples == [f"{10*i+1} {k} {k} {k}" for i,k in enumerate("0010xz0")], "CVC output changed")
    call("wildcard", *cvc, "bench.sv", "routed.v", "-v", "cells_sim.v", error="ERROR** [1052]")
    ports = "clk rst re we raddr waddr wdata mask q delayed".split()
    connect = ", ".join(f".{p}({p})" for p in ports)
    bench = (work/"bench.sv").read_text().replace("chip(.*)", f"chip({connect})")
    (work/"ports.sv").write_text(bench)
    call("explicit", *cvc, "ports.sv", "routed.v", "-v", "cells_sim.v", error="cells_sim.v(1497) ERROR** [995]")
    call("preprocess", "iverilog", "-g2012", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-E",
         "cells_sim.v", "-o", "pre.v")
    watch = (r'if (step<=8) $display("WATCH %b %b %b %b %h", '
             r'chip._3_.I0, chip._3_.I0_pd, chip._3_.lut_o, chip.\cells.0.0_RAM .RE, '
             r'chip.\cells.0.0_RAM .RAM.memory[0]);')
    (work/"watch.sv").write_text(bench.replace("#10 clk = 0;", watch+"\n            #10 clk = 0;"))
    trial = call("post", *cvc[:3], "watch.sv", "routed.v", "-v", "pre.v")
    call("compile", "iverilog", "-g2012", "-s", "tb", "-o", "ref.vvp", "watch.sv", "routed.v", "pre.v")
    other = call("reference", "vvp", "ref.vvp")
    for lines, row in [(trial, "WATCH x x x x 628d"), (other, "WATCH z 0 1 1 628d")]:
        require([s for s in lines if s.startswith("WATCH ")] == [row]*8, "unexpected internal state")
    events = [s for s in trial if re.fullmatch(r"\d+ [PS] [01xz]{16} [01xz]{16}|END \d+", s)]
    count = sum("x" in s for s in events)
    require(len(events) == 3080 and events[-1] == "END 1540" and count == 3073, "changed CVC behavior")
    return dict(pin=samples, status="not_verified", errors=[1052, 995], unknown=count, first=events[2],
                cvc="x x x x 628d", icarus="z 0 1 1 628d", trace=hash_text("\n".join(events)+"\n"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("build", "model", "upstream", "cvc", "out"):
        parser.add_argument("--"+name, type=Path, required=True)
    args = parser.parse_args()
    out = args.out
    out.mkdir(parents=True)
    require(digest(args.model) == MODEL and digest(args.upstream) == UPSTREAM, "model identity")
    copyfile(args.model, out/"cells_sim.v")
    copyfile(args.upstream, out/"candidate.v")
    copyfile(PIN, out/"pin.v")
    copyfile(COLD.parent/"Pin.sv", out/"Pin.sv")
    primary = json.loads((HERE/"results.json").read_bytes())
    case = primary["cases"]["256_forward_sv"]
    for path, prior in (("routed.v", case["routed"]), ("bench.sv", case["bench"]),
                        ("stimulus.txt", case["base"]["inputs"])):
        copyfile(args.build/"256_forward_sv"/path, out/path)
        require(digest(out/path) == prior, "changed input")
    for mode in MODES:
        profile = simulate(out, mode, "io_probe", mode, ["pin.v", "candidate.v"])
        behavior = (out/(mode+".log")).read_text().splitlines()
        require(not profile["warnings"] and behavior == primary["probes"][mode]["samples"], "probe changed")
    result = dict(cvc=cvc_compare(out, args.cvc), candidate=UPSTREAM, matches_probe=list(MODES))
    (out/"results.json").write_text(json.dumps(result, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
