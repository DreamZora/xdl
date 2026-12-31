"""Replay the two-site lookup and independent weighbridge edits at every edge."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ..iteration.standalone import isolated_run
from ..stage94.check import leaves, run, simulate
from ..stage96.runner import session
from .oracle import ports, vectors

HERE = Path(__file__).resolve().parent
FORMATS = ("sv", "v", "rtlil", "gates")


def stimuli(work, edited, depth):
    rows, stats = vectors(depth, edited)
    path = work / f"d{depth}.jsonl"
    with path.open("w") as out:
        for pins, expected in rows:
            print(json.dumps(dict(inputs=pins, expect=expected), separators=(",", ":")), file=out)
    if not edited and depth == 2 and not path.read_text().startswith((HERE / "lookup.jsonl").read_text()):
        raise ValueError("lookup smoke trace changed")
    return rows, stats


def bench(work, top, rows, edited):
    inputs, outputs = ports(edited)
    width = sum(inputs.values()) + sum(outputs.values())
    with (work / "stim.hex").open("w") as out:
        for row in rows:
            word = 0
            for values, group in zip(row, (inputs, outputs)):
                for name, bits in group.items():
                    if not 0 <= values[name] < 1 << bits:
                        raise ValueError((name, values[name], bits))
                    word = (word << bits) | values[name]
            print(f"{word:x}", file=out)
    count = len(rows)
    lines = ["module testbench;", "integer i;", f"reg [{width-1}:0] steps [0:{count-1}];"]
    for group, kind in ((inputs, "reg"), (outputs, "wire")):
        lines += [f"{kind} [{bits-1}:0] {name};" for name, bits in group.items()]
    lines += [f"reg [{bits-1}:0] want_{name};" for name, bits in outputs.items()]
    fields = [*inputs, *(f"want_{name}" for name in outputs)]
    lines += [top + " uut(" + ", ".join(f".{k}({k})" for k in (*inputs, *outputs)) + ");",
              "initial begin", '$readmemh("stim.hex", steps);',
              "home = 0; remote = 1; rst_n = 1; #1;",
              f"for (i=0; i<{count}; i=i+1) begin",
              "{" + ", ".join(fields) + "} <= steps[i]; #2;"]
    for name in outputs:
        lines.append(f'if ({name} !== want_{name}) $fatal(1, "event=%0d {name} expected=%h actual=%h", '
                     f'i+1, want_{name}, {name});')
    lines += ["end", f'$display("PASS {top} {count}");', "$finish; end", "endmodule"]
    (work / "tb.sv").write_text("\n".join(lines) + "\n")


def replay(work, top, fmt, text, count):
    design = "dut." + fmt
    (work / design).write_text(text)
    if fmt in ("rtlil", "gates"):
        load = f"read_rtlil {design}"
        design = "lowered.v"
        run(work, "yosys", "-qp", f"{load}; hierarchy -check -top {top}; write_verilog -noattr {design}")
    else:
        load = "read_verilog " + ("-sv " if fmt == "sv" else "") + design
    mode = "-g2012" if fmt == "sv" else "-g2005"
    run(work, "iverilog", mode, "-s", top, "-tnull", design)
    simulate(work, design, top, count)
    run(work, "yosys", "-qp", f"{load}; hierarchy -check -top {top}; synth -top {top} -flatten -noabc; "
        "check -assert; scc -expect 0; select -assert-none t:$_DLATCH*; "
        "write_verilog -noattr net.v; write_json net.json")
    simulate(work, "net.v", top, count)
    cells = leaves(json.loads((work / "net.json").read_text())["modules"], top)
    cells.pop("$scopeinfo", None)
    return dict(cells=cells.total(), flops=sum(n for k, n in cells.items() if "DFF" in k))


def check_ir(ir, depth, edited, typed):
    channels = ("link",) if edited else ("query", "reply")
    name, fields = (("Notice", {"last": 10, "lane": 7, "load": 1, "bad": 0}) if edited else
                    ("Ticket", {"code": 6, "rack": 2, "audit": 1, "rush": 0}))
    width = 11 if edited else 10
    mem = {k: (v["width"], v["depth"]) for k, v in ir["memories"].items()}
    if mem != {f"{key}$slots": (width, depth) for key in channels}:
        raise ValueError(mem)
    for key in channels:
        for suffix in ("head", "data"):
            layout = ir["signals"][f"{key}${suffix}"].get("layout")
            if not typed:
                if layout:
                    raise ValueError(layout)
            elif (not layout or layout["name"] != name or layout["width"] != width
                  or {f["name"]: f["low"] for f in layout["fields"]} != fields):
                raise ValueError((key, suffix, layout))
    return len(mem) * width * depth


def inject(work, exe, edited, typed, text, rows):
    """Every mutation starts from the same D=2 answer, never from the last error."""
    path = work / "fault.xum"
    isolated = isolated_run(work, exe)
    args = ("fault.xum", "-P", "D=2", "--events", "d2.jsonl")

    def mismatch(broken, event, signal):
        path.write_text(broken)
        p = subprocess.run([exe, *args], cwd=work, capture_output=True, text=True, timeout=60)
        if (p.returncode != 1 or f"E_MISMATCH: event {event} signal={signal} " not in p.stderr
                or len(p.stdout.splitlines()) != event - 1):
            raise ValueError((p.stderr, len(p.stdout.splitlines())))

    def replay_ok():
        observed = [json.loads(s) for s in isolated(*args).splitlines()]
        if observed != trace(rows):
            raise ValueError("isolated replay")

    name, binding = ("Notice", "sent") if edited else ("Ticket", "receipt")
    declaration, = (s for s in text.splitlines() if "struct " in s)
    other = text.replace(declaration, declaration + "\n" + declaration.replace(name, "Other"))
    if edited:
        broken = other.replace("let sent = Notice(", "let sent = Other(")
        reordered = text.replace("last: bit, lane: uint[3], load: uint[6], bad: bit",
                                 "bad: bit, lane: uint[3], load: uint[6], last: bit")
    else:
        if typed:
            alternative = "Other(code = receipt.code, rack = receipt.rack, audit = receipt.audit, rush = receipt.rush)"
            broken = other.replace(", receipt)", ", " + alternative + ")")
            path.write_text(other.replace("let answer =", "let answer: Other ="))
            isolated(*args, error="E_TYPE: expected Other with matching layout, got Ticket")
        else:
            broken = other.replace("let receipt = Ticket(", "let receipt = Other(")
        mismatch(text.replace("code = code, rack = rack", "code = rack, rack = code"), 28, "result")
        dropped = text.replace("accept query(advance)", "accept query(!pause)")
        mismatch(dropped, 36, "stamp")
        # Ignore upstream status and pinpoint the first missing return at the sink.
        events = "".join(json.dumps(dict(inputs=pins)) + "\n" for pins, _ in rows[:78])
        replay = [json.loads(line) for line in isolated(*args[:-1], "-", data=events.encode()).splitlines()]
        sink = ("valid", "result", "source_id", "audited", "urgent")
        first = next((r["event"], k, expected[k], r["after"][k])
                     for r, (_, expected) in zip(replay, rows) if "after" in r
                     for k in sink if expected[k] != r["after"][k])
        if first != (78, "result", 2, 13):
            raise ValueError(first)
        reordered = text.replace("audit: bit, rush: bit", "rush: bit, audit: bit")
    if typed:
        path.write_text(reordered)
        replay_ok()
    elif edited:
        mismatch(reordered, 148, "fault")
    else:
        mismatch(reordered, 16, "stamp")
    if broken == other or text == reordered:
        raise ValueError(binding)
    path.write_text(broken)
    if typed:
        isolated(*args, error=f"E_TYPE: expected {name} with matching layout, got Other")
    else:
        replay_ok()
    path.write_text(text)
    replay_ok()


def trace(rows):
    summary = dict(engine="interpreter", status="ok", events=len(rows), checked=len(rows))
    return [dict(event=i, after=expected) for i, (_, expected) in enumerate(rows, 1)] + [summary]


def check(work, exe, edited, arm):
    src = HERE / "edit" / arm / "first.xum" if edited else HERE / f"{arm}.xum"
    top = "notify" if edited else "lookup"
    text = src.read_text()
    (work / "design.xum").write_text(text)
    data = {d: stimuli(work, edited, d) for d in (2, 4, 8)}
    requests = [dict(version=1, top="design.xum", params={"D": d}, emit=[*FORMATS, "ir"],
                     events=f"d{d}.jsonl") for d in (*data, 2)]
    replies = session(work, exe, requests)
    if replies[-1]["artifacts"] != replies[0]["artifacts"] or replies[-1]["trace"] != trace(data[2][0]):
        raise ValueError("D=2 restoration")
    results = {}
    for (depth, (rows, stats)), req, reply in zip(data.items(), requests, replies):
        cold, = session(work, exe, [req])
        if not reply["ok"] or reply["trace"] != trace(rows) or cold["trace"] != trace(rows):
            raise ValueError((depth, reply.get("diagnostic")))
        artifacts = reply["artifacts"]
        if cold["artifacts"] != artifacts:
            raise ValueError("warm/cold mismatch")
        bits = check_ir(artifacts["ir"], depth, edited, arm == "typed")
        if depth == 2:
            inject(work, exe, edited, arm == "typed", text, rows)
        bench(work, top, rows, edited)
        costs = {fmt: replay(work, top, fmt, artifacts[fmt], len(rows)) for fmt in FORMATS}
        results[depth] = dict(events=len(rows), stats=stats, memory_bits=bits, costs=costs)
        print(top, arm, depth, stats["delivered"], costs, flush=True)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    results = {}
    for edited in (False, True):
        top = "notify" if edited else "lookup"
        results[top] = {}
        for arm in ("plain", "typed"):
            with TemporaryDirectory() as tmp:
                results[top][arm] = check(Path(tmp), args.compiler.resolve(strict=True), edited, arm)
    args.report.write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    main()
