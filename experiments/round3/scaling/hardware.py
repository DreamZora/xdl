"""Exercise the exact elaborated artifacts measured by the report experiment."""
from collections import Counter
import json

from ...stage7a.runner import check_ports
from ...stage8b.system_hw.bench import bench
from ...syntax.check import packed
from ...syntax.verify_rtl import check_language, run, write_dut, yosys_read
from ...round2.resources.report import TARGETS


def word(value, width):
    if isinstance(value, int):
        return format(value, f"0{width}b")
    return "".join(str(value["value"] >> k & 1) if value["known"] >> k & 1 else "x"
                   for k in reversed(range(width)))


def compare(ports, rows, trace):
    lines = iter(trace.splitlines())
    first = None
    for n, row in enumerate(rows, 1):
        for phase in ("before", "after"):
            if row[phase] is None:
                continue
            bits = next(lines, "")
            if len(bits) != sum(ports.outputs.values()) or set(bits)-set("01x"):
                raise ValueError(f"malformed simulation at {n} {phase}: {bits}")
            for key, width in ports.outputs.items():
                got, bits = bits[:width], bits[width:]
                want = word(row[phase][key], width)
                if got != want and first is None:
                    first = (n, phase, key, want, got)
    if list(lines) != ["PASS"]:
        raise ValueError("missing completion")
    return first


def count(work, ports, target):
    raw = json.loads((work / "raw.json").read_text())["modules"]
    mapped = json.loads((work / "mapped.json").read_text())["modules"]
    check_ports(raw[ports.name], ports.inputs, ports.outputs)
    check_ports(mapped[ports.name], ports.inputs, ports.outputs)
    values = dict(raw_flops=0, raw_memory_bits=0, raw_read_ports=0, raw_write_ports=0)
    for unit in raw.values():
        for cell in unit["cells"].values():
            kind = cell["type"]
            if "DFF" in kind.upper():
                values["raw_flops"] += len(cell["connections"]["Q"])
            if kind == "$mem_v2":
                p = cell["parameters"]
                values["raw_memory_bits"] += int(p["WIDTH"], 2)*int(p["SIZE"], 2)
                values["raw_read_ports"] += int(p["RD_PORTS"], 2)
                values["raw_write_ports"] += int(p["WR_PORTS"], 2)
    kinds = Counter(v["type"] for v in mapped[ports.name]["cells"].values())
    ff = sum(n for k, n in kinds.items() if "DFF" in k)
    values.update(mapped_flops=ff, mapped_logic=sum(kinds.values())-ff-kinds["$scopeinfo"])
    if ports.name == "ScaleLog":
        shared = json.loads((work / "shared.json").read_text())["modules"][ports.name]
        logical = sum(int(cell["parameters"]["WR_PORTS"], 2)
                      for cell in shared["cells"].values() if cell["type"] == "$mem_v2")
        values["shared_write_ports"] = logical
        stores = target != "gates"
        if (values["raw_memory_bits"] != 128*stores or values["raw_read_ports"] != stores
                or logical != stores or values["raw_write_ports"] !=
                {"sv": 8, "v": 8, "rtlil": 1, "gates": 0}[target]):
            raise ValueError(f"invalid ring storage {values}")
    return values


def replay(work, ports, rows, artifacts, fault=None, *, fixed_mask=False):
    inputs, text = bench(ports, len(rows))
    (work / "tb.v").write_text(text)
    (work / "pins.bin").write_text("".join(packed(inputs, r["inputs"])+"\n" for r in rows))
    checks = {}
    for target in TARGETS:
        if target in ("sv", "v"):
            write_dut(work, artifacts[target], target)
            source, raw = yosys_read(target)+"; proc; opt_clean; memory_collect", f"dut.{target}"
            convert = ""
        else:
            (work / "dut.il").write_text(artifacts[target])
            source, raw = "read_rtlil dut.il", "raw.v"
            convert = "write_verilog -noattr raw.v;"
        script = (f"{source}; hierarchy -top {ports.name} -check; check -assert; write_json raw.json; "
                  "design -save raw; memory_share; memory_collect; write_json shared.json; design -load raw; "
                  f"{convert} synth -top {ports.name} -flatten -noabc; check -assert; scc -expect 0; "
                  "select -assert-none t:$mem*; write_json mapped.json; write_verilog -noattr mapped.v")
        run(work, "yosys", "-q", "-p", script, timeout=90)
        if convert:
            check_language(work, "v", "raw")
        check_language(work, "v", "mapped")
        measured = count(work, ports, target)
        for key, path in (("raw_first", raw), ("mapped_first", "mapped.v")):
            lang = "-g2012" if path.endswith(".sv") else "-g2001"
            run(work, "iverilog", lang, "-s", "tb", "-o", "sim", path, "tb.v")
            first = compare(ports, rows, run(work, "vvp", "sim", timeout=90))
            expected = fault
            if fixed_mask and key == "mapped_first":
                # Preserve the pre-registered failure. A permanently disabled
                # lane folds to zero before the first masked write is visible.
                expected = (2, "after", "history", "xxxxxxxx", "xxxx0xxx")
                measured["mapped_matches_prediction"] = False
            if first != expected:
                raise ValueError(f"{target} {key}: {first}, expected {expected}")
            if fault:
                measured[key] = first
        checks[target] = measured
    return checks
