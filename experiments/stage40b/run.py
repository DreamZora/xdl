"""Compare all exposed pins before and after each rising edge, including invalid cycles."""
import json
import shutil

from xumi_tools.project import digest
from xumi_tools.resources.synthesis import mapped_counts
from ..stage30c.measure import load, run
from ..stage35b import source as prior
from ..stage40a import source
from . import HERE, OUTPUTS, PINS, reference, require

READ = {"sv": "read_verilog -sv", "v": "read_verilog", "rtlil": "read_rtlil", "gates": "read_rtlil"}
SYNTH = "synth -flatten -top Dispatch -noabc; check -assert; scc -expect 0; "
FAULTS = {
    "tag": ("cat(slice(meta, 15, 0)", "cat(slice(meta0, 15, 0)"),
    "stall": ("let front = saved ? q0 : word", "let front = word"),
    "cancel": ("next meta1 = flush ?", "next meta1 = rst ?"),
}


def inputs(work, rows, lag, fault):
    work.mkdir()
    text = (HERE/"Dispatch.xum").read_text()
    if fault:
        old, new = FAULTS[fault]
        require(text.count(old) == 1, "obsolete mutation")
        text = text.replace(old, new)
    (work/"Dispatch.xum").write_text(text)
    probe = source() if lag == 2 else prior(65, "8", True)
    if lag == 2:
        require(probe == prior(65, "8x9", True), "recheck 40a and 35b independently")
    (work/"Probe.xum").write_text(probe)
    with (work/"events.jsonl").open("w") as events, (work/"stim.txt").open("w") as bench:
        for _, pins in rows:
            print(*(f"{pins[k]:x}" for k in PINS), file=bench)
            for clk in (0, 1):
                print(json.dumps(dict(inputs=dict(pins, clk=clk))), file=events)
    shutil.copyfile(HERE/"bench.sv", work/"bench.sv")


def export(work, compiler, lag):
    cmd = [compiler, "Dispatch.xum", "--lib", "Probe.xum", "-P", f"L={lag}"]
    run(work, *cmd, "--emit", "netmap", "-o", "map.json")
    meta = load(work/"map.json")
    require(meta["paths"] == {"Dispatch": "Dispatch", "Dispatch.core": "Probe$W$65"} and
            meta["definitions"]["Dispatch"]["parameters"] == {"L": lag} and
            meta["sources"] == {name: digest(work/name) for name in ("Dispatch.xum", "Probe.xum")},
            "unverified source")
    verify = [*cmd, "--verify-map", "map.json"]
    for fmt in READ:
        name = "dut."+fmt
        run(work, *cmd, "--emit", fmt, "-o", name)
        verify.extend(["--verify-"+fmt, name])
    result = json.loads(run(work, *verify))
    require(result["ok"] and set(result["verified"]) == {"map", *READ}, "unverified outputs")
    return cmd


def check(actual, expected):
    first = None
    for event, (row, want) in enumerate(zip(actual, expected, strict=True), 1):
        require(row["event"] == event and set(row["after"]) == set(OUTPUTS), f"bad event {event}")
        if first is None and row["after"] != want:
            differences = {k: [want[k], row["after"][k]] for k in OUTPUTS if want[k] != row["after"][k]}
            first = dict(event=event, cycle=(event+1)//2, phase="before" if event % 2 else "after",
                         differences=differences)
    return first


def interpreter(work, cmd, expected):
    log = run(work, *cmd, "--events", "events.jsonl", "--batch-size", "256").splitlines()
    require(json.loads(log.pop()) == dict(engine="interpreter", events=len(expected),
                                         status="ok", checked=0), "incomplete interpreter")
    return check(map(json.loads, log), expected)


def decode(log):
    for line in log.splitlines():
        num, *pins = line.split()
        values = {key: int(value, 16) for key, value in zip(OUTPUTS, pins, strict=True)}
        yield dict(event=int(num), after=values)


def replay(work, design, expected, fault, lag):
    mode = "-g2012" if design.endswith(".sv") else "-g2001"
    run(work, "iverilog", mode, "-tnull", design)
    run(work, "iverilog", "-g2012", "-s", "bench", "-o", "sim", design, "bench.sv")
    log = run(work, "vvp", "sim")
    first = check(decode(log), expected)
    (work/(design+".log")).write_text(log)
    require(first == fault, f"{lag} {design}: first {first}, expected {fault}")
    return digest(work/(design+".log"))


def hardware(work, fmt, expected, fault, lag):
    name = "dut."+fmt
    start = f"{READ[fmt]} {name}; hierarchy -check -top Dispatch; "
    # Keep pre-synthesis conversion outside the process used to measure resources.
    if fmt not in ("v", "sv"):
        raw = fmt+".raw.v"
        run(work, "yosys", "-q", "-p", start+"check -assert; write_verilog -noattr "+raw)
    else:
        raw = name
    pre = replay(work, raw, expected, fault, lag)
    netlist, cells = fmt+".mapped.v", fmt+".json"
    script = start+SYNTH+f"write_json {cells}; write_verilog -noattr {netlist}"
    run(work, "yosys", "-q", "-p", script)
    post = replay(work, netlist, expected, fault, lag)
    types = load(work/cells)["modules"]
    require(set(types) == {"Dispatch"}, "unexpected remaining hierarchy")
    # Includes one unused 17-bit metadata stage in the two-cycle source.
    state = 2*3 + 4*83 + 4*17 + (205 if lag == 2 else 271)
    counts = mapped_counts(types["Dispatch"]["cells"], dict(state_bits=state))
    require(not counts["latches"], "unexpected latch")
    if fault is None:
        require(counts["flops"] == state - (17 if lag == 2 else 0), "unexpected register count")
    return dict(before=pre, after=post, source=digest(work/name), netlist=digest(work/netlist),
                counts=counts)


def fault_target(rows, lag, fault):
    """Predict the first corrupt edge from the schedule, independently of the compiler."""
    if not fault:
        return None
    group = dict(tag="continuous", stall="blocked", cancel="early")[fault]
    start = next(i for i, (label, _) in enumerate(rows) if label == group)
    packet = rows[start][1]
    cycle = start+1+lag
    if fault == "tag":
        wrong = dict(tag_out=[packet["tag_in"], rows[start+lag][1]["tag_in"]])
    elif fault == "stall":
        cycle += 1
        other = rows[start+1][1]
        wrong = dict(tag_out=[packet["tag_in"], other["tag_in"]], grant=[packet["req"], other["req"]])
    else:
        wrong = dict(present=[0, 1], tag_out=[0, packet["tag_in"]], grant=[0, 1],
                     nonempty=[0, 1], multiple=[0, 1])
    return dict(event=cycle*2, cycle=cycle, phase="after", differences=wrong)


def measure(work, compiler, rows, lag, fault):
    expected, counts = reference(rows, lag)
    target = fault_target(rows, lag, fault)
    if target:
        # The corrupted transaction stream no longer obeys the source schedule.
        rows = rows[:target["cycle"]]
        expected = expected[:target["event"]]
    inputs(work, rows, lag, fault)
    cmd = export(work, compiler, lag)
    first = interpreter(work, cmd, expected)
    require(first == target, f"wrong control {lag}, {fault}, {first}")
    results = {fmt: hardware(work, fmt, expected, target, lag) for fmt in READ}
    hashes = {name: digest(work/name) for name in
              ("Dispatch.xum", "Probe.xum", "bench.sv", "map.json", "stim.txt", "events.jsonl")}
    return dict(first=first, lag=lag, cycles=len(rows), stats=counts if not fault else None,
                hardware=results, files=hashes)
