"""Measure one explicitly selected output at the whole design root."""

from collections import Counter
from graphlib import TopologicalSorter
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory


def combinational_depth(cells):
    """One level per combinational cell. Treat flops and latches as path boundaries."""
    driver = {}
    inputs = {}
    for name, cell in cells.items():
        inputs[name] = []
        for pin, bits in cell["connections"].items():
            direction = cell["port_directions"][pin]
            if direction == "output":
                driver.update((b, name) for b in bits if isinstance(b, int))
            elif direction == "input":
                inputs[name].extend(bits)
            else:
                raise ValueError(f"unsupported pin direction on {name}.{pin}")
    edges = {name: {driver[b] for b in bits if b in driver}
             for name, bits in inputs.items()}
    levels = {}
    for name in TopologicalSorter(edges).static_order():
        levels[name] = 1 + max((levels[p] for p in edges[name]), default=0)
    return max(levels.values(), default=0)


def mapped_counts(cells, estimate):
    flops = latches = 0
    logic = {}
    histogram = Counter()
    for name, cell in cells.items():
        kind = cell["type"]
        if kind == "$scopeinfo":
            continue
        if not kind.startswith("$_"):
            raise ValueError(f"unexpected post-synthesis cell {name}: {kind}")
        histogram[kind] += 1
        if "DFF" in kind:
            flops += len(cell["connections"]["Q"])
        elif "LATCH" in kind:
            latches += len(cell["connections"]["Q"])
        else:
            logic[name] = cell
    return dict(flops=flops, latches=latches, comb_cells=len(logic),
                comb_levels=combinational_depth(logic), histogram=dict(histogram),
                state_minus_estimate=flops + latches - estimate["state_bits"])


def raw_counts(cells, report, target):
    banks = {}
    multipliers = 0
    for cell in cells.values():
        if cell["type"] == "$mul":
            multipliers += 1
        if cell["type"] != "$mem_v2":
            continue
        params = cell["parameters"]
        name = params["MEMID"].lstrip("\\")
        if name in banks:
            raise ValueError(f"duplicate memory name after flattening: {name}")
        banks[name] = {k: int(params[p], 2) for k, p in [
            ("width", "WIDTH"), ("depth", "SIZE"),
            ("read_ports", "RD_PORTS"), ("write_ports", "WR_PORTS")]}
    expected = {}
    if target != "gates":
        for path, key in report["paths"].items():
            for name, item in report["definitions"][key]["items"].items():
                if item["kind"] in ("ram", "rom"):
                    local = f"{path}.{name}".split(".", 1)[1]
                    expected[local] = dict(width=item["width"], depth=item["depth"],
                                           read_ports=1, write_ports=int(item["writable"]))
    mismatches = {k: dict(expected=expected.get(k), observed=banks.get(k))
                  for k in expected.keys() | banks.keys() if expected.get(k) != banks.get(k)}
    status = "different" if mismatches else ("expanded" if target == "gates" else "matched")
    return dict(multipliers=multipliers, banks=banks, bank_check=status, bank_mismatches=mismatches,
                storage_bits=sum(b["width"] * b["depth"] for b in banks.values()),
                read_ports=sum(b["read_ports"] for b in banks.values()),
                write_ports=sum(b["write_ports"] for b in banks.values()))


def measure(yosys, target, art, report):
    top = art["netmap"]["definitions"][report["top"]][target]["name"].strip().lstrip("\\")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]*", top):
        raise ValueError(f"unsupported Yosys top name: {top!r}")
    if target in ("sv", "v"):
        read = "read_verilog " + ("-sv " if target == "sv" else "") + "dut"
        collect = "opt; memory_share; memory_collect; opt_clean"
    else:
        read = "read_rtlil dut"
        collect = "select *"
    # An in-process design restore does not reset every optimization input.
    start = f"{read}; hierarchy -check -top {top}; "
    inspect = start + f"proc; check -assert; flatten; {collect}; check -assert; write_json raw.json"
    script = (start + f"synth -top {top} -flatten -noabc; check -assert; scc -expect 0; "
              "select -assert-none t:$mem*; write_json mapped.json")
    with TemporaryDirectory(prefix="xumi-resources-") as tmp:
        work = Path(tmp)
        (work / "dut").write_bytes(art[target].encode())
        warnings = []
        for phase, commands in (("inspect", inspect), ("synth", script)):
            result = subprocess.run([yosys, "-q", "-p", commands], cwd=work, capture_output=True,
                                    text=True, timeout=120)
            if result.returncode:
                raise ValueError(f"Yosys {target} {phase} failed ({result.returncode}): {result.stderr.strip()}")
            warnings.extend(result.stderr.splitlines())

        def load(filename):
            modules = json.loads((work / filename).read_bytes())["modules"]
            if set(modules) != {top}:
                raise ValueError(f"expected flattened {top}, got {sorted(modules)}")
            return modules[top]["cells"]

        return dict(top=top, command=script, inspect_command=inspect, warnings=warnings,
                    raw=raw_counts(load("raw.json"), report, target),
                    mapped=mapped_counts(load("mapped.json"), report["estimate"]))
