"""Host-side YADAN checks. xumi produces all hardware directly from the .xum files."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BLINK = ROOT / "examples/blink/compare/Blink.xum"
SERIAL = ROOT / "examples/r8/SerialTx.xum"
TOPS = ("yadan_blink", "yadan_monitor")

# Public board wiring, separate from the proposed .pins.json assignments.
# Each tuple names the pad, bank, signal direction and type in the hardware IR.
PADS = {
    "clk": ("P34", 3, "input", "clock"),
    "key_n": ("P50", 5, "input", "reset"),
    "led": ("P23", 3, "output", "bit"),
    "rx": ("P54", 5, "input", "bit"),
    "tx": ("P52", 5, "output", "bit"),
}
PORTS = {"yadan_blink": {"clk", "key_n", "led"},
         "yadan_monitor": {"clk", "key_n", "rx", "tx"}}
# Total ticks, number of observations (including stopped-clock resets).
COVERAGE = {"Blink": (24_000_002, 12_000_001),
            "yadan_blink": (36_000_011, 18_000_007),
            "yadan_monitor": (265_013, 132_508)}


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def run(*args, cwd=ROOT, status=0):
    result = subprocess.run(args, cwd=cwd, text=True, capture_output=True, timeout=600)
    if result.returncode != status:
        raise RuntimeError(f"{args} exited {result.returncode}:\n{result.stderr}\n{result.stdout}")
    return result


def read_json(path):
    def unique(pairs):
        data = dict(pairs)
        require(len(data) == len(pairs), f"duplicate key in {path}")
        return data
    return json.loads(path.read_text(), object_pairs_hook=unique)


def bindings(board, assignments, ir):
    require(board["board"] == "YADAN v1.0.1", "board")
    require(board["reserved"] == {"P8": "DONE"}, "reserved")
    require(board["vccio_mv"] == {"3": 3300, "5": 3300}, "supply")
    require(set(board["bindings"]) == set(PADS), "wiring")
    for name, (pad, bank, _, _) in PADS.items():
        binding = board["bindings"][name]
        require(binding["pin"] == pad and binding["bank"] == bank, "wiring")
    nets = board["bindings"]
    require(nets["led"]["active_level"] == 1 and nets["key_n"]["active_level"] == 0
            and nets["tx"]["idle_level"] == nets["rx"]["idle_level"] == 1, "polarity")
    require(nets["clk"]["frequency_hz"] == 24_000_000, "frequency")
    for top, constraints in assignments.items():
        require(constraints["part"] == board["part"] == "EG4S20NG88", "part")
        require(constraints["package"] == board["package"] == "QFN88", "package")
        pins = constraints["pins"]
        signals = {k: s for k, s in ir[top]["signals"].items() if s["direction"]}
        require(set(signals) == set(pins) == PORTS[top], "ports")
        require(len(set(pins.values())) == len(pins), "collision")
        for name, pad in pins.items():
            require(pad not in board["reserved"], "reserved")
            require(pad == nets[name]["pin"], "connection")
            require((signals[name]["direction"], signals[name]["type"]) == PADS[name][2:], "role")


def check_pins(ir):
    board = read_json(HERE / "yadan.json")
    pins = {top: read_json(HERE / f"{top}.pins.json") for top in TOPS}
    rejected = {}
    for fault, reason in (
        ("other_part", "part"), ("other_package", "package"), ("other_pcb", "board"),
        ("other_gclk", "connection"), ("other_key", "connection"), ("done", "reserved"),
        ("other_led", "connection"), ("swap_uart", "connection"), ("missing", "ports"),
        ("shared", "collision"), ("bank", "wiring"), ("vccio", "supply"), ("level", "polarity"),
    ):
        b, p = deepcopy((board, pins))
        lamp, monitor = p["yadan_blink"], p["yadan_monitor"]["pins"]
        match fault:
            case "other_part": lamp["part"] = "EG4A20NG88"
            case "other_package": lamp["package"] = "BG256"
            case "other_pcb": b["board"] = "YADAN v1.0.0"
            case "other_gclk": lamp["pins"]["clk"] = "P35"
            case "other_key": lamp["pins"]["key_n"] = "P51"
            case "done": lamp["pins"]["led"] = "P8"
            case "other_led": lamp["pins"]["led"] = "P2"
            case "swap_uart": monitor["rx"], monitor["tx"] = monitor["tx"], monitor["rx"]
            case "missing": del monitor["rx"]
            case "shared": monitor["tx"] = monitor["rx"]
            case "bank": b["bindings"]["tx"]["bank"] = 3
            case "vccio": b["vccio_mv"]["5"] = 1800
            case "level": b["bindings"]["led"]["active_level"] = 0
        try:
            bindings(b, p, ir)
        except ValueError as exc:
            require(str(exc) == reason, (fault, exc))
            rejected[fault] = reason
        else:
            raise ValueError(f"missed {fault}")
    bindings(board, pins, ir)
    return {"board": board, "assignments": pins, "rejected": rejected}


def design(top):
    if top == "Blink":
        return [BLINK, "-P", "CLK_HZ=24000000", "-P", "BLINK_HZ=2"]
    return [HERE / f"{top}.xum"] + (["--lib", SERIAL] if top == "yadan_monitor" else [])


def timing(top):
    return ["--timing", HERE / f"{top}.xumt"]


def inspect(xumi, top):
    cmd = [xumi, *design(top), *timing(top), "--emit"]
    report = json.loads(run(*cmd, "timing").stdout)
    require(report["level"] == "L0" and report["sta"] == "not_run", report)
    clock, = report["clocks"]
    rule, = report["requirements"]
    require(clock["port"] == rule["port"] == "clk" and clock["period_ns"] == "125/3"
            and clock["frequency_hz"] == rule["expected_hz"] == "24000000"
            and not report["unconstrained_clocks"], report)
    graph = json.loads(run(*cmd, "ir").stdout)
    root = graph["definitions"][graph["top"]] if "definitions" in graph else graph
    require(root["module"] == top, root["module"])
    domain, = root["domains"].values()
    reset = domain["reset"]
    require(domain["clock"] == "clk" and domain["edge"] == "rising", domain)
    if top == "Blink":
        require(reset["signal"] == "rst" and reset["active_high"] and reset["mode"] == "sync", reset)
    else:
        require(reset["signal"] == "key_n" and not reset["active_high"]
                and reset["mode"] == "async_sync" and reset["release_stages"] == 2, reset)
    if top == "yadan_monitor":
        level, = root["sync_level"].values()
        require(level["source"] == "rx" and len(level["stages"]) == 2, level)
        child = graph["definitions"][root["instances"]["sender"]["definition"]]
        require(child["module"] == "SerialTx" and child["parameters"]["DIV"] == 625, child["parameters"])
    else:
        count = root["signals"]["count"]
        require(count["role"] == "register" and count["width"] == 23, count)
    return root, {"clock": clock, "unconstrained_io": report["unconstrained_io"], "reset": reset}


def check_failures(xumi, work):
    wrong = run(xumi, BLINK, *timing("Blink"), "--emit", "timing", status=1)
    require(not wrong.stdout and "E_TIMING_CONFLICT" in wrong.stderr, wrong)
    bare = json.loads(run(xumi, *design("yadan_blink"), "--emit", "timing").stdout)
    require(not bare["clocks"] and bare["unconstrained_clocks"] == ["clk"], bare)
    # The board directory alone is not an EG4 device package.
    for top in TOPS:
        dest = work / top
        missing = run(xumi, "implement", *design(top), *timing(top), "--device-data", HERE,
                      "--pins", HERE / f"{top}.pins.json", "--out", dest, status=1)
        require("E_DEVICE_DATA" in missing.stderr and "device.json" in missing.stderr
                and not missing.stdout and not dest.exists(), missing)

    faults = {}
    for name, top, old, new, tick, pin, want in (
        ("early", "yadan_blink", "count == HALF - 1", "count == HALF - 2", 12_000_003, "led", 0),
        ("inverted", "yadan_blink", "drive led = lit", "drive led = !lit", 0, "led", 0),
        ("baud", "yadan_monitor", "CLK_HZ / 38_400", "626", 59_257, "tx", 1),
        ("silent", "yadan_monitor", "next alarm = due ? trouble : alarm", "next alarm = 0",
         109_757, "tx", 1),
    ):
        original, *options = design(top)
        source = original.read_text()
        require(source.count(old) == 1, (top, old))
        mutant = work / f"{name}.xum"
        mutant.write_text(source.replace(old, new))
        failed = run(xumi, "bench", mutant, *options, *timing(top),
                     "--test", HERE / f"{top}.xumb", status=1)
        result = json.loads(failed.stdout)
        first = result["first"]
        require(result["status"] == "failed" and first["kind"] == "expect"
                and first["pin"] == f"after.{pin}" and first["tick"] == tick
                and first["expected"] == want and first["actual"] == 1 - want, result)
        faults[name] = first
    return {"wrong_clock": "E_TIMING_CONFLICT", "unconstrained": bare["unconstrained_clocks"],
            "board_only": "E_DEVICE_DATA", "first": faults}


def replay(xumi, top):
    result = json.loads(run(xumi, "bench", *design(top), *timing(top),
                            "--test", HERE / f"{top}.xumb").stdout)
    require(result["status"] == "sampled" and result["engine"] == "interpreter"
            and all(result["checks"]) and result["first"] is None
            and (result["steps"], sum(result["checks"])) == COVERAGE[top], result)
    return {key: result[key] for key in ("status", "engine", "steps", "checks")}


def downstream(xumi, work, target):
    rtl = []
    for top in TOPS:
        name = f"{top}.{target}"
        run(xumi, *design(top), *timing(top), "--emit", target, "-o", name, cwd=work)
        if target in ("gates", "rtlil"):
            # Read the direct output without re-synthesizing the reference RTL.
            run("yosys", "-q", "-p", f"read_rtlil {name}; hierarchy -check -top {top}; "
                f"check -assert; write_verilog -noattr {name}.v", cwd=work)
            name += ".v"
        run("iverilog", "-g2012" if target == "sv" else "-g2001", "-tnull", name, cwd=work)
        rtl.append(name)
    run("iverilog", "-g2012", "-s", "tb", "-o", "sim", *rtl, HERE / "tb.sv", cwd=work)
    lines = run("vvp", "sim", cwd=work).stdout.splitlines()
    require("PASS UART 00 00 01 E1 02 00 / 00 00" in lines and "PASS LED 0 1 0" in lines, lines)
    return [line for line in lines if line.startswith("PASS ")]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("xumi", type=Path)
    xumi = parser.parse_args().xumi.resolve()
    report = {"checkout": run("git", "rev-parse", "HEAD").stdout.strip(),
              "compiler": run(xumi, "--version").stdout.strip(),
              "yosys": run("yosys", "-V").stdout.strip(),
              "iverilog": run("iverilog", "-V").stdout.splitlines()[0],
              "native_image": "not_run", "independent_device_readback": "not_run",
              "board_test": "not_run", "sta": "not_run"}
    with TemporaryDirectory(prefix="eg4-host-") as tmp:
        work = Path(tmp)
        report["negative"] = check_failures(xumi, work)
        graphs, report["l0"] = {}, {}
        for top in COVERAGE:
            graphs[top], report["l0"][top] = inspect(xumi, top)
        report["pin_checks"] = check_pins(graphs)
        report["recovered"] = {top: replay(xumi, top) for top in COVERAGE}
        report["external"] = {target: downstream(xumi, work, target)
                              for target in ("v", "sv", "rtlil", "gates")}
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
