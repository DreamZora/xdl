"""Read the real memory inventory before synthesis and count mapped cells."""
from types import SimpleNamespace
import json

from ...stage8b.hardware.audit import shape, mapped
from ...syntax.verify_rtl import run, yosys_read


def check_mapping(plan, memories):
    if set(plan.banks) != set(memories):
        raise ValueError(f"{plan.path.name}: unexpected bank inventory")
    for name, (decl, read, write) in plan.banks.items():
        m = memories[name]
        lines = (m["source"]["line"], m["read"]["source"]["line"], m["write"]["source"]["line"])
        if (lines != (decl, read, write) or m["kind"] != "ram"
                or m["read"]["mode"] != "read_now" or m["read"]["latency"]):
            raise ValueError(f"{name}: changed ports or misplaced declaration {lines}")


def check_ports(module, memories, initial):
    seen = set()
    for cell in module["cells"].values():
        if not cell["type"].startswith("$mem"):
            continue
        name = cell["parameters"]["MEMID"].lstrip("\\")
        if name in seen or name not in memories:
            raise ValueError(f"duplicate or unexpected storage {name}")
        seen.add(name)
        m = memories[name]
        size = SimpleNamespace(width=m["width"], depth=m["depth"])
        if shape(size, dict(cells={"ram": cell}, ports=module["ports"]), initial):
            raise ValueError(f"{name}: registered read")
        wires = cell["connections"]
        if (wires["RD_EN"] != ["1"] or len(wires["RD_ADDR"]) != m["address_width"]
                or len(wires["WR_ADDR"]) != m["address_width"]):
            raise ValueError(f"{name}: unexpected address or read enable")
    if seen != set(memories) or module.get("memories"):
        raise ValueError("uncollected or missing storage")


def check_gates(module, memories, initial):
    q = set()
    for cell in module["cells"].values():
        if cell["type"].startswith("$mem"):
            raise ValueError("unexpanded array")
        if cell["type"] == "$_DFFE_PP_":
            wires = cell["connections"]
            if wires["C"] != module["ports"]["clk"]["bits"] or len(wires["Q"]) != 1:
                raise ValueError("unexpected data clock or width")
            bit, = wires["Q"]
            if bit in q or type(bit) is not int:
                raise ValueError("aliased or constant state")
            q.add(bit)
    for name, m in memories.items():
        for i in range(m["depth"]):
            wire = module["netnames"][f"xumi${name}${i}"]
            word = set(wire["bits"])
            image = None if initial is None else f"{initial[i]:0{m['width']}b}"
            if (len(word) != m["width"] or not word <= q
                    or wire["attributes"].get("init") != image):
                raise ValueError(f"{name}[{i}]: aliased state or wrong image")
            q -= word
    if q:
        raise ValueError("unexpected extra storage")


def inspect(work, top, owner, memories, initial, code, target):
    rtl = target in ("sv", "v")
    (work / ("dut." + target if rtl else "dut.il")).write_text(code)
    read = yosys_read(target) if rtl else "read_rtlil dut.il"
    collect = "proc; memory_share; memory_collect; opt_clean; " if rtl else ""
    run(work, "yosys", "-q", "-p",
        f"{read}; hierarchy -check -top {top}; design -save source; "
        f"{collect}check -assert; write_json raw.json; design -load source; "
        f"synth -top {top} -flatten -noabc; check -assert; scc -expect 0; "
        "select -assert-none t:$mem*; write_json flat.json", timeout=180)
    module = json.loads((work / "raw.json").read_bytes())["modules"][owner]
    (check_gates if target == "gates" else check_ports)(module, memories, initial)
    flat = json.loads((work / "flat.json").read_bytes())["modules"][top]
    cells = {key: cell for key, cell in flat["cells"].items() if cell["type"] != "$scopeinfo"}
    return mapped(dict(cells=cells))
