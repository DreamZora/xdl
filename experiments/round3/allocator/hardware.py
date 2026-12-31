"""Collect unflattened port budgets, then synthesize independently of the audit."""
from collections import Counter
import json

from ...stage8b.hardware.audit import flops, mapped, module_for, shape
from ...stage8b.hardware.runner import replay
from ...stage8b.storage.oracle import Case as Memory
from ...syntax.verify_rtl import check_language, run, write_dut, yosys_read
from . import Case


def inventory(module, target):
    cells = module["cells"].values()
    banks = [c for c in cells if c["type"].startswith("$mem")]
    if any("LATCH" in c["type"].upper() for c in cells):
        raise ValueError("unexpected latch")
    if target == "gates":
        bits = [b for name, size in (("a", 4), ("b", 3)) for i in range(size)
                for b in module["netnames"][f"xumi$notes_{name}${i}"]["bits"]]
        pins = [c["connections"]["Q"][0] for c in cells if c["type"] == "$_DFFE_PP_"]
        if banks or len(set(bits)) != 28 or Counter(bits) != Counter(pins):
            raise ValueError("unexpected gate storage or aliased tags")
    else:
        if len(banks) != 2:
            raise ValueError("missing or replicated RAM")
        for depth, cell in zip((3, 4), sorted(banks, key=lambda c: int(c["parameters"]["SIZE"], 2)),
                               strict=True):
            if shape(Memory("read_old", 4, depth), dict(cells={"bank": cell}, ports=module["ports"])):
                raise ValueError("expected registered output separate from storage")
    return dict(raw_memory_bits=28 if banks else 0, raw_flops=flops(cells),
                raw_read_ports=len(banks), raw_write_ports=len(banks),
                raw_comb_cells=sum("DFF" not in c["type"].upper() for c in cells) - len(banks))


def verify(work, target, text, vector, expected):
    if target in ("sv", "v"):
        write_dut(work, text, target)
        read = yosys_read(target) + "; proc"
        inspect = "opt; memory_share; memory_collect; opt_clean; check -assert; write_json raw.json"
        original = f"dut.{target}"
    else:
        (work / "dut.il").write_text(text)
        read = "read_rtlil dut.il"
        inspect = "write_json raw.json; write_verilog -noattr raw.v"
        original = "raw.v"
    run(work, "yosys", "-q", "-p",
        f"{read}; hierarchy -check -top Allocator; check -assert; design -save design; "
        f"{inspect}; design -load design; synth -top Allocator -flatten -noabc; "
        "check -assert; scc -expect 0; select -assert-none t:$mem*; "
        "write_json mapped.json; write_verilog -noattr mapped.v", timeout=120)
    if original == "raw.v":
        check_language(work, "v", "raw")
    check_language(work, "v", "mapped")
    replay(work, Case, vector, original, expected)

    def load(label):
        return module_for(Case, json.loads((work / f"{label}.json").read_text())["modules"])

    pre = inventory(load("raw"), target)
    post = mapped(load("mapped"))
    return dict(**pre, mapped_flops=post["flops"], mapped_comb_cells=post["cells"] - post["flops"])
