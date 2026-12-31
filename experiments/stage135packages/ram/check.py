"""Host-only oracle for the HX1K-TQ144 native recipes and delivered routed netlist."""
import argparse
import csv
import json
import re
from pathlib import Path
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def checked(command, error=None):
    p = subprocess.run(command, capture_output=True, text=True, timeout=240)
    if error:
        if not p.returncode or error not in p.stderr:
            raise AssertionError(f"expected {error}: {p.stderr}")
    elif p.returncode:
        raise AssertionError(f"{command}: {p.stderr}")
    return p.stdout


def run(xumi, work, tools):
    """The isolation prefix in xumi must expose work at its absolute host path."""
    work = work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    ram = work / "ram"
    io = work / "io"
    for package in (ram, io):
        shutil.copytree(ROOT / "extensions/ice40" / (package.name + "_native"), package)
    for path in (HERE / "clock.sdc", HERE / "expected.txt", HERE / "replay.v",
                 ROOT / "experiments/stage36a/data.hex", ROOT / "experiments/stage112/pins.pcf",
                 ROOT / "experiments/stage112/before/try1.xum"):
        shutil.copy(path, work)
    source = work / "try1.xum"
    image = work / "data.hex"
    model = work / "cells_sim.v"
    table = work / "timings_hx1k.txt"
    share = Path(tools["yosys"]).parent.parent / "share"
    shutil.copy(share / "yosys/ice40/cells_sim.v", model)
    shutil.copy(share / "fpga-icestorm/chipdb/timings_hx1k.txt", table)
    lock = work / "ram.lock"
    base = [*xumi, "extensions", "--extension", ram]
    checked([*base, "--write-lock", lock])

    def task(name, out, tool_names, *, error=None, args=(), **inputs):
        options = [s for key in tool_names.split() for s in ("--tool", f"{key}={tools[key]}")]
        files = [s for key, path in inputs.items() for s in ("--input", f"{key}={path}")]
        target = work / out
        checked([*base, "--locked", lock, "--trust", "--run", f"ice40.ram:{name}", *options,
                 *files, *args, "--out", target], error)
        if error and target.exists():
            raise AssertionError(f"published a failed task: {out}")

    def read(name):
        return json.loads((work / name).read_bytes())

    # A rejected request must leave the same output name usable on recovery.
    bad = work / "read_new.xum"
    bad.write_text(source.read_text().replace("read_old", "read_new"))
    task("map", "hard", "yosys abc", source=bad, image=image, error="unsupported ram read_new")
    task("map", "hard", "yosys abc", source=source, image=image)
    cells = read("hard/map/report.json")["cells"]
    if (cells["SB_RAM40_4K"], cells["SB_LUT4"], sum(n for k, n in cells.items() if k.startswith("SB_DFF"))) != (1, 60, 59):
        raise AssertionError(cells)
    mapped = work / "hard/map/mapped.json"

    # A logic-only mapping gets its own resource count; it must fail the hard-block audit.
    checked([*xumi, "mapping", source, "--image", f"DATA={image}", "--target", ram / "hx1k.toml",
             "--logic", "--yosys", tools["yosys"], "--abc", tools["abc"], "--out", work / "logic"])
    logic = read("logic/report.json")["cells"]
    if "SB_RAM40_4K" in logic or logic["SB_DFFE"] != 4096:
        raise AssertionError(logic)
    audit = "yosys iverilog vvp"
    task("inspect", "inspect", audit, model=model, netlist=work / "logic/mapped.json", image=image,
         error="selection contains 0 elements")
    # Do not let Yosys repair a short bus or the model supply a missing enable.
    for pin, error in (("WDATA", "Resizing cell port"), ("WE", "E_EXPECT: ram.il: missing")):
        net = read("hard/map/mapped.json")
        block, = [c for c in net["modules"]["event_log"]["cells"].values() if c["type"] == "SB_RAM40_4K"]
        if pin == "WDATA":
            block["connections"][pin].pop()
        else:
            del block["connections"][pin]
        broken = work / "broken.json"
        broken.write_text(json.dumps(net))
        task("inspect", "inspect", audit, model=model, netlist=broken, image=image, error=error)
    words = image.read_text().splitlines()
    words[173] = f"{int(words[173], 16) ^ (1 << 11):04x}"
    fault = work / "wrong.hex"
    fault.write_text("\n".join(words) + "\n")
    task("inspect", "inspect", audit, model=model, netlist=mapped, image=fault,
         error="INIT_A[221] row=173 bit=11")
    task("inspect", "inspect", audit, model=model, netlist=mapped, image=image)
    if read("inspect/inspection.json")["known_bits"] != 4096:
        raise AssertionError("not all physical INIT bits were checked")

    route = audit + " nextpnr icepack"
    setup = dict(model=model, table=table, image=image, pcf=work / "pins.pcf")
    tight = work / "tight.sdc"
    tight.write_text("create_clock -period 1 [get_ports clk]\n")
    task("timing", "route", route, **setup, netlist=mapped, sdc=tight, error="FAIL at 1000.00 MHz")
    task("timing", "route", route, **setup, netlist=mapped, sdc=work / "clock.sdc")
    coverage = read("route/coverage.json")
    if coverage != dict(status="incomplete", site="X10/Y5", bitstream_init_bits=4096,
                        setuphold=104, iopath=16, hold_slack=None, io_slack=None,
                        functional_replay="not_run"):
        raise AssertionError(coverage)
    with (work / "route/arcs.csv").open() as f:
        arcs = {(r["pin"], r["edge"]): r for r in csv.DictReader(f)}
    if (len(arcs) != 120 or arcs["RDATA_15", "posedge"]["table_cq_ps"] != "1725:1907.49:2146.12"
            or arcs["WDATA_3", "negedge"]["table_setup_ps"] != "129.657:143.374:161.31"
            or arcs["WDATA_3", "negedge"]["sdf_setup_ps"] != "100"):
        raise AssertionError("SDF defaults must not replace device timing data")
    speed, = read("route/report.json")["fmax"].values()
    if speed["constraint"] != 25 or not 228.93 < speed["achieved"] < 228.95:
        raise AssertionError(speed)

    def replay(folder, error=None):
        netlist = work / folder / "routed.v"
        if error:
            faulty = work / "no-write.v"
            faulty.write_text(re.sub(r"\.WCLKE\([^)]*\)", ".WCLKE(1'b0)", netlist.read_text()))
            netlist = faulty
        checked([*xumi, "extensions", "--extension", io, "--run", "ice40.io:replay", "--trust",
                 "--tool", f"iverilog={tools['iverilog']}", "--tool", f"vvp={tools['vvp']}",
                 "--input", f"model={model}", "--input", f"netlist={netlist}",
                 "--input", f"bench={work / 'replay.v'}", "--input", f"expected={work / 'expected.txt'}",
                 "--out", work / (folder + "-replay")], error)

    replay("route", error="cycle 259: physical write enable")
    replay("route")
    # Keep the signed top and the unsigned leaf as distinct IR definitions.
    leaf = work / "forward.xum"
    leaf.write_text("module forward(in arg:uint[16], out value:uint[16]) { drive value=arg }\n")
    signed = work / "signed.xum"
    signed.write_text(source.read_text().replace("sample: uint", "sample: sint").replace(
        "write entries(slot, sample,", "inst pass = forward(arg = as_uint(sample))\n        write entries(slot, pass.value,"))
    task("map", "mixed", "yosys abc", source=signed, image=image, args=("--lib", leaf))
    ir = read("mixed/map/ir.json")
    if ir["format"] != "xumi-project-v2" or ir["definitions"]["forward"]["format"] != "xumi-ir-v1":
        raise AssertionError("lost mixed hierarchy")
    task("timing", "mixed-route", route, **setup, netlist=work / "mixed/map/mapped.json", sdc=work / "clock.sdc")
    replay("mixed-route")
    return dict(hard=cells, logic=logic, coverage=coverage, fmax_mhz=speed["achieved"],
                replay=(work / "route-replay/run.log").read_text().strip(), mixed=ir["format"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    names = ["yosys", "abc", "iverilog", "vvp", "icepack", "nextpnr"]
    for option in ["xumi", "work", *names]:
        parser.add_argument("--" + option, type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run([args.xumi], args.work, {n: getattr(args, n) for n in names}), indent=2))
