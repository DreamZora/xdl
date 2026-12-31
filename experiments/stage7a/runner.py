"""Exercise a single compiler binary on independent hierarchy and edit checks."""

from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ..stage5.runner import edit
from ..stage6a.oracle import _check, _unique_object, vectors_text, verify_trace
from ..syntax import check, check_instances
from ..syntax.verify_rtl import ToolFailure, run, write_dut, yosys_read
from . import session
from .oracle import (BANK_EDGES, COUNTER, DIGEST, FAULT, LANE, WIDTHS, bank,
                     bank_inputs, bank_samples, fingerprint, pairs)

TARGETS = ("interpreter", "sv", "v")


def hierarchy(width):
    if width is None:
        return {"Bank": {f"c{i}": f"Counter$W${w}" for i, w in enumerate(WIDTHS)},
                "Counter$W$8": {}, "Counter$W$16": {}}
    expected = {"Pair": {}}
    for instance, w in (("narrow", width), ("wide", width * 2)):
        lane, leaf = f"Lane$W${w}", f"Counter$W${w}"
        expected["Pair"][instance] = lane
        expected[lane] = {"counter": leaf}
        expected[leaf] = {}
    return expected


def check_hierarchy(modules, expected, *, netlist=False):
    """Require the real instances, not just modules with the right names."""
    if set(modules) != set(expected):
        raise ValueError(f"expected definitions {sorted(expected)}, got {sorted(modules)}")
    for name, children in expected.items():
        if netlist:
            actual = {k: v["type"] for k, v in modules[name]["cells"].items()
                      if v["type"] in modules}
        else:
            actual = {k: v["definition"] for k, v in modules[name].get("instances", {}).items()}
        if actual != children:
            raise ValueError(f"{name}: expected {children}, got {actual}")


def interface(width):
    domain = SimpleNamespace(reset="rst", clock="clk", edge="rising", active_high=True,
                             async_sync=False)
    return SimpleNamespace(name="Pair", inputs=dict(clk=1, rst=1, en_a=1, en_b=1),
                           outputs=dict(a=width, b=width * 2),
                           latch=None, domains={"default": domain})


def pair_rtl(work, rtl, target, case, fault=False):
    width = case.params["W"]
    design = interface(width)
    write_dut(work, rtl, target)
    try:
        check.simulate(work, design, case.vectors, target)
    except ToolFailure as exc:
        if fault and exc.tool == "vvp" and "sample 2: a=00000000 expected_a=00000001 inputs=010" in str(exc):
            return
        raise
    if fault:
        raise ValueError("missed swapped enable")
    run(work, "yosys", "-q", "-p",
        f"{yosys_read(target)}; hierarchy -check -top Pair; proc; check -assert; "
        "write_json pair.json; synth -top Pair -noabc; check -assert")
    modules = json.loads((work / "pair.json").read_text())["modules"]
    check_hierarchy(modules, hierarchy(width), netlist=True)
    check_ports(modules["Pair"], design.inputs, design.outputs)


def check_ports(module, inputs, outputs):
    ports = {n: (p["direction"], len(p["bits"])) for n, p in module["ports"].items()}
    expected = {k: ("input", w) for k, w in inputs.items()}
    expected.update({k: ("output", w) for k, w in outputs.items()})
    if ports != expected:
        raise ValueError(f"expected ports {expected}, got {ports}")


def bank_rtl(work, rtl, target):
    check_instances.verify(work, rtl, target)
    modules = json.loads((work / "bank.json").read_text())["modules"]
    check_hierarchy(modules, hierarchy(None), netlist=True)
    check_ports(modules["Bank"], dict(clk=1, rst=1, en=64),
                {f"q{i}": w for i, w in enumerate(WIDTHS)})


def check_fault(result, case):
    prefix = f"Pair.xum:9:26: E_MISMATCH: {FAULT} inputs="
    lines = result.stdout.splitlines()
    if result.returncode != 1 or len(lines) != 1 or not result.stderr.startswith(prefix):
        raise ValueError(f"expected {prefix} after one sample, got exit {result.returncode} "
                         f"and {result.stderr[:300]!r}")
    _check(lines[0], dict(sample=1, before=None, after=case.vectors[0][1]), "first sample")
    inputs, _ = json.JSONDecoder(object_pairs_hook=_unique_object).raw_decode(result.stderr[len(prefix):])
    _check(json.dumps(inputs), case.vectors[1][0], "fault inputs")


def invoke(work, command, *options, output=subprocess.PIPE, timeout=15):
    return subprocess.run([*command, *options], cwd=work, stdout=output, stderr=subprocess.PIPE,
                          env={"PATH": ""}, stdin=subprocess.DEVNULL, text=True, timeout=timeout)


