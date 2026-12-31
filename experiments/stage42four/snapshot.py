"""Take whole-design checkpoints between real synth commands, retaining the final ABC pass."""

import json
import re

from ..stage33b.__main__ import digest, run
from ..stage36c import require


def write_json(path, obj):
    path.write_text(json.dumps(obj, sort_keys=True, indent=2)+"\n")
    return digest(path)


def boundaries(log):
    # -P ALL writes the current design at the *start* of each logged step.
    # The interiors of TECHMAP and ABC include scratch designs or extracted
    # logic in transit. Use just their complete entry/exit snapshots.
    skip = None
    steps = []
    for number, line in re.findall(r"^([23](?:\.\d+)*)\. (.+)$", log, re.M):
        if skip and number.startswith(skip+"."):
            continue
        name = line.split()[1] if line.startswith("Executing ") else line.split()[0]
        steps.append((number, name))
        if number == "3":
            break
        if name in ("ABC", "TECHMAP"):
            skip = number
    require(steps and steps[0] == ("2", "SYNTH") and steps[-1] == ("3", "Verilog") and
            len(set(n for n, _ in steps)) == len(steps), "unexpected or repeated synth boundaries")
    for name in ("OPT_DFF", "MEMORY_DFF", "MEMORY_MAP", "TECHMAP", "ABC"):
        require(name in dict(steps).values(), f"missing {name} stage")
    return steps


def synth(work):
    script = "read_rtlil ram.il; synth -top Ram; write_verilog -noattr "
    run(work, "yosys", "-QTq", "-p", script+"plain.v")
    log = run(work, "yosys", "-QT", "-P", "ALL", "-p", script+"dumped.v")
    (work/"synth.log").write_text(log)
    require(digest(work/"plain.v") == digest(work/"dumped.v"), "instrumentation changed output")
    steps = boundaries(log)
    snapshots = {}
    events = []
    for i, (number, step) in enumerate(steps):
        il = work/f"yosys_dump_{number}.il"
        require(il.read_text().count("module \\Ram\n") == 1, il)
        fingerprint = digest(il)
        if fingerprint not in snapshots:
            index = len(snapshots)
            name = f"view{index}.v"
            # 'check' is diagnostic here. Merging the old word and
            # decoding unused addresses can leave transient floating lanes.
            status = run(work, "yosys", "-QT", "-p",
                         f"read_rtlil {il.name}; check; write_verilog -noattr {name}")
            warnings = re.findall(r"^Warning: (.*)$", status, re.M)
            if warnings:
                prior, transformation = steps[i-1]
                if transformation == "MEMORY_DFF":
                    # When a register is absorbed, only the former memory read
                    # bus may be floating. Its internal wire name is not stable.
                    before = (work / f"yosys_dump_{prior}.il").read_text()
                    outputs = re.findall(r"connect \\RD_DATA (\S+)", before)
                    require(len(outputs) == 1, (number, outputs))
                    expected = {f"Wire Ram.{outputs[0]} [{bit}] is used but has no driver."
                                for bit in range(4)}
                    require(len(warnings) == 4 and set(warnings) == expected, (number, warnings))
                else:
                    require(transformation == "MEMORY_MAP" and len(warnings) == 4 and all(
                        "$rdmux" in w and "has no driver" in w for w in warnings), (number, warnings))
            (work/f"view{index}.log").write_text(status)
            snapshots[fingerprint] = dict(index=index, before=number, file=name,
                                          sha256=digest(work/name), undriven=len(warnings))
        events.append(dict(before=number, step=step, snapshot=snapshots[fingerprint]["index"]))
    views = list(snapshots.values())
    require(views[events[-1]["snapshot"]]["sha256"] == digest(work/"plain.v"),
            "reloaded final dump does not match direct output")
    trace = write_json(work/"history.json", dict(events=events, snapshots=snapshots))
    return views, events, dict(history=trace, boundaries=len(events), snapshots=len(views),
                              undriven=sum(v["undriven"] for v in views), final=digest(work/"plain.v"))


def compile_views(work, views, falling, simlib):
    modules = []
    body = []
    for i, v in enumerate(views):
        text = (work/v["file"]).read_text()
        require(text.count("module Ram(") == 1, v)
        modules.append(text.replace("module Ram(", f"module View{i}("))
        body.append(f"View{i} d{i}(clk,rst,re,ra,we,wa,data,mask,q[{i}]);")
    (work/"views.v").write_text("\n".join(modules))
    run(work, "iverilog", "-g2001", "-tnull", "views.v", simlib)
    body.extend([
        "View0 fault(clk,rst,1'b1,ra,we,wa,data,mask,q[N]);",
        "for (genvar b=0; b<4; b++) assign q[N+1][b] = (q[0][b] === 1'b1);",
    ])
    bench = """module tb;
    localparam N = %d, FALL = %d;
    reg clk = FALL, rst, re, we;
    reg [1:0] ra, wa;
    reg [3:0] data, mask;
    wire [3:0] q[0:N+1];
    %s
    integer fd, i;
    reg [14:0] row;
    task sample;
        begin
            #1;
            for (i=0; i<N+2; i++) $write("%%b ",q[i]);
            $display;
        end
    endtask
    initial begin
        fd=$fopen("pins.bin","r");
        while ($fscanf(fd,"%%b",row)==1) begin
            {rst,re,ra,we,wa,data,mask}=row;
            sample;
            clk=!FALL;
            sample;
            clk=FALL;
            #1;
        end
    end
endmodule
""" % (len(views), int(falling), "\n    ".join(body))
    (work/"bench.sv").write_text(bench)
    run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", "bench.sv", "views.v", simlib)
    return digest(work/"bench.sv")


def simulate(work, rows, count):
    actual = [{} for _ in range(count+2)]
    for group, commands in rows.items():
        (work/(group+".bin")).write_text(commands)
        (work/"pins.bin").write_text(commands)
        log = run(work, "vvp", "sim")
        (work/(group+".log")).write_text(log)
        phases = [row.split() for row in log.splitlines()]
        require(len(phases) == 2*len(commands.splitlines()) and
                all(len(row) == len(actual) and all(re.fullmatch("[01xz]{4}", v) for v in row)
                    for row in phases), (group, log[:200]))
        for trace, column in zip(actual, zip(*phases, strict=True), strict=True):
            trace[group] = "".join(column)
    return actual


def controls(work, events):
    """Rerun changed OPT_DFF boundaries with each option isolated. Also omit ABC."""
    variants = []
    for entry, leave in zip(events, events[1:]):
        name, number = entry["step"], entry["before"]
        if name == "OPT_DFF" and entry["snapshot"] != leave["snapshot"]:
            script = f"read_rtlil yosys_dump_{number}.il; opt_dff "
            commands = {tag: script+opts for tag, opts in
                        (("direct", ""), ("keepdc", "-keepdc"), ("nodffe", "-nodffe"))}
        elif name == "ABC":
            commands = {"noabc": "read_rtlil ram.il; synth -top Ram -noabc"}
        else:
            continue
        for tag, cmd in commands.items():
            path = number+"-"+tag+".v"
            run(work, "yosys", "-QTq", "-p", f"{cmd}; write_verilog -noattr {path}")
            variants.append(dict(file=path, entry=entry["snapshot"], leave=leave["snapshot"],
                                 step=number, tag=tag, sha256=digest(work/path)))
    return variants
