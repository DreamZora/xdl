"""Distinguish FSM recoding from retained return data on the polling program."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...stage8b.system_hw.report import emit
from ...stage8b.system_hw.structure import TOP
from ...syntax.verify_rtl import run
from . import BUSES, prepare
from .paths import longest, return_flops
from .report import ARCHIVE, check_response


def probe(compiler, report, bus, mode):
    target = "rtlil" if mode == "rtlil" else "v"
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        case = prepare(work, bus, "poll")
        source, stats = emit(work, compiler, case, target)
        original = report["projects"][f"{bus}/poll"][target]
        if stats["sha256"] != original["sha256"]:
            raise ValueError(f"{bus} {target}: different polling design")
        (work / "input").write_bytes(source)
        read = "read_rtlil" if target == "rtlil" else "read_verilog"
        options = "-nofsm" if mode == "nofsm" else ""
        run(work, "yosys", "-q", "-p",
            f"{read} input; hierarchy -check -top {TOP}; synth -top {TOP} -flatten "
            f"-noabc {options}; check -assert; write_json net.json", timeout=300)
        top = json.loads((work / "net.json").read_bytes())["modules"][TOP]
    outputs = {b for c in top["cells"].values() if "DFF" in c["type"] for b in c["connections"]["Q"]}

    def state(net):
        bits = top["netnames"].get("board." + net, {}).get("bits", [])
        return len(outputs.intersection(bits))

    count = len(outputs)
    depth = sum(longest(top)["gates"].values())
    if mode != "nofsm" and (count, depth) != (original["mapped"]["flops"], original["logic"]["depth"]):
        raise ValueError(f"{bus} {target}: changed synthesis result")
    response = return_flops(top) if bus != "axi" else {}
    if response:
        check_response(bus, response)
    return dict(flops=count, depth=depth, apb=state("bridge.phase"), cpu=state("soc.core.cpu.phase"),
                manager=state("soc.core.bridge.phase"), **response)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--jobs", type=int, default=1)
    args = parser.parse_args()
    report = json.loads(ARCHIVE.read_text())
    binary = args.compiler.resolve(strict=True)
    modes = ("v", "rtlil", "nofsm")
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        work = {(bus, m): pool.submit(probe, binary, report, bus, m) for bus in BUSES for m in modes}
        for bus in BUSES:
            results = {m: work[bus, m].result() for m in modes}
            for mode, result in results.items():
                print(bus, mode, result)
            if results["rtlil"] != results["nofsm"]:
                raise ValueError(f"{bus}: FSM control does not reproduce RTLIL counts")


if __name__ == "__main__":
    main()
