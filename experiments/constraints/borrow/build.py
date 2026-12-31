"""Cross-check the Xumi latch, both exports, the mapped pins and Liberty behavior."""

import json
from pathlib import Path
import shutil

from ...project_manifest.targets import resolve
from ...stage7a.runner import check_ports, invoke, success
from ...stage7d.measure import digest
from ...stage10 import FORMATS, PROJECT, ROOT
from ...stage10.build import libraries
from ...syntax.verify_rtl import run

HERE = Path(__file__).resolve().parent
TOP = "Transparent"
CELLS = {"high": ("sg13g2_dlhq_1", "GATE"), "low": ("sg13g2_dllrq_1", "GATE_N")}


def targets(folder):
    # Share only the existing pinned device, input slew, load and version.
    # The adder's cell and single-edge SDC adapter do not describe a latch.
    project = resolve(PROJECT)
    models = libraries(folder, project.device.config)
    config = project.toolchain.config
    if (config["sta_version"], config["input_transition_ns"], config["output_load_pf"]) != (
            "2.0.17", "0.1", "0.05"):
        raise ValueError("different reference tool, slew or load")
    return models, project.device.config["map_corner"]


def trace(level):
    active = int(level == "high")
    # Do not toggle D on the closing edge. Explicitly check the initial X.
    return [(int(g == active), d, q) for g, d, q in [
        (0, 1, None), (1, 1, 1), (1, 0, 0), (1, 1, 1), (0, 1, 1),
        (0, 0, 1), (1, 0, 0), (0, 0, 0), (0, 1, 0),
    ]]


def export(work, binary, level):
    src = level + ".xum"
    shutil.copyfile(ROOT/"examples/clocks"/src, work/src)
    command = [binary, src]
    rows = trace(level)
    (work/"levels.jsonl").write_text("".join(json.dumps(dict(inputs=dict(gate=g, d=d),
                                                           expect=dict(q=q)))+"\n" for g, d, q in rows))
    result = success(invoke(work, command, "--events", "levels.jsonl"))
    records = [json.loads(x) for x in result.splitlines()]
    expected = [dict(after=dict(q=q), event=i) for i, (_, _, q) in enumerate(rows, 1)]
    if records != expected+[dict(engine="interpreter", status="ok", checked=len(rows), events=len(rows))]:
        raise ValueError(f"{level}: unexpected explicit-event replay")

    def read(kind):
        return json.loads(success(invoke(work, command, "--emit", kind)))

    ir = read("ir")
    source = read("netmap")
    follow = source["definitions"][TOP]["signals"]["q"]["drivers"]["follow"]
    if (ir["latch"]["gate"] != "gate" or ir["latch"]["high"] != (level == "high")
            or follow["references"] != ["d"] or source["sources"] != {src: digest(work/src)}):
        raise ValueError("wrong gate polarity, data connection or source")
    timing = read("timing")
    if (timing["clocks"] or timing["sta"] != "not_run"
            or set(timing["unconstrained_io"]) != {"d", "q", "gate"}):
        raise ValueError("changed L0 behavior, review the external SDC boundary")
    (work/"map.json").write_text(json.dumps(source))
    for fmt in FORMATS:
        success(invoke(work, command, "--emit", fmt, "-o", "design."+fmt))
    verified = json.loads(success(invoke(work, command, "--verify-map", "map.json",
                                         "--verify-v", "design.v", "--verify-rtlil", "design.rtlil")))
    if verified != dict(ok=True, top=TOP, verified=["map", "rtlil", "v"]):
        raise ValueError("incomplete map verification")
    return dict(source=src, sha256=digest(work/src), events=len(rows), gate=ir["latch"]["at"],
                driver=follow["source"], unconstrained=timing["unconstrained_io"])


def check_pins(level, module, mapped):
    check_ports(module, dict(gate=1, d=1), dict(q=1))
    if len(module["cells"]) != 1:
        raise ValueError("expected exactly one state element")
    (name, item), = module["cells"].items()
    ports = {k: v["bits"] for k, v in module["ports"].items()}
    if len({bits[0] for bits in ports.values()}) != 3:
        raise ValueError("ambiguous port aliases")
    pins = dict(D=ports["d"], Q=ports["q"])
    if mapped:
        cell, gate = CELLS[level]
        pins[gate] = ports["gate"]
        if level == "low":
            pins["RESET_B"] = ["1"]
        if item["type"] != cell or name != "slot0":
            raise ValueError(f"{name}: expected {cell}, got {item['type']}")
    else:
        pins["EN"] = ports["gate"]
        params = item["parameters"]
        if (item["type"] != "$dlatch" or int(params["WIDTH"], 2) != 1
                or int(params["EN_POLARITY"], 2) != int(level == "high")):
            raise ValueError(f"{name}: expected a one-bit {level} latch")
    if item["connections"] != pins:
        raise ValueError(f"{name}: expected {pins}, got {item['connections']}")


def simulate(folder, level, design):
    expected = []
    body = ["module tb; reg gate, d; wire q; Transparent dut(gate,d,q); initial begin"]
    for g, d, q in trace(level):
        body.append(f'{{gate,d}} = 2\'b{g}{d}; #1; $display("%b", q);')
        expected.append("x" if q is None else str(q))
    (folder/"tb.v").write_text("\n".join(body + ["end endmodule\n"]))
    run(folder, "iverilog", "-g2001", "-s", "tb", "-o", "sim", design, "tb.v")
    observed = run(folder, "vvp", "sim").splitlines()
    if observed != expected:
        raise ValueError(f"{level}: {design} expected {expected}, got {observed}")


def map_design(work, level, fmt, typical):
    folder = work/fmt
    folder.mkdir()
    shutil.copyfile(typical, folder/"map.lib")
    shutil.copyfile(HERE/"latch_map.v", folder/"tech.v")
    if fmt == "v":
        simulate(folder, level, "../design.v")
        load = "read_verilog ../design.v; proc"
    else:
        load = "read_rtlil ../design.rtlil"
    script = (f"read_liberty -lib map.lib; {load}; opt_clean; hierarchy -check -top {TOP}; "
              "write_json raw.json; techmap -map tech.v; opt_clean; rename -enumerate -pattern slot%; "
              f"hierarchy -check -top {TOP}; check -assert; write_json cell.json; "
              "write_verilog -noexpr -noattr mapped.v")
    run(folder, "yosys", "-q", "-p", script)
    for kind in ("raw", "cell"):
        module = json.loads((folder/f"{kind}.json").read_bytes())["modules"][TOP]
        check_pins(level, module, kind == "cell")
    run(folder, "yosys", "-q", "-p", "read_liberty -ignore_miss_func -ignore_miss_dir map.lib; "
        f"read_verilog mapped.v; hierarchy -check -top {TOP}; write_verilog -noattr model.v")
    simulate(folder, level, "model.v")
    return dict(input_sha256=digest(work/("design."+fmt)), netlist_sha256=digest(folder/"mapped.v"),
                cell=CELLS[level][0], gate="slot0/"+CELLS[level][1], model_events=len(trace(level)))
