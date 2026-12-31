"""Exercise one executable on independent clock trajectories in fresh directories."""

from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from ..stage5.runner import edit
from ..stage6a.oracle import _check
from ..syntax.verify_rtl import ROOT, ToolFailure, run, write_dut, yosys_read
from .cases import CASES

TARGETS = ("interpreter", "sv", "v")
FAULT_EVENT = 5
FAULT_DETAIL = f"event {FAULT_EVENT} signal=q expected=1 actual=0"

# Inventory, port order, stimuli and observations in 796711fbd2d6.
DIGEST = "dacf86ba9b00bc6b2297edda2850cf4ecdc5d86ca383ce807eea139d7f362b16"


def jobs():
    # Preserve the original reference coordinates in the signed-off corpus.
    data = [(c.name, str(c.source.relative_to(ROOT).with_suffix(".xdl")), c.top, c.inputs, c.outputs, c.events)
            for c in CASES]
    payload = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    if sha256(payload).hexdigest() != DIGEST:
        raise ValueError("configuration or event drift in 6b reference")
    cases = {case.name: case for case in CASES}
    for target in TARGETS:
        for case in CASES:
            yield target, "trace", case
        yield target, "fault", cases["rising"]
        yield target, "cdc", cases["level"]
        if target != "interpreter":
            yield target, "synthesis_refusal", cases["both"]


def bench(case):
    # SV static initialization establishes the baseline without X->0/X->1 edges.
    # Assign all subsequent pins together, including simultaneous clocks. Wait for
    # nonblocking updates and continuous assignments before observing the outputs.
    lines = ["module tb;"]
    for pin in case.inputs:
        init = f" = 1'b{case.events[0][0][pin]}" if pin.startswith("clk") else ""
        lines.append(f"logic {pin}{init};")
    outputs = ", ".join(case.outputs)
    lines.extend([f"wire {outputs};", f"{case.top} dut(.*);", "initial begin", "#1;"])
    for i, (inputs, _) in enumerate(case.events, 1):
        bits = "".join(str(inputs[name]) for name in case.inputs)
        lines.append(f"{{{', '.join(case.inputs)}}} = {len(bits)}'b{bits};")
        lines.append(f'#1; $display("{i} %b", {{{outputs}}});')
    lines.extend(['$display("DONE");', "end", "endmodule"])
    return "\n".join(lines) + "\n"


def verify_rtl(case, text, fault):
    lines = text.splitlines()
    if len(lines) != len(case.events) + 1 or lines[-1] != "DONE":
        raise ValueError(f"incomplete RTL run: {text[:180]}")
    for i, (inputs, outputs) in enumerate(case.events, 1):
        bits = "".join("x" if outputs[p] is None else str(outputs[p]) for p in case.outputs)
        if lines[i-1] != f"{i} {bits}":
            if fault and i == FAULT_EVENT and bits == "1" and lines[i-1] == f"{i} 0":
                return
            raise ValueError(f"event {i} inputs={inputs} expected={outputs} got {lines[i-1]!r}")
    if fault:
        raise ValueError("missed injected fault")


def synthesize(work, case, target):
    count = {"phases": 2, "level": 5, "level_reversed": 5}.get(case.name, 1)
    cell = {"high": "$_DLATCH_P_", "low": "$_DLATCH_N_"}.get(case.name, "*DFF*")
    run(work, "yosys", "-q", "-p",
        f"{yosys_read(target)}; synth -top {case.top} -noabc; check -assert; "
        f"select -assert-count {count} t:{cell}; write_json netlist.json")
    ports = json.loads((work / "netlist.json").read_text())["modules"][case.top]["ports"]
    actual = {p: (info["direction"], len(info["bits"])) for p, info in ports.items()}
    expected = {p: ("input", 1) for p in case.inputs} | {p: ("output", 1) for p in case.outputs}
    if actual != expected:
        raise ValueError(f"expected ports {expected}, got {actual}")
    return count


def vectors(case, checks):
    return "".join(json.dumps(dict(inputs=pins, expect=outputs) if checks else dict(inputs=pins))
                   + "\n" for pins, outputs in case.events)


