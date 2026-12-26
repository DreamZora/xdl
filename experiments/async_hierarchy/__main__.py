"""Replay the N1b.1 asynchronous pipeline with explicit events and four output formats."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage5.runner import edit
from ..stage6a.oracle import _check
from ..stage7a.runner import check_hierarchy, check_ports, invoke, success
from ..syntax.verify_rtl import ROOT, check_language, run, write_dut, yosys_read

SOURCE = ROOT / "examples/async_hierarchy"
TARGETS = ("sv", "v", "rtlil", "gates")
# Hand-written. clk, active-low reset, run, data; first, second, tail.
# Invert only the two control inputs for the other three configurations.
ROWS = (
    "0111xxx", "0011003", "0111003",  # baseline, assertion, release
    "1111100", "0112100", "1112210", "0113210", "1113321",
    "0100321", "1100321",              # hold on an active edge
    "1012003", "1112003", "0112003", "1112200",  # reset pulse between edges
    "0113200", "1013003", "0013003", "1013003",  # assertion on edge, held over edge
    "0010003", "0101003", "1101003", "0113003", "1113300", "0110300",
    "0002003", "1002003", "1102003", "0102003",  # reset must also win when run=0
)
FAULTS = {
    "bypass": (4, "signal=second expected=0 actual=1"),
    "lost_pulse": (11, "signal=first expected=0 actual=3"),
}


def difference(fault):
    i, detail = FAULTS[fault]
    return f"event {i} {detail}"


def vectors(rising, high):
    for row in ROWS:
        clk, rst, enable, data, a, b, tail = [None if x == "x" else int(x) for x in row]
        yield dict(inputs=dict(clk=clk ^ (not rising), rst_n=rst ^ high, run=enable, data_in=data),
                   expect=dict(first=a, second=b, data_out=tail))


def testbench(rows):
    # Initialize the clock statically. Drive all pins at once and wait for
    # nonblocking assignments to settle before reading each observation.
    lines = ["module tb;", f"logic clk = {rows[0]['inputs']['clk']};",
             "logic rst_n, run; logic [1:0] data_in; wire [1:0] first, second, data_out;",
             "Pipeline dut(.*);", "initial begin", "#1;"]
    for i, row in enumerate(rows, 1):
        p = row["inputs"]
        lines.append(f"{{clk,rst_n,run,data_in}} = 5'b{p['clk']}{p['rst_n']}{p['run']}{p['data_in']:02b};")
        lines.append(f'#1; $display("{i} %b %b %b", first, second, data_out);')
    return "\n".join(lines + ['$display("DONE");', 'end', 'endmodule', ''])


def verify_trace(rows, text, fault):
    lines = text.splitlines()
    if len(lines) != len(rows) + 1 or lines[-1] != "DONE":
        raise ValueError("incomplete hardware replay")
    for i, row in enumerate(rows, 1):
        fields = lines[i - 1].split()
        if (len(fields) != 4 or fields[0] != str(i) or
                any(b not in ("00", "01", "10", "11", "xx") for b in fields[1:])):
            raise ValueError(f"bad observation at event {i}")
        for (name, want), bits in zip(row["expect"].items(), fields[1:], strict=True):
            if bits != ("xx" if want is None else f"{want:02b}"):
                actual = int(bits, 2) if bits.isnumeric() else bits
                detail = f"event {i} signal={name} expected={want} actual={actual}"
                if fault and detail == difference(fault):
                    return
                raise ValueError(f"{detail} inputs={row['inputs']}")
    if fault:
        raise ValueError("injected fault escaped detection")


def interpret(work, command, rows, fault):
    (work / "events.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    proc = invoke(work, command, "--events", "events.jsonl")
    lines = proc.stdout.splitlines()
    if fault:
        expected = difference(fault)
        if (proc.returncode != 1 or len(lines) != FAULTS[fault][0] - 1
                or f"E_MISMATCH: {expected} inputs=" not in proc.stderr):
            raise ValueError(f"expected {expected}, got {proc.stderr}")
    else:
        success(proc)
        if len(lines) != len(rows) + 1:
            raise ValueError("incomplete event replay")
        _check(lines.pop(), dict(engine="interpreter", status="ok", events=len(rows),
                                 checked=len(rows)), "completion")
    for i, line in enumerate(lines, 1):
        _check(line, dict(event=i, after=rows[i-1]["expect"]), f"event {i}")


def check_controls(modules, rising, high):
    check_hierarchy(modules, {"Pipeline": {"a": "Stage", "b": "Stage"}, "Stage": {}}, netlist=True)
    top = modules["Pipeline"]
    check_ports(top, dict(clk=1, rst_n=1, run=1, data_in=2), dict(first=2, second=2, data_out=2))
    check_ports(modules["Stage"], dict(c=1, clear_n=1, enable=1, d=2), dict(q=2))
    for inst in ("a", "b"):
        for pin, parent in (("c", "clk"), ("clear_n", "rst_n")):
            if top["cells"][inst]["connections"][pin] != top["ports"][parent]["bits"]:
                raise ValueError(f"{inst}.{pin} must connect to {parent}")
    # After synthesis Yosys may absorb the enable into each flip-flop.
    for name, clk, rst, q, bit in (("Pipeline", "clk", "rst_n", "data_out", 1),
                                   ("Stage", "c", "clear_n", "q", 0)):
        module = modules[name]
        ports = module["ports"]
        state = []
        for cell in module["cells"].values():
            pins = cell["connections"]
            if "Q" not in pins:
                continue
            state.extend(pins["Q"])
            if cell["type"] == "$adff":
                p = cell["parameters"]
                valid = (int(p["CLK_POLARITY"], 2), int(p["ARST_POLARITY"], 2),
                         int(p["ARST_VALUE"], 2)) == (rising, high, bit * 3)
                c, r = "CLK", "ARST"
            else:
                code = ("P" if rising else "N") + ("P" if high else "N") + str(bit)
                valid = cell["type"] in (f"$_DFF_{code}_", f"$_DFFE_{code}P_")
                c, r = "C", "R"
            if not valid or pins[c] != ports[clk]["bits"] or pins[r] != ports[rst]["bits"]:
                raise ValueError(f"{name}: unexpected clock, reset or polarity in {cell}")
        if sorted(state) != sorted(ports[q]["bits"]):
            raise ValueError(f"{name}: state must drive {q} directly")


def hardware(work, command, target, rows, rising, high, fault):
    text = success(invoke(work, command, "--emit", target))
    if target in ("sv", "v"):
        write_dut(work, text, target)
        read = yosys_read(target)
        raw = f"dut.{target}"
    else:
        (work / "dut.il").write_text(text)
        read = "read_rtlil dut.il"
        raw = "raw.v"
    run(work, "yosys", "-q", "-p",
        f"{read}; hierarchy -check -top Pipeline; proc; check -assert; "
        "write_json raw.json; write_verilog -noattr raw.v; "
        "synth -top Pipeline -noabc; check -assert; write_json mapped.json; "
        "write_verilog -noattr mapped.v")
    for phase, source in (("raw", raw), ("mapped", "mapped.v")):
        check_controls(json.loads((work / f"{phase}.json").read_text())["modules"], rising, high)
        if source == f"{phase}.v":
            check_language(work, "v", phase)
        run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", source, "tb.sv")
        verify_trace(rows, run(work, "vvp", "sim"), fault)
    return sha256(text.encode()).hexdigest()


def negatives(work, command):
    top = (SOURCE / "Pipeline.xdl").read_text()
    stage = (SOURCE / "Stage.xdl").read_text()
    errors = {}
    for name, file, before, after, code, pin in (
            ("edge", "Stage", "rising", "falling", "E_CLOCK", "c"),
            ("clock", "Pipeline", "inst a = Stage(c = clk", "inst a = Stage(c = run", "E_CLOCK", "c"),
            ("polarity", "Stage", "async low", "async high", "E_RESET", "clear_n"),
            ("mode", "Stage", "async low", "sync low", "E_RESET", "clear_n"),
            ("reset", "Pipeline", "clear_n = rst_n, enable = run, d = data_in",
             "clear_n = run, enable = run, d = data_in", "E_RESET", "clear_n")):
        for unit, text in (("Pipeline", top), ("Stage", stage)):
            (work / f"{unit}.xdl").write_text(edit(text, before, after) if unit == file else text)
        proc = invoke(work, command, "--emit", "sv")
        if (proc.returncode != 1 or proc.stdout or not proc.stderr.startswith("Pipeline.xdl:8:")
                or f": {code}:" not in proc.stderr or f"a.{pin}" not in proc.stderr):
            raise ValueError(f"{name}: expected {code} at a.{pin}, got {proc.stderr}")
        errors[name] = code
    return errors


def replay(work, command, rising, high, fault=None):
    for unit in ("Pipeline", "Stage"):
        source = (SOURCE / f"{unit}.xdl").read_text()
        if not rising:
            source = edit(source, "rising(", "falling(")
        if high:
            source = edit(source, "async low(", "async high(")
        if fault == "bypass" and unit == "Pipeline":
            source = edit(source, "d = a.q", "d = data_in")
        (work / f"{unit}.xdl").write_text(source)
    rows = list(vectors(rising, high))
    if fault == "lost_pulse":
        # Drop the entire reset pulse at the input, leaving expected outputs intact.
        rows[10]["inputs"]["rst_n"] = int(not high)
    interpret(work, command, rows, fault)
    (work / "tb.sv").write_text(testbench(rows))
    outputs = {target: hardware(work, command, target, rows, rising, high, fault)
               for target in TARGETS}
    if fault:
        return dict(first_difference=difference(fault), outputs=outputs)
    return dict(events=len(rows), outputs=outputs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    binary = args.compiler.resolve(strict=True)
    if args.json and args.json.resolve() == binary:
        parser.error("choose a separate output file")
    command = [binary, "Pipeline.xdl", "--lib", "Stage.xdl"]
    digest = sha256(binary.read_bytes()).hexdigest()
    tools = [run(Path.cwd(), binary, "--version").splitlines()[0]]
    tools.extend(run(Path.cwd(), t, "-V").splitlines()[0] for t in ("iverilog", "yosys"))
    report = dict(compiler=digest, tools=tools, cases={})
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        for rising in (True, False):
            for high in (False, True):
                name = ("rising" if rising else "falling") + ("_high" if high else "_low")
                report["cases"][name] = replay(work, command, rising, high)
                print(f"{name}: {len(ROWS)} events on interpreter and four raw/mapped outputs")
        report["faults"] = {k: replay(work, command, True, False, k) for k in FAULTS}
        report["rejected"] = negatives(work, command)
    if sha256(binary.read_bytes()).hexdigest() != digest:
        raise ValueError("compiler changed during replay")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    for name in FAULTS:
        print(name, difference(name))
    print("rejected", report["rejected"])


if __name__ == "__main__":
    main()
