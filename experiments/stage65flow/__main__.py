"""Compare a retained link, its four output formats and deliberate design faults."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import shutil

from xumi_tools.coverage import require
from xumi_tools.replay import pack
from ..stage5.runner import edit
from ..stage7a.runner import check_hierarchy, invoke
from ..stage7d.measure import digest
from ..stage8c import bench
from ..stage8c.hardware import FILES
from ..stage64flow import reference as cold_reference
from ..syntax.verify_rtl import check_language, run, yosys_read
from . import DUT, HERE, SOURCES, export, reference

FAULTS = {
    "lose_retry": ("RestartFence.xum", "next tx_retry = tx_confirmed & !tx_request & (tx_restart | tx_retry)",
                   "next tx_retry = 0"),
    "early_resume": ("RestartFence.xum", "rx_retry | rx_confirmed | rx_peer", "rx_retry | rx_peer"),
    "push_paused": ("RestartMeter.xum", "offer = offer & !fence.tx_busy", "offer = offer"),
    "pop_paused": ("RestartMeter.xum", "consume = link.ready & !fence.tx_busy", "consume = link.ready"),
    "take_paused": ("RestartMeter.xum", "take = take & !fence.rx_busy", "take = take"),
    "repeat": ("Toggle.xum", "(waiting & take)", "(waiting & !take)"),
}
GRAPH = {DUT.top: dict(fence="RestartFence", queue="EventQueue", link="Toggle"),
         "RestartFence": {}, "EventQueue": {}, "Toggle": {}}


def previous():
    """The unmodified stage 64 reference with both restart inputs inactive."""
    events, _ = cold_reference()
    return [(dict(i, tx_restart=0, rx_restart=0),
             dict(o, tx_busy=None if o["sent"] is None else 0, rx_busy=None if o["received"] is None else 0))
            for i, o in events]


def interpret(work, command, stimulus, size, checked):
    trace = run(work, *command, "--events", stimulus.resolve(), "--batch-size", "47", "--known-bits")
    lines = trace.splitlines()
    summary = dict(events=size, checked=size if checked else 0, engine="interpreter", status="ok")
    require(json.loads(lines.pop()) == summary and len(lines) == size, "wrong event count")
    rows = []
    for n, line in enumerate(lines, 1):
        rec = json.loads(line)
        values = {}
        require(rec["event"] == n and rec["after"].keys() == DUT.outputs.keys(), f"unexpected event {n}")
        for port, width in DUT.outputs.items():
            state = rec["after"][port]
            require(state["known"] in (0, 2**width - 1), f"partially unknown {port} at {n}")
            values[port] = state["value"] if state["known"] else None
        rows.append(values)
    return rows


def hardware(work, command, target, expected):
    """Compare all faulty samples too, not just the first divergence."""
    filename = FILES[target]
    run(work, *command, "--emit", target, "-o", filename)
    if target in ("v", "sv"):
        check_language(work, target)
        load, raw = f"{yosys_read(target)}; proc", filename
    else:
        load, raw = f"read_rtlil {filename}", "raw.v"
    run(work, "yosys", "-qp", f"{load}; hierarchy -check -top {DUT.top}; check -assert; "
        f"write_json design.json; write_verilog -noattr raw.v; synth -top {DUT.top} -flatten; "
        "check -assert; scc -expect 0; select -assert-none t:$mem*; write_verilog -noattr synth.v")
    check_hierarchy(json.loads((work / "design.json").read_bytes())["modules"], GRAPH, netlist=True)
    for source in (raw, "synth.v"):
        mode = "-g2012" if source.endswith(".sv") else "-g2001"
        run(work, "iverilog", mode, "-s", "tb", "-o", "bench", source, "bench.v")
        rows = run(work, "vvp", "bench").splitlines()
        require(rows.pop() == "PASS", f"{target} {source}: simulation incomplete")
        for n, (actual, want) in enumerate(zip(rows, expected, strict=True), 1):
            require(actual == want, f"{target} {source} event {n}: wanted {want}, got {actual}")
    return dict(raw=digest(work/filename), synthesized=digest(work/"synth.v"))


def trial(root, compiler, name, events):
    work = root/name
    work.mkdir()
    if name == "legacy":
        export(work, events)
    sources = {}
    for src in SOURCES:
        body = src.read_text()
        if name in FAULTS and FAULTS[name][0] == src.name:
            body = edit(body, *FAULTS[name][1:])
        (work/src.name).write_text(body)
        sources[src.name] = digest(work/src.name)
    command = [compiler, SOURCES[0].name]
    for lib in SOURCES[1:]:
        command.extend(["--lib", lib.name])
    faulty = name in FAULTS
    stimulus = (work if name == "legacy" else root)/("inputs.jsonl" if faulty else "vectors.jsonl")
    rows = interpret(work, command, stimulus, len(events), not faulty)
    samples = [pack(row, DUT.outputs, True) for row in rows]
    first, errors = None, 0
    balance = {"accepts": 0, "deliveries": 0}
    for n, ((i, want), row) in enumerate(zip(events, rows, strict=True), 1):
        if row != want:
            errors += 1
            first = first or dict(event=n, actual=row, expected=want)
        if n > 1:
            levels = events[n-2][0]
            prior = rows[n-2]
            if i["tx_clk"] and not levels["tx_clk"] and not i["tx_rst"] and i["offer"] and prior["ready"]:
                balance["accepts"] += 1
            if i["rx_clk"] and not levels["rx_clk"] and not i["rx_rst"] and i["take"] and prior["pending"]:
                balance["deliveries"] += 1
    require(bool(errors) == faulty, f"unexpected result for {name}")
    if name == "repeat":
        require(balance["deliveries"] > balance["accepts"], "no duplicate delivery exposed")
    bench.prepare(work, DUT, events)
    hardware_results = {key: hardware(work, command, key, samples) for key in FILES}
    if name == "original":
        fence = work/"RestartFence.xum"
        original = fence.read_text()
        try:
            fence.write_text(edit(original, "next tx_response = tx_peer", "next tx_response = rx_request"))
            reject = invoke(work, command, "--emit", "rtlil")
            require(reject.returncode == 1 and "E_CDC" in reject.stderr and not reject.stdout, reject.stderr)
        finally:
            fence.write_text(original)
    return dict(sources=sources, files=hardware_results, events=len(rows), handshakes=balance,
                first=first, errors=errors, samples_sha256=sha256("".join(samples).encode()).hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    root = args.out
    root.mkdir(parents=True)
    events, transfers = reference()
    export(root, events)
    (root/"inputs.jsonl").write_text("".join(json.dumps(dict(inputs=i))+"\n" for i, _ in events))
    (root/"tickets.jsonl").write_text("".join(json.dumps(t)+"\n" for t in transfers.pop("tickets")))
    cases = {}
    with ThreadPoolExecutor(3) as pool:
        tasks = {name: pool.submit(trial, root, compiler, name, previous() if name == "legacy" else events)
                 for name in ("original", "legacy", *FAULTS)}
        for name, task in tasks.items():
            item = cases[name] = task.result()
            print(name, item["events"], item["handshakes"], item["first"], item["errors"], flush=True)
    report = dict(events=len(events), compiler=digest(compiler), cases=cases, transfers=transfers,
                  vectors_sha256=digest(root/"vectors.jsonl"), contract_sha256=digest(root/"contract.json"),
                  legacy_sha256=digest(root/"legacy/vectors.jsonl"),
                  tickets_sha256=digest(root/"tickets.jsonl"), direct_crossing="E_CDC",
                  tools={cmd: digest(Path(shutil.which(cmd))) for cmd in ("iverilog", "vvp", "yosys", "yosys-abc")})
    (root/"results.json").write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")
    if args.compare:
        prior = json.loads((HERE/"results.json").read_bytes())
        require(dict(prior, compiler=report["compiler"]) == report, "changed warm restart evidence")


if __name__ == "__main__":
    main()