def verify_sim(case, proc, checks, fault):
    lines = proc.stdout.splitlines()
    if fault:
        prefix = f"input.xum:7:19: E_MISMATCH: {FAULT_DETAIL} inputs="
        if (proc.returncode != 1 or len(lines) != FAULT_EVENT - 1 or
                not proc.stderr.startswith(prefix)):
            raise ValueError(f"expected {prefix} and exit 1, got {proc.returncode}, {proc.stderr!r}")
        inputs = re.match(r"\{[^}]*\}", proc.stderr[len(prefix):])
        _check(inputs[0] if inputs else "", case.events[FAULT_EVENT-1][0], "fault inputs")
    else:
        n = len(case.events)
        if proc.returncode or proc.stderr or len(lines) != n + 1:
            raise ValueError(f"exit {proc.returncode}, {len(lines)} lines: {proc.stderr}")
        _check(lines.pop(), dict(engine="interpreter", status="ok", events=n,
                                 checked=n if checks else 0), "completion")
    for i, line in enumerate(lines, 1):
        inputs, after = case.events[i-1]
        _check(line, dict(event=i, after=after), f"event {i} inputs={inputs}")


def invoke(work, binary, args, stdin=""):
    return subprocess.run([str(binary), "input.xum", *args], cwd=work, env={"PATH": ""},
                          capture_output=True, text=True, input=stdin, timeout=15)


def exercise(work, binary, target, test, case):
    source = case.source.read_text()
    fault = test == "fault"
    if fault:
        source = edit(source, "enable ? d : sample", "enable ? !d : sample")
    if test == "cdc":
        source = edit(source, "drive seen_out = sampled", "drive seen_out = held")
    (work / "input.xum").write_text(source)
    sim = target == "interpreter"
    args = ["--events", "-"] if sim else ["--emit", target]
    if test in ("cdc", "synthesis_refusal"):
        proc = invoke(work, binary, args, vectors(case, False) if sim else "")
        code = "E_CDC" if test == "cdc" else "E_TARGET"
        loc = "17:26" if test == "cdc" else r"\d+:\d+"
        match = re.match(rf"input\.xum:{loc}: {code}: (.*)", proc.stderr)
        if proc.returncode != 1 or proc.stdout or not match:
            raise ValueError(f"expected {code} and exit 1, got {proc.returncode}: {proc.stderr}")
        if test == "cdc" and not {"src", "dst", "held"} <= set(re.findall(r"\w+", match[1])):
            raise ValueError(f"missing CDC signal or domain: {proc.stderr}")
        return dict(diagnostic=code)
    stats = {}
    if sim:
        for checks in ([True] if fault else [False, True]):
            proc = invoke(work, binary, args, vectors(case, checks))
            verify_sim(case, proc, checks, fault)
            stats["with_checks" if checks else "inputs_only"] = "ok"
    else:
        if case.name == "both":
            args.append("--sim-rtl")
        proc = invoke(work, binary, args)
        if proc.returncode or proc.stderr or not re.search(r"// xumi:input\.xum:\d+:\d+", proc.stdout):
            raise ValueError(f"missing annotated RTL or exit {proc.returncode}: {proc.stderr}")
        write_dut(work, proc.stdout, target)
        (work / "tb.sv").write_text(bench(case))
        run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", f"dut.{target}", "tb.sv")
        verify_rtl(case, run(work, "vvp", "sim"), fault)
        if case.name != "both" and not fault:
            stats["state_bits"] = synthesize(work, case, target)
    if fault:
        stats["first_difference"] = FAULT_DETAIL
    else:
        stats["events"] = len(case.events)
    return stats


def accept(binary):
    plan = list(jobs())
    rows = [dict(target=t, test=test, case=c.name, source=str(c.source.relative_to(ROOT)),
                 status="not_run") for t, test, c in plan]
    report = dict(executable=str(binary), status="not_run", results=rows)
    try:
        report["sha256"] = sha256(binary.read_bytes()).hexdigest()
        report["version"] = subprocess.run([str(binary), "--version"], env={"PATH": ""},
                                           capture_output=True, text=True, check=True,
                                           timeout=10).stdout.strip()
        for row, job in zip(rows, plan):
            try:
                with TemporaryDirectory() as tmp:
                    row.update(exercise(Path(tmp), binary, *job), status="ok")
            except subprocess.TimeoutExpired as exc:
                row.update(status="timeout", error=str(exc))
            except (ToolFailure, OSError) as exc:
                row.update(status="tool_error", error=str(exc))
            except (KeyError, ValueError) as exc:
                row.update(status="mismatch", error=str(exc))
        if report["sha256"] != sha256(binary.read_bytes()).hexdigest():
            raise ValueError("compiler changed during acceptance")
        report["status"] = "ok" if all(r["status"] == "ok" for r in rows) else "failed"
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        report.update(status="tool_error", error=str(exc))
    return report
