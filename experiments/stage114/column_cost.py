"""Trace the flattened 3×5×7 profile cost to independent output cones."""
from functools import cache
import json

from ..stage78lang.replay import call, require
from ..stage92.mask.replay import FORMATS


def columns(module, count):
    drivers = {}
    for cell in module["cells"].values():
        if cell["type"] == "$scopeinfo":
            continue
        ports = cell["connections"]
        output, = ports["Y"]
        require(output not in drivers, output)
        drivers[output] = [ids[0] for pin, ids in ports.items() if pin != "Y"]

    @cache
    def cone(bit):
        if bit not in drivers:
            return set(), 0
        sources = [cone(source) for source in drivers[bit]]
        return ({bit}.union(*(gates for gates, _ in sources)),
                1 + max(depth for _, depth in sources))

    covered = set()

    def cost(bits):
        cells = set().union(*(cone(b)[0] for b in bits))
        require(not cells.intersection(covered), "output groups share gates")
        covered.update(cells)
        return [len(cells), max(cone(b)[1] for b in bits)]

    outputs = module["ports"]
    sums = outputs["sums"]["bits"]
    width = len(sums) // count
    costs = dict(value=cost(outputs["value"]["bits"]), valid=cost(outputs["valid"]["bits"]),
                 columns=[cost(sums[i:i+width]) for i in range(0, len(sums), width)])
    require(covered == drivers.keys(), "unaccounted gates")
    return costs


def trace(work, case, totals):
    # Match the synthesis order used in the public hardware replay.
    result = {}
    for fmt, reader in FORMATS.items():
        call(work, "yosys", "-q", "-p",
             f"{reader} dut.{fmt}; hierarchy -check -top profiles; proc; check -assert; "
             "write_verilog -noattr raw.v; synth -flatten -noabc; check -assert; "
             "scc -expect 0; write_json net.json")
        module = json.loads((work / "net.json").read_text())["modules"]["profiles"]
        result[fmt] = groups = columns(module, case.params["C"])
        counts, depths = zip(groups["value"], groups["valid"], *groups["columns"], strict=True)
        require([sum(counts), max(depths)] == totals[fmt], (fmt, groups))
    return result
