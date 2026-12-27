"""Check the digital model inputs, routed output cones and actual endpoint coverage."""
from collections import Counter
import json

from ..stage7d.measure import digest
from ..stage39b.shared import check, require, word
from .flow import simulate, top

DPR = "TRELLIS_DPR16X4"
FF = "TRELLIS_FF"


def image(top, depth):
    """Compare the multiset of 16-row slices per bit. Replay checks the bank order."""
    port = {n: p["bits"] for n, p in top["ports"].items()}
    expected = Counter((i, "".join(str(word(a) >> i & 1) for a in range(j, min(depth, j+16))))
                       for i in range(16) for j in range(0, depth, 16))
    found = Counter()
    for c in top["cells"].values():
        if c["type"] != DPR:
            continue
        pins, params = c["connections"], c["parameters"]
        require(pins["WCK"] == port["clk"] and params["WCKMUX"] == "WCK"
                and params["WREMUX"] == "WRE", "unexpected memory controls")
        for key in ("RAD", "WAD"):
            require(pins[key] == (port[key[0].lower()+"addr"]+["0"])[:4], "wrong row pins")
        i = port["wdata"].index(pins["DI"][0])
        bits = params["INITVAL"][::-1]
        require(len(bits) == 64 and pins["DI"][1:] == ["x"]*3, "unexpected DPR packing")
        found[i, bits[::4][:depth]] += 1
    require(found == expected, "incorrect INITVAL per data lane")
    return depth*16


def timing(chip, report, mapped):
    cells = chip["cells"]
    ports = {n: p["bits"] for n, p in chip["ports"].items()}
    physical = Counter(c["type"] for c in cells.values())
    used = {k: v["used"] for k, v in report["utilization"].items() if v["used"]}
    require(physical == used and physical[FF] == mapped[FF]
            and physical["TRELLIS_RAMW"] == mapped[DPR]
            and physical["DP16KD"] == mapped["DP16KD"], "packing mismatch")
    sinks = {}
    for name, c in cells.items():
        pins = c["connections"]
        if c["type"] != FF or pins["Q"][0] not in ports["delayed"]:
            continue
        i = ports["delayed"].index(pins["Q"][0])
        data, = [k for k in ("M", "DI") if pins.get(k)]
        require(pins[data] == [ports["q"][i]] and pins["CLK"] == ports["clk"], "wrong sink pin")
        sinks[name, data] = i
    require(len(sinks) == 16 and set(sinks.values()) == set(range(16)), "missing sink")
    delays = [None]*16
    for net in report["detailed_net_timings"]:
        for dst in net["endpoints"]:
            key = (dst["cell"], dst["port"])
            if key not in sinks:
                continue
            i = sinks[key]
            source = cells[net["driver"]]["connections"][net["port"]]
            require(source == [ports["q"][i]] and net["event"] == dst["event"] == "posedge clk"
                    and delays[i] is None, "wrong timing arc")
            delays[i] = round(1000*dst["delay"][1])
    require(all(delays), "missing downstream timing path")
    # Keep the path decomposition only when the global critical path really
    # terminates at one of the measured data pins, never infer it from Fmax.
    critical, = report["critical_paths"]
    path = critical["path"]
    last = path[-1]["to"]
    index = sinks[last["cell"], last["port"]]
    require(critical["from"] == critical["to"] == "posedge clk"
            and round(1000*sum(x["delay"] for x in path)) == delays[index] == max(delays),
            "critical path differs from read-to-sink timing")
    clock = report["fmax"]["clk"]
    require(clock["achieved"] >= clock["constraint"] == 25
            and round(1e6/clock["achieved"]) == max(delays), "clock period mismatch")
    start = path[0]["from"]
    driver = cells[start["cell"]]
    if driver["type"] == FF and start["port"] == "Q":
        clk = "CLK"
    elif driver["type"] == "DP16KD" and start["port"].startswith(("DOA", "DOB")):
        clk = "CLK"+start["port"][2]
    else:
        raise ValueError("unknown launch pin")
    require(driver["connections"][clk] == ports["clk"], "wrong launch clock")
    count = sum(p["type"] == "logic" for p in path)
    require([p["type"] for p in path] == ["clk-to-q", "routing"]+["logic", "routing"]*count+["setup"],
            "unrecognized critical path")
    return dict(packed=used, sink_ps=delays, worst_bit=index, launch=driver["type"],
                launch_pin=start["port"], worst_arcs_ps=[round(p["delay"]*1000) for p in path])


def inspect(work, depth, name):
    mapped = top(work/(name+".json"))
    counts = Counter(c["type"] for c in mapped["cells"].values())
    routed = top(work/(name+".routed.json"), "top")
    report = json.loads((work/(name+".timing.json")).read_bytes())
    row = dict(mapped=counts, **timing(routed, report, counts))
    if counts["DP16KD"]:
        require(name == "native" and not (work/(name+".trace")).exists(), "unmodeled DP16KD")
        return dict(row, model="blackbox")
    return dict(row, model="digital", init_bits=image(mapped, depth),
                trace=check((work/(name+".trace")).read_text(), depth))


def inspect_case(base, depth, variant):
    work = base/f"{depth}-{variant}"
    source = "ram."+variant.split("_")[1]
    row = dict(depth=depth, variant=variant, output_sha256=digest(work/source),
               native=inspect(work, depth, "native"))
    if row["native"]["model"] == "blackbox":
        row["distributed"] = inspect(work, depth, "distributed")
    return row


def fault(base, model):
    work = base/"16-default_sv"
    mapped = json.loads((work/"native.json").read_bytes())
    chip = mapped["modules"]["Ram"]
    image(chip, 16)
    data = chip["ports"]["wdata"]["bits"][11]
    lane, = [c for c in chip["cells"].values() if c["type"] == DPR and c["connections"]["DI"][0] == data]
    bits = list(lane["parameters"]["INITVAL"])
    bit = -1 - 4*13
    bits[bit] = str(1-int(bits[bit]))
    lane["parameters"]["INITVAL"] = "".join(bits)
    (work/"fault.json").write_text(json.dumps(mapped))
    try:
        image(chip, 16)
    except ValueError as err:
        require(str(err) == "incorrect INITVAL per data lane", str(err))
    else:
        raise ValueError("missed faulty INITVAL")
    trace = simulate(work, "fault", model, Counter(c["type"] for c in chip["cells"].values()))
    try:
        check(trace, 16)
    except ValueError as err:
        expected = f"15 S {word(13):016b} {word(12):016b}"
        actual = f"15 S {word(13) ^ (1 << 11):016b} {word(12):016b}"
        require(str(err) == f"initial: expected {expected}, got {actual!r}", str(err))
        return str(err)
    raise ValueError("missed fault in mapped simulation")
