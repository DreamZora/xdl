"""Compare named two-flop synchronizers in Xumi IR and a flat Yosys JSON module."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re

from experiments.stage8c.structure import require


def registers(module):
    """Keep per-bit (D, clock, edge, reset, polarity, initial state), and count all loads."""
    state, loads = {}, Counter()
    for port in module["ports"].values():
        if port["direction"] == "output":
            loads.update(port["bits"])
    for cell in module["cells"].values():
        pins = cell["connections"]
        for name, bits in pins.items():
            if cell["port_directions"][name] == "input":
                loads.update(bits)
        if cell["type"] == "$adff":
            params = cell["parameters"]
            control = (pins["CLK"], bool(int(params["CLK_POLARITY"], 2)),
                       pins["ARST"], bool(int(params["ARST_POLARITY"], 2)))
            initial = params["ARST_VALUE"][::-1]
        elif match := re.fullmatch(r"\$_DFF_([PN])([PN])([01])_", cell["type"]):
            control = (pins["C"], match[1] == "P", pins["R"], match[2] == "P")
            initial = match[3]
        else:
            continue
        for q, d, value in zip(pins["Q"], pins["D"], initial, strict=True):
            require(q not in state, f"Q={q}: multiple drivers")
            state[q] = (d, *control, value)
    return state, loads


def check(ir, modules):
    """Require direct drives *and* exclusive first-stage use, not just attribute names."""
    require(set(modules) == {ir["module"]} and ir["sync_level"], "expected flat IR with synchronizers")
    module = modules[ir["module"]]
    state, loads = registers(module)
    nets = module["netnames"]
    seen = set()

    def bits(name, marked=False):
        require(name in nets, f"{name}: missing net")
        port = nets[name]
        if marked:
            require(port["attributes"].get("ASYNC_REG") == "TRUE", f"{name}: missing ASYNC_REG")
        return port["bits"]

    def pairs(name, at, incoming, meta, final, controls):
        label = f"{ir['source']}:{at['line']}:{at['column']} {name}"
        for i, (data, first, second) in enumerate(zip(incoming, meta, final, strict=True)):
            for q, d in ((first, data), (second, first)):
                require(q not in seen and q in state, f"{label}[{i}]: missing or reused flop Q={q}")
                keys = ("data", "clock", "rising", "reset", "active_high", "reset_value")
                for key, want, got in zip(keys, (d, *controls), state[q], strict=True):
                    require(want == got, f"{label}[{i}] Q={q}: expected {key}={want}, got {got}")
                seen.add(q)
            require(loads[first] == 1, f"{label}[{i}]: first stage has {loads[first]} loads")

    active = {}
    for domain, info in ir["domains"].items():
        reset = info["reset"]
        require(reset["mode"] == "async_sync" and reset["release_stages"] == 2,
                f"{domain}: expected async_sync and two-stage release")
        clk = (bits(info["clock"]), info["edge"] == "rising")
        name = f"xumi${domain}$release"
        release = bits(name, marked=True)
        require(len(release) == 2 and bits(f"xumi${domain}$reset") == release[1:],
                f"{name}: wrong release tap")
        pairs(name, info["at"], ["0"], release[:1], release[1:],
              (*clk, bits(reset["signal"]), reset["active_high"], "1"))
        active[domain] = (*clk, release[1:], True, "0")

    for name, sync in ir["sync_level"].items():
        first, second = sync["stages"]
        signal = ir["signals"][name]
        data = bits(sync["source"])
        require(len(data) == signal["width"] and second == name, f"{name}: invalid chain")
        pairs(name, signal["at"], data, bits(first, marked=True), bits(second, marked=True),
              active[signal["domain"]])
    return {"pairs": len(seen)//2, "verified_flops": len(seen)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ir", type=Path, help="xumi --emit ir")
    parser.add_argument("netlist", type=Path, help="Yosys write_json after proc or synth")
    args = parser.parse_args()
    try:
        report = check(json.loads(args.ir.read_text()), json.loads(args.netlist.read_text())["modules"])
    except (KeyError, ValueError, OSError) as exc:
        parser.exit(1, f"CDC inspection failed: {exc}\n")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
