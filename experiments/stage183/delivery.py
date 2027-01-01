"""Check pin effects in a downstream sandbox without Xumi, the Xumi sources or the oracle."""
from shutil import copyfile

from experiments.stage78lang import require
from experiments.stage170.downstream import run, synthesize
from .oracle import HERE, INPUTS, OUTPUTS


def pack(pins, layout):
    require(layout.keys() == pins.keys(), pins)
    result = 0
    for key, width in layout.items():
        value = pins[key]
        # Unknown fields on entry are not compared by the external testbench.
        if value is None:
            value = 0
        require(0 <= value < 1 << width, (key, value))
        result = (result << width) | value
    return result


def replay(work, names, fmt, top, rows, *, swapped=False):
    copyfile(HERE / "station_tb.sv", work / "station_tb.sv")
    with (work / "events.vec").open("x") as vectors:
        print(len(rows), file=vectors)
        for i, row in enumerate(rows):
            if i:
                require(None not in row["expect"].values(), i)
            inputs = pack(row["inputs"], INPUTS)
            outputs = pack(row["expect"], OUTPUTS)
            print(f"{inputs:013x} {outputs:08x}", file=vectors)

    cost = synthesize(work, names, fmt, top, INPUTS, OUTPUTS)
    require(all(cost[k] > 0 for k in ("flops", "combinational", "depth")), cost)
    for design in (names if fmt in ("sv", "v") else "before.v", "mapped.v"):
        dialect = "-g2012" if design.endswith(".sv") else "-g2005"
        run(work, "iverilog", dialect, "-s", top, "-tnull", *design.split())
        define = ["-DSORTER"] if top == "sorter" else []
        run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", *define, *design.split(),
            "station_tb.sv")
        log = run(work, "vvp", "sim", fail=swapped)
        if swapped:
            require("event=12 " in log and "amount=58" in log, log)
        else:
            require(log.strip() == f"PASS {len(rows)}", log)
    return cost


def check(folder, kit, designs, rows, *, swapped=False):
    """Check both the entire system and a receiver independently written in SV."""
    costs = {}
    for fmt, rtl in designs["sorter"].items():
        work = folder / fmt
        work.mkdir(parents=True)
        design = f"sorter.{fmt}"
        (work / design).write_text(rtl)
        costs[fmt] = replay(work, design, fmt, "sorter", rows, swapped=swapped)
    for mode in ("fixed_8", "symbolic"):
        work = folder / mode
        work.mkdir()
        (work / "mode.sv").write_text("`define PARAMETRIC\n" if mode == "symbolic" else "")
        (work / "dispatch.sv").write_text(designs["dispatch"])
        copyfile(kit / mode / "design.sv", work / "design.sv")
        copyfile(HERE / "receiver/peak_sink.sv", work / "peak_sink.sv")
        copyfile(HERE / "station.sv", work / "station.sv")
        sources = "mode.sv dispatch.sv design.sv peak_sink.sv station.sv"
        costs[mode] = replay(work, sources, "sv", "station", rows, swapped=swapped)
    return costs
