"""Independent pin, clock and logical mailbox requirements, not a physical STA report."""

import json
from pathlib import Path
from shutil import copyfile

from experiments.stage78lang.replay import call, require
from .oracle import INPUTS, OUTPUTS


HERE = Path(__file__).resolve().parent
HOST_PROBES = {"s2_dispatched", "s2_waiting", "s2_returning"}


def check_pins(report, periods):
    require(not report["unconstrained_io"] and not report["unconstrained_clocks"], report)
    require({c["port"]: int(c["period_ns"]) for c in report["clocks"]} ==
            dict(zip(("clk", "s2_clk"), periods)), report["clocks"])
    pins = {item["port"]: item for item in report["io_budgets"]}
    require(set(pins) == (set(INPUTS) | set(OUTPUTS)) - {"clk", "s2_clk"}, pins)
    for name, pin in pins.items():
        remote = name.startswith("s2_") and name not in HOST_PROBES
        require(pin["clock"] == ("s2_clk" if remote else "clk") and pin["edge"] == "rising", pin)
        require(pin["direction"] == ("input" if name in INPUTS else "output"), pin)
        require(pin["width"] == (INPUTS | OUTPUTS)[name], pin)
        require(pin["min_ns"] == ("1/10" if name in INPUTS else "-1/10")
                and pin["max_ns"] == "1", pin)
    for pin, bits in (("rst", 523), ("s2_rst", 39)):
        item = pins[pin]
        require(item["reset"] and item["active_high"] and item["register_bits"] == bits
                and item["clocked_memories"] == 2, item)
    local = ("queue0", "queue1", "mux0", "mux1", "mux2", "bank0", "bank1", "bank2")
    bindings = {f"fabric.{path}.clk": "clk" for path in local}
    bindings.update({
        "fabric.bank2.remote_clk": "s2_clk",
        "fabric.bank2.target.clk": "s2_clk",
        "fabric.bank2.request.clk_src": "clk",
        "fabric.bank2.request.clk_dst": "s2_clk",
        "fabric.bank2.response.clk_src": "s2_clk",
        "fabric.bank2.response.clk_dst": "clk",
    })
    actual = {f"{b['instance']}.{b['port']}": b["root_port"] for b in report["clock_bindings"]}
    require(actual == bindings, (actual, bindings))
    return dict(ports=len(pins), bits=sum(p["width"] for p in pins.values()), clocks=len(bindings))


def check_timing(work, box, args):
    for name in ("pins.xdlt", "bus_fast.xdlt", "device_fast.xdlt", "ports.json"):
        copyfile(HERE/name, work/name)
    memory = json.loads(call(work, *box, "memory", *args, "--check", "ports.json"))
    require(memory["checked"] == 2 and memory["status"] == "matched", memory)
    logic = json.loads(call(work, *box, *args, "--emit", "ir"))["definitions"]
    stages = 0
    for width in (73, 33):
        chains = logic[f"io$handoff$$mailbox$W${width}"]["sync_level"]
        require({key: item["source"] for key, item in chains.items()}
                == {"confirmed": "acknowledge", "visible": "request"}, chains)
        for item in chains.values():
            require(len(set(item["stages"])) == 2, item)
            stages += 2
    budget = (work/"pins.xdlt").read_text().splitlines()
    (work/"missing.xdlt").write_text("\n".join(line for line in budget
                                               if "output s2_ack " not in line) + "\n")
    results = dict(sync_bits=stages, storage_bits=73+33)
    for mode, periods in (("bus_fast", (20, 50)), ("device_fast", (50, 20))):
        cmd = [*box, *args, "--emit", "timing", "--timing", f"{mode}.xdlt", "--timing"]
        fault = json.loads(call(work, *cmd, "missing.xdlt"))
        require(fault["unconstrained_io"] == ["s2_ack"], fault["unconstrained_io"])
        report = json.loads(call(work, *cmd, "pins.xdlt"))
        results[mode] = check_pins(report, periods) | dict(omitted=fault["unconstrained_io"])
    return results
