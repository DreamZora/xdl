"""Recover register aliases removed by ABC, only after identical final Yosys JSON."""
import json
import re

from .route import file_hash, run_tool


def trace_synthesis(work):
    start = "read_verilog -sv design.sv board.sv; synth_ecp5 -top board -run "
    # Stop just after the FF technology mapping, before abc9 drops wire aliases.
    before = start + ":map_luts; blackbox =A:whitebox; proc; write_json pre_luts.json"
    run_tool(work, "before.log", ["yosys", "-p", before])
    # Enable logging for the naming step only. No attributes enter the measured graph.
    debug = (start + ":check; debug autoname; hierarchy -check; stat; check -noinit; "
             "blackbox =A:whitebox; write_json debug.json")
    run_tool(work, "dbg.log", ["yosys", "-p", debug])
    if file_hash(work/"debug.json") != file_hash(work/"mapped.json"):
        raise ValueError("diagnostic synthesis changed the netlist")


def attach(work, data):
    if file_hash(work/"debug.json") != data["hashes"]["mapped.json"]:
        raise ValueError("unrelated autoname evidence")
    report = (work/"dbg.log").read_text()
    rename = {new: old for old, new in re.findall(r"^Rename cell (\S+) in board to (\S+)\.$", report, re.M)}
    prior = json.loads((work/"pre_luts.json").read_bytes())["modules"]["board"]
    for name, item in data["endpoints"].items():
        key = rename[name]
        ff = prior["cells"][key]
        if ff["type"] != "TRELLIS_FF" or item["source"] not in ff["attributes"]["src"].split("|"):
            raise ValueError("inconsistent FF names before and after mapping")
        bit, = ff["connections"]["Q"]
        aliases = {n: dict(bit=v["bits"].index(bit), src=v["attributes"]["src"])
                   for n, v in prior["netnames"].items()
                   if n.startswith("mcu.") and bit in v["bits"]
                   and v["attributes"].get("src", "").startswith("design.sv:")}
        item.update(raw=key, prior=aliases)
    data["trace"] = {f: file_hash(work/f) for f in ("pre_luts.json", "debug.json")}