def success(result):
    if result.returncode or result.stderr:
        raise ValueError(f"compiler exit {result.returncode}: {result.stderr[:400]}")
    return result.stdout


def pair_sim(work, command, case, fault):
    for checks in ((True,) if fault else (False, True)):
        (work / "vectors.jsonl").write_text(vectors_text(case, checks=checks))
        result = invoke(work, command, "--sim", "vectors.jsonl")
        if fault:
            check_fault(result, case)
        else:
            verify_trace(case, success(result), checks=checks)


def bank_sim(work, command):
    # Avoid holding 8 million observed integers in memory. The candidate receives
    # no expected values. Compare all 64 ports even during the 65535-edge run.
    with (work / "vectors.jsonl").open("w") as stream:
        for rst, mask in bank_inputs():
            print(json.dumps(dict(inputs=dict(rst=rst, en=mask))), file=stream)
    with (work / "trace.jsonl").open("w+") as trace:
        success(invoke(work, command, "--sim", "vectors.jsonl", output=trace, timeout=240))
        trace.seek(0)
        for expected in bank_samples():
            _check(trace.readline(), expected, f"sample {expected['sample']}")
        _check(trace.readline(), dict(engine="interpreter", status="ok", samples=BANK_EDGES,
                                      checked=0), "completion")
        if trace.readline():
            raise ValueError("extra output after Bank completion")


def exercise(work, binary, target, name, snapshot):
    if target == "session":
        return session.verify(binary)
    is_bank = snapshot is None
    fault = name == "fault"
    top = "Bank" if is_bank else "Pair"
    command = [binary, f"{top}.xum", "--lib", "Counter.xum"]
    if is_bank:
        (work / "Bank.xum").write_text(bank())
        (work / "Counter.xum").write_text(COUNTER.read_text())
        width = None
    else:
        width = snapshot.case.params["W"]
        source = snapshot.source
        if fault:
            source = edit(source, "run = en_a", "run = en_b")
        (work / "Pair.xum").write_text(source)
        (work / "Lane.xum").write_text(LANE.read_text())
        (work / "Counter.xum").write_text(snapshot.leaf)
        command.extend(["--lib", "Lane.xum", "-P", f"W={width}"])
    if target == "interpreter":
        ir = json.loads(success(invoke(work, command, "--emit", "ir")), object_pairs_hook=_unique_object)
        if ir["format"] != "xumi-project-v1" or ir["top"] != top:
            raise ValueError(f"expected project IR for {top}")
        check_hierarchy(ir["definitions"], hierarchy(width))
        if is_bank:
            bank_sim(work, command)
        else:
            pair_sim(work, command, snapshot.case, fault)
    else:
        rtl = success(invoke(work, command, "--emit", target))
        if is_bank:
            bank_rtl(work, rtl, target)
        else:
            pair_rtl(work, rtl, target, snapshot.case, fault)
    if fault:
        return dict(first_difference=FAULT)
    if is_bank:
        return dict(bank_edges=BANK_EDGES, lanes=len(WIDTHS))
    return dict(samples=len(snapshot.case.vectors))


def accept(binary: Path):
    cases = list(pairs())
    jobs = [(t, p.name, p) for t in TARGETS for p in cases]
    jobs += [(t, "fault", cases[1]) for t in TARGETS]
    jobs += [(t, "bank", None) for t in TARGETS]
    jobs.append(("session", "edits", None))
    rows = [dict(target=t, test=name, status="not_run") for t, name, _ in jobs]
    report = dict(executable=str(binary), status="not_run", results=rows)
    try:
        if fingerprint() != DIGEST:
            raise ValueError("7a inventory or reference drift")
        report["sha256"] = sha256(binary.read_bytes()).hexdigest()
        report["version"] = subprocess.check_output([binary, "--version"], timeout=10,
                                                     text=True, env={"PATH": ""}).strip()
        for row, job in zip(rows, jobs, strict=True):
            try:
                with TemporaryDirectory() as tmp:
                    row.update(exercise(Path(tmp), binary, *job), status="ok")
            except subprocess.TimeoutExpired as exc:
                row.update(status="timeout", error=str(exc))
            except (ToolFailure, OSError) as exc:
                row.update(status="tool_error", error=str(exc))
            except (AssertionError, ValueError, TypeError, KeyError, RuntimeError) as exc:
                row.update(status="mismatch", error=str(exc))
        if report["sha256"] != sha256(binary.read_bytes()).hexdigest():
            raise ValueError("compiler changed during acceptance")
        report["status"] = "ok" if all(r["status"] == "ok" for r in rows) else "failed"
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        report.update(status="tool_error", error=str(exc))
    return report
