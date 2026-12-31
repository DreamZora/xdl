"""Three ways to state the same two primary clocks; independent rejection tests."""
import json
from pathlib import Path
import subprocess

from experiments.stage57sta.reference import require

DESIGN = Path("examples/stage61")
BOARD = Path("examples/stage63")
SPEC = (BOARD/"budgets.xumt").read_text()
SOURCES = ("attribute", "module", "file")
CIRCUIT = (DESIGN/"EventMeter.xum").read_text()


def inputs(work, name):
    work.mkdir()
    text = CIRCUIT
    if name in ("attribute", "merged"):
        text = text.replace("in tx_clk: clock, in rx_clk: clock",
                            "in tx_clk: clock @period(10000ps), in rx_clk: clock @period(0.02us)")
    if name in ("module", "merged"):
        text = text.replace("    domain tx", "    timing { clock tx_clk = 100MHz clock rx_clk = 50MHz }\n"
                                            "    domain tx")
    if name in ("attribute", "module"):
        budgets = "\n".join(line for line in SPEC.splitlines() if not line.startswith("    clock "))+"\n"
    elif name == "setup":
        budgets = SPEC.replace("100ps max 0.2ns", "100ps max 10ns")
    elif name == "hold":
        budgets = SPEC.replace("-0.05ns", "-1.5ns")
    elif name == "missing":
        budgets = "\n".join(line for line in SPEC.splitlines() if "input offer" not in line)+"\n"
    else:
        budgets = SPEC
    (work/"EventMeter.xum").write_text(text)
    (work/"board.xumt").write_text(budgets)
    return [work/"EventMeter.xum", "--lib", DESIGN/"Toggle.xum", "--timing", work/"board.xumt"]


def validate(folder, name):
    timing = json.loads((folder/"design.timing").read_bytes())
    require(timing["sta"] == "not_run" and timing["clock_relations"] == "unverified"
            and not timing["unconstrained_io"] and not timing["unconstrained_clocks"], name)
    require([(b["instance"], b["port"], b["root_port"]) for b in timing["clock_bindings"]]
            == [("EventMeter.link", pin, pin) for pin in ("rx_clk", "tx_clk")], "changed clock binding")
    expected = SOURCES if name == "merged" else (name,) if name in SOURCES else ("file",)
    clocks = {}
    for row in timing["clocks"]:
        pin = row["port"]
        kinds = tuple(s["kind"] for s in row["sources"])
        require(kinds == expected, (name, pin, kinds))
        for source in row["sources"]:
            path = Path(source["file"])
            line = path.read_text().splitlines()[source["line"]-1]
            col = source["column"]-1
            require(line[col:].startswith("@period" if source["kind"] == "attribute" else "clock "+pin),
                    (name, pin, source))
        clocks[pin] = [row[f"{key}_ns"] for key in ("period", "rise", "fall")]
    require(clocks == {"tx_clk": ["10", "0", "5"], "rx_clk": ["20", "0", "10"]}
            and len(timing["clocks"]) == 2, clocks)
    resets = {b["port"]: [b["clock"], b["register_bits"], b["min_ns"], b["max_ns"]]
              for b in timing["io_budgets"] if b.get("reset")}
    require(resets == {"rx_rst": ["rx_clk", 6, "1/10", "1/5"],
                       "tx_rst": ["tx_clk", 6, "1/10", "10" if name == "setup" else "1/5"]}, resets)
    return list(expected)


def failures(work, compiler, project):
    results = {}
    bad = work/"changed.xumt"
    for key, body, code, detail in (
            ("period", "clock tx_clk = 10.000001ns", "E_TIMING_CONFLICT", "10000001/1000000ns"),
            ("phase", "clock rx_clk = period(20ns,rise=1ns,fall=10ns)", "E_TIMING_CONFLICT", "rise 1ns"),
            ("unit", "clock tx_clk = period(100MHz)", "E_TIMING_UNIT", "MHz"),
            ("target", "clock offer = 100MHz", "E_TIMING_TARGET", "EventMeter.offer"),
            ("reset", "reset tx_rst relative rising(rx_clk) min 100ps max 0.2ns", "E_TIMING_TARGET",
             "relative to rising(tx_clk)"),
            ("input", "input offer relative rising(tx_clk) min 0.1ns max 0.201ns", "E_TIMING_CONFLICT",
             "201/1000ns")):
        bad.write_text("timing for EventMeter { "+body+" }\n")
        errors = []
        for files in ((project[-1], bad), (bad, project[-1])):
            result = subprocess.run([compiler, *project[:-2], "--timing", files[0], "--timing", files[1],
                                     "--emit", "timing"], capture_output=True, text=True, timeout=10)
            message = result.stderr.strip()
            require(result.returncode == 1 and not result.stdout and code in message and detail in message
                    and f"{bad}:1:" in message, (key, message))
            errors.append(message)
        require(errors[0] == errors[1], (key, errors))
        results[key] = errors[0].replace(str(work)+"/", "")
    return results
