"""Check all ports on both sides of every rising edge, then extract transactions."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ..stage7a.runner import check_hierarchy, check_ports, invoke, success
from ..stage7d.measure import digest, version
from ..stage8b.hardware.audit import flops, mapped, module_for
from ..stage8b.hardware.runner import TARGETS, replay
from ..stage8b.simulation.runner import edit, events
from ..stage8b.simulation.trace import implicit, samples
from ..syntax.verify_rtl import check_language, run, write_dut, yosys_read
from .oracle import FAULTS as ARCHIVED_FAULTS, INPUTS, OUTPUTS, rows, transactions

SOURCE = Path(__file__).resolve().parents[2]/"examples/mac_frames"
CASE = SimpleNamespace(name="frames", top="MacFrames", ports=(INPUTS, OUTPUTS))
HIERARCHY = dict(CrcByte={}, MacFrames=dict(tx_step="CrcByte", rx_step="CrcByte"))
STATE = 2*7 + 2*32 + 2*8 + 5

# Inject at the named boundaries; the wire-level first differences stay fixed.
FAULTS = {
    "delimiter": ("slot == DELIMITER ? 213", "slot == DELIMITER ? 212", ARCHIVED_FAULTS["delimiter"][2]),
    "gap": ("const GAP_BYTES = 12", "const GAP_BYTES = 11", ARCHIVED_FAULTS["gap"][2]),
    "unchecked_fcs": ARCHIVED_FAULTS["unchecked_fcs"],
}


def hardware(work, cmd, target, mapping, vectors, fault):
    code = success(invoke(work, cmd, "--emit", target))
    key = sha256(code.encode()).hexdigest()
    if mapping["outputs"][target]["sha256"] != key:
        raise ValueError(f"{target}: output does not match netmap")
    if target in ("v", "sv"):
        write_dut(work, code, target)
        read = yosys_read(target)
        lower = "proc"
        original = f"dut.{target}"
    else:
        (work/"dut.il").write_text(code)
        read = "read_rtlil dut.il"
        lower = "write_verilog -noattr raw.v"
        original = "raw.v"
    run(work, "yosys", "-qp", f"{read}; hierarchy -check -top MacFrames; design -save original; "
        f"{lower}; check -assert; write_json raw.json; design -load original; "
        "synth -top MacFrames -flatten -noabc; check -assert; scc -expect 0; "
        "write_json mapped.json; write_verilog -noattr mapped.v")
    if original == "raw.v":
        check_language(work, "v", "raw")
    check_language(work, "v", "mapped")
    raw = json.loads((work/"raw.json").read_text())["modules"]
    check_hierarchy(raw, HIERARCHY, netlist=True)
    check_ports(raw[CASE.top], dict(clk=1, **INPUTS), OUTPUTS)
    check_ports(raw["CrcByte"], dict(crc_in=32, octet=8), dict(result=32))
    bits = {name: flops(module["cells"].values()) for name, module in raw.items()}
    if bits != dict(MacFrames=STATE, CrcByte=0):
        raise ValueError(f"{target}: wrong state widths {bits}")
    netlist = module_for(CASE, json.loads((work/"mapped.json").read_text())["modules"])
    # Keep the original netlist for replay. Ignore hierarchy metadata in gate counts.
    gates = {k: v for k, v in netlist["cells"].items() if v["type"] != "$scopeinfo"}
    census = mapped(dict(netlist, cells=gates))
    replay(work, CASE, vectors, original, fault)
    return dict(bytes=len(code.encode()), sha256=key, raw_bits=bits, mapped=census,
                mapped_sha256=digest(work/"mapped.v"), original_first=fault, mapped_first=fault)


def exercise(work, binary, vectors, fault=None):
    text = (SOURCE/"MacFrames.xum").read_text()
    first, location = None, None
    if fault:
        old, new, first = FAULTS[fault]
        location = text[:text.index(old)].count("\n")+1
        text = edit(text, old, new)
    (work/"MacFrames.xum").write_text(text)
    (work/"CrcByte.xum").write_bytes((SOURCE/"CrcByte.xum").read_bytes())
    command = [binary, "MacFrames.xum", "--lib", "CrcByte.xum"]
    mapping = json.loads(success(invoke(work, command, "--emit", "netmap")))
    check_hierarchy(mapping["definitions"], HIERARCHY)
    files = {name: digest(work/name) for name in ("MacFrames.xum", "CrcByte.xum")}
    if files != mapping["sources"]:
        raise ValueError("wrong input snapshot")
    trace = events(work, command, vectors, OUTPUTS, expected=first)
    result = dict(inputs=files, line=location, first_difference=first,
                  events_sha256=sha256(trace.encode()).hexdigest())
    if not fault:
        (work/"inputs.jsonl").write_text(samples(vectors))
        output = success(invoke(work, command, "--sim", "inputs.jsonl"))
        implicit(vectors, OUTPUTS, output)
        result["transactions"] = transactions(json.loads(row)["after"] for row in output.splitlines()[:-1])
        result["sim_sha256"] = sha256(output.encode()).hexdigest()
    result["hardware"] = {t: hardware(work, command, t, mapping, vectors, first) for t in TARGETS}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    vectors = list(rows())
    result = dict(compiler=digest(compiler), xumi=version(compiler, "--version"),
                  iverilog=version("iverilog", "-V"), vvp=version("vvp", "-V"),
                  yosys=version("yosys", "-V"), cycles=len(vectors), runs={},
                  corpus=sha256(json.dumps(vectors, sort_keys=True).encode()).hexdigest())
    for fault in (None, *FAULTS):
        with TemporaryDirectory(prefix="xumi-mac-") as temp:
            report = exercise(Path(temp), compiler, vectors, fault)
            result["runs"][fault or "reference"] = report
            print(fault or "reference", report.get("transactions", report["first_difference"]), flush=True)
    if digest(compiler) != result["compiler"]:
        raise ValueError("compiler changed during experiment")
    if args.json:
        args.json.write_text(json.dumps(result, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
