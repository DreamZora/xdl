"""Build one Xumi snapshot and prove the identity of every timed control pin."""
import json
from pathlib import Path
import re
import shutil

from ...stage7a.runner import invoke, success
from ...stage7d.measure import digest
from ...stage10 import FORMATS, ROOT
from ...syntax.verify_rtl import run

HERE = Path(__file__).resolve().parent
SOURCE = ROOT / "examples/async_hierarchy/Stage.xum"
ICG = "sg13g2_lgcp_1"
DFF = "sg13g2_dfrbpq_1"


def compile_design(work, compiler):
    shutil.copyfile(SOURCE, work / SOURCE.name)
    base = (HERE / "board.xumt").read_text()
    command = [compiler, SOURCE.name, "--timing", "board.xumt"]
    scenarios = dict(base=base, gate=base.replace("min 2ns max 3ns", "min -1ns max 11ns", 1),
                     short_high=base.replace("5ns)", "0.25ns)"),
                     short_low=base.replace("5ns)", "9.75ns)"))
    timing = {}
    for scene, text in scenarios.items():
        (work / "board.xumt").write_text(text)
        meta = json.loads(success(invoke(work, command, "--emit", "netmap")))
        timing[scene] = json.loads(success(invoke(work, command, "--emit", "timing")))
        if meta["timing"] != timing[scene]:
            raise ValueError("E_CTRL_INPUT: netmap and Timing IR disagree")
        if scene == "base":
            fixed = meta["definitions"]
            domain, = json.loads(success(invoke(work, command, "--emit", "ir")))["domains"].values()
            reset = domain["reset"]
            if (domain["clock"], domain["edge"], reset["signal"], reset["mode"],
                    reset["active_high"]) != ("c", "rising", "clear_n", "async", False):
                raise ValueError("E_CTRL_INPUT: expected async low clear_n and rising c")
            for fmt in FORMATS:
                (work / f"design.{fmt}").write_text(success(invoke(work, command, "--emit", fmt)))
            reference = meta["definitions"]["Stage"]["signals"]
        if fixed != meta["definitions"]:
            raise ValueError("E_CTRL_INPUT: timing edit changed hardware")
        name = f"{scene}.netmap"
        (work / name).write_text(json.dumps(meta, indent=2)+"\n")
        (work / f"{scene}.xumt").write_text(text)
        verified = json.loads(success(invoke(work, command, "--verify-map", name,
                                            "--verify-v", "design.v", "--verify-rtlil", "design.rtlil")))
        if not verified["ok"] or sorted(verified["verified"]) != ["map", "rtlil", "v"]:
            raise ValueError("E_CTRL_INPUT: unverified artifact")
    (work / "board.xumt").write_text(base)
    # A reset cannot silently be converted to an ordinary Xumi data input.
    (work / "invalid.xumt").write_text(
        "timing for Stage { input clear_n relative rising(c) min 2ns max 3ns }\n")
    bad = invoke(work, command, "--timing", "invalid.xumt", "--emit", "timing")
    if not bad.returncode or "E_TIMING_TARGET" not in bad.stderr or "clear_n" not in bad.stderr:
        raise ValueError("E_CTRL_INPUT: invalid reset declaration was not rejected")
    sources = {p: reference[p]["source"] for p in ("held", "enable", "clear_n", "c")}
    sources.update(driver=reference["held"]["drivers"]["next"]["source"], clock=domain["at"])
    return timing, sources


def bind(module):
    """Bind via D and Q, not enumeration order, and check the full gate cone."""
    bits = {key: p["bits"] for key, p in module["ports"].items()}
    cells = module["cells"]
    gates = [k for k, c in cells.items() if c["type"] == ICG]
    if len(gates) != 1 or len(cells) != 3:
        raise ValueError(f"E_CTRL_BIND: expected one {ICG} and two {DFF}, found {gates}")
    name, = gates
    gate = cells[name]["connections"]
    clk = gate["GCLK"]
    if (gate != dict(CLK=bits["c"], GATE=bits["enable"], GCLK=clk)
            or len(clk) != 1 or type(clk[0]) is not int
            or any(clk[0] in pins for pins in bits.values())):
        raise ValueError("E_CTRL_BIND: wrong gate connections")
    if module["netnames"]["held"]["bits"] != bits["q"] or len(set(bits["q"])) != 2:
        raise ValueError("E_CTRL_BIND: wrong state bits")
    mapping = dict(enable=name)
    for i in range(2):
        pins = dict(CLK=clk, D=[bits["d"][i]], Q=[bits["q"][i]], RESET_B=bits["clear_n"])
        matches = [k for k, c in cells.items() if c["type"] == DFF and c["connections"] == pins]
        if len(matches) != 1:
            raise ValueError(f"E_CTRL_BIND: held[{i}] clock, data or reset changed")
        mapping[f"held[{i}]"] = matches[0]
    if any(not re.fullmatch(r"g[0-9]+", k) for k in mapping.values()):
        raise ValueError("E_CTRL_BIND: unexpected mapped name")
    return mapping


def map_design(work, fmt, typical):
    folder = work / fmt
    folder.mkdir()
    shutil.copyfile(typical, folder / "map.lib")
    reader = "read_verilog ../design.v" if fmt == "v" else "read_rtlil ../design.rtlil"
    head = f"{reader}\nhierarchy -check -top Stage\nproc\nopt\n"
    tail = """techmap
opt
dfflibmap -liberty map.lib
abc -exe yosys-abc -liberty map.lib
clean
rename -enumerate -pattern g%
"""
    for tag, gate in (("ungated", ""), ("mapped", f"clockgate -pos {ICG} GATE:CLK:GCLK -min_net_size 1\n")):
        script = head + gate + tail + f"write_json {tag}.json\nwrite_verilog -noattr -simple-lhs {tag}.v\n"
        (folder / f"{tag}.ys").write_text(script)
        (folder / f"{tag}.log").write_text(run(folder, "yosys", "-s", f"{tag}.ys"))
        module = json.loads((folder / f"{tag}.json").read_text())["modules"]["Stage"]
        if not gate:
            try:
                bind(module)
            except ValueError as exc:
                if not str(exc).startswith("E_CTRL_BIND:"):
                    raise
            else:
                raise ValueError("accepted an ungated netlist")
    mapping = bind(module)
    for model in ("../design.v", "mapped.v"):
        run(folder, "iverilog", "-g2012", "-s", "test", "-o", "test", model, HERE/"check.sv")
        if run(folder, "vvp", "test").strip() != "PASS 11":
            raise ValueError("E_CTRL_FUNCTION: incomplete mapped check")
    return mapping, dict(mapped=digest(folder/"mapped.v"), ungated=digest(folder/"ungated.v"))
