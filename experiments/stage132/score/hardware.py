"""Check rejected event prefixes and synthesizable traces including unknown output bits."""
import json
import subprocess

from experiments.stage13.hardware import logic
from experiments.stage7a.runner import check_ports
from experiments.stage78lang.replay import bench, call, compare, require, word
from experiments.stage91.widths.cost import FORMATS


def collision(work, cmd, case, bank, event, change, address):
    # Keep inputs stable around the coincident edges and check the entire streamed prefix.
    pins = [p.copy() for p, _ in case.rows[:event]]
    for p in pins[-2:]:
        require(p[change] == 0, p)
        p[change] = 1
    (work/"fault.jsonl").write_text("".join(json.dumps(dict(inputs=p)) + "\n" for p in pins))
    run = subprocess.run([*cmd, "--events", "fault.jsonl", "--known-bits"], cwd=work,
                         capture_output=True, text=True, timeout=60)
    wanted = f"E_RAM_COLLISION: event {event}: simultaneous read and write to {bank} at address {address} "
    require(run.returncode == 1 and wanted in run.stderr, (case.name, run.stderr))
    prefix = zip(case.rows[:event-1], run.stdout.splitlines(), strict=True)
    for i, ((_, expected), line) in enumerate(prefix, 1):
        after = {}
        for pin, bits in expected.items():
            known = int("".join("0" if bit == "x" else "1" for bit in bits), 2)
            after[pin] = dict(value=int(bits.replace("x", "0"), 2), known=known)
        require(json.loads(line) == dict(event=i, after=after), (case.name, i, line))


def replay(work, case, source):
    language = "-g2012" if source.endswith(".sv") else "-g2001"
    call(work, "iverilog", language, "-s", "bench", "-o", "sim", source, "bench.v")
    actual = [dict(zip(case.outputs, line.split(), strict=True))
              for line in call(work, "vvp", "sim").splitlines()]
    return compare(case.rows, actual)


def hardware(work, cmd, case, hand, expected_fault, inspect=None):
    (work/"bench.v").write_text(bench(case.inputs, case.outputs, case.top, len(case.rows)))
    (work/"rows.txt").write_text("".join("".join(word(p[k], w) for k, w in case.inputs.items())
                                         + "\n" for p, _ in case.rows))
    designs = {f: (f"dut.{f}", reader) for f, reader in FORMATS.items()}
    if hand is not None:
        designs["hand"] = ("hand.sv", "read_verilog -sv")
    costs = {}
    for fmt, (source, reader) in designs.items():
        text = hand if fmt == "hand" else call(work, *cmd, "--emit", fmt, "--no-source-comments")
        (work/source).write_text(text)
        if source.endswith((".v", ".sv")):
            language = "-g2012" if source.endswith(".sv") else "-g2001"
            call(work, "iverilog", language, "-tnull", "-s", case.top, source)
        call(work, "yosys", "-qp",
             f"{reader} {source}; hierarchy -check -top {case.top}; proc; check -assert; "
             "write_verilog -noattr raw.v; synth -flatten -noabc; check -assert; scc -expect 0; "
             "write_json cells.json; write_verilog -noattr mapped.v")
        top = json.loads((work/"cells.json").read_bytes())["modules"][case.top]
        check_ports(top, case.inputs, case.outputs)
        costs[fmt] = logic(top)
        if inspect:
            inspect(work, case, fmt, top)
        for dut in ("raw.v" if reader == "read_rtlil" else source, "mapped.v"):
            fault = replay(work, case, dut)
            require(fault == expected_fault, (case.name, fmt, dut, fault, expected_fault))
    return costs
