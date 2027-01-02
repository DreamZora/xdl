"""Extract only the selected two-grade measurements from the placed design."""
from pathlib import Path
import re

from frames import check
from readback import reject
from trees import connect, edges, endpoints

SYNC = "xumi$sys$release"
FRONT = SYNC+"[0]"
BACK = SYNC+"[1]"
CORNERS = ("slow", "fast")
PERIOD = 41_666


def terminals():
    text = Path("/design.pnl").read_text()
    check("design  yadan_blink\n" in text and "package EG4S20NG88;" in text, "design identity")
    clock_edges, clocks, nets = endpoints(text, True)
    connect(clock_edges, clocks)
    check(len(clocks) == 15 and set(clocks.values()) == {"CLK"}, "P34 clock tree")
    cells = {}
    for block in text.split("\n\tinstance ")[1:]:
        chunk = block.partition("\n\t}")[0]
        name = chunk.splitlines()[0].strip()
        xy, z = re.findall(r"location (x\d+y\d+)_(\d+);", chunk)[0]
        cells[name] = (xy, z, dict(re.findall(r"^\s+(\w+)[:=](.+)$", chunk, re.M)))
    check(cells["key_n_syn_2"][2]["LOCATION"] == "P50", "P50")
    check("key_n_syn_2, di," in nets["key_n_dup_1"], "raw input")
    receivers = {}
    for signal, block in nets.items():
        for name, lane in re.findall(r"^\s*([^,\s]+), q\[([01])\], \[\d+,\d+\] ;$", block, re.M):
            xy, z, info = cells[name]
            reset = signal in (FRONT, BACK)
            props = dict(DFFMODE="FF", CLKMUX="CLK", SRMODE="ASYNC", CEMUX="1",
                         SRMUX="INV" if reset else "SR")
            check(props.items() <= info.items() and
                  info[f"REG{lane}_REGSET"] == ("SET" if reset else "RESET"), "FF controls")
            site = f"{xy}.slice[{z}]"
            check(site+".clk" in clocks and any(b == site+".sr" for _, b in
                  edges(nets["key_n_dup_1" if reset else BACK])), "SR connection")
            check(any(a == f"{site}.q[{lane}]" for a, _ in edges(block)), "Q connection")
            if reset:
                check(info[f"REG{lane}_SD"] == "MI" and
                      any(b == f"{site}.mi[{lane}]" for _, b in edges(nets["_al_n0" if lane == "0" else FRONT])),
                      "release D origin")
            key = "lit" if signal == "led_dup_3" else signal
            check(key not in receivers, "duplicate Q")
            receivers[key] = name, lane
    check(receivers.keys() == {f"count[{i}]" for i in range(23)} | {"lit", FRONT, BACK}, "register set")
    name, lane = receivers[FRONT]
    check(lane == "0" and receivers[BACK] == (name, "1"), "shared release slice")
    pad, = [n for n, (_, _, v) in cells.items() if v.get("LOCATION") == "P23"]
    check(dict(DO_DFFMODE="FF", DO_REGSET="RESET", OUTCEMUX="CE", OUTRSTMUX="RST",
               OUTSCLKMUX="CLK", SRMODE="ASYNC").items() <= cells[pad][2].items(), "pad controls")
    for pin, signal in (("ce", "tick"), ("do[0]", "lit_n2"), ("rst", BACK)):
        check(f"{pad}, {pin}," in nets[signal], "pad connection")
    receivers["pad"] = pad, ""
    return receivers


def triplet(record):
    values = [int(v) for v in record.split(":")]
    check(len(values) == 3 and values[0] <= values[1] <= values[2], "SDF triple")
    return values


def measure(text, placed):
    check(all(str(x) in text for x in ('(DESIGN "yadan_blink")', '(TIMESCALE 1ps)', '(DIVIDER /)')),
          "SDF identity")
    check("(COND " not in text and "(WIDTH " not in text, "unexpected conditional or width")
    body = text.replace(r"\$", "$").replace(r"\[", "[").replace(r"\]", "]")
    cells = {}
    for chunk in body.split("\n  (CELL\n")[1:]:
        name, = re.findall(r"\(INSTANCE ([^)]*)\)", chunk)
        check(name not in cells, "duplicate instance")
        cells[name] = chunk
    nets = {}
    rows = re.findall(r"\(INTERCONNECT (\S+) (\S+) \(([^()]+)\)\)", cells[""])
    check(len(rows) == cells[""].count("(INTERCONNECT "), "interconnect format")
    for source, dest, data in rows:
        check(dest not in nets, "multiple inputs")
        nets[dest] = source, triplet(data)

    def delay(cell, arc):
        values = re.findall(r"\(IOPATH " + re.escape(arc) + r" \(([^()]+)\)\)", cells[cell])
        check(len(values) == 1, "IOPATH missing or wrong edge")
        return triplet(values[0])

    def constraint(cell, arc):
        expression = r"\(" + re.escape(arc) + r" \(([^()]+)\) \(([^()]+)\)\)"
        match, = re.findall(expression, cells[cell])
        before, after = map(triplet, match)
        check(len(set(before)) == len(set(after)) == 1, "transition-dependent requirement")
        return before[0], after[0]

    def wire(source, dest):
        check(dest in nets and nets[dest][0] == source, "wrong SDF driver")
        return nets[dest][1]

    sync = placed[FRONT][0]
    clock = delay("clk_syn_2", "ipad di")
    result = dict(clock_pad=clock, key_pad=delay("key_n_syn_2", "ipad di"),
                  link=wire(sync+"/q[0]", sync+"/mi[1]"),
                  pair=constraint(sync, "SETUPHOLD mi[1] (posedge clk)"), registers={})
    for signal, (cell, lane) in placed.items():
        pad = signal == "pad"
        clk = "osclk" if pad else "clk"
        rst = "rst" if pad else "sr"
        q = "opad" if pad else f"q[{lane}]"
        source = "key_n_syn_2/di" if signal in (FRONT, BACK) else sync+"/q[1]"
        result["registers"][signal] = dict(
            clock=wire("clk_syn_2/di", cell+"/"+clk),
            reset=wire(source, cell+"/"+rst),
            tcq=delay(cell, f"(posedge {clk}) {q}"),
            checks=constraint(cell, f"RECREM {rst} (posedge {clk})"))
    return result


def samples():
    placed = terminals()
    sdfs = {key:Path("/"+key+".sdf").read_text() for key in (*CORNERS, "combined")}
    observations = {key:measure(sdfs[key], placed) for key in CORNERS}
    check(measure(sdfs["combined"], placed) == observations["slow"] != observations["fast"],
          "combined and speed-specific SDFs")
    slow = sdfs["slow"]
    sync = placed[FRONT][0]
    escaped = re.sub(r"([$\[\]])", r"\\\1", sync)
    original = escaped+"/q[0] "+escaped+"/mi[1]"
    check(slow.count(original) == 1, "expected direct link")
    reject("wrong SDF driver", measure, slow.replace(original, original.replace("q[0]", "q[1]")), placed)
    timing = "(IOPATH (posedge clk) q[0] "
    prefix, boundary, tail = slow.partition("(INSTANCE "+escaped+")")
    check(boundary and timing in tail, "expected launch")
    reject("IOPATH missing or wrong edge", measure,
           prefix+boundary+tail.replace(timing, timing.replace("posedge", "negedge"), 1), placed)
    return placed, observations
