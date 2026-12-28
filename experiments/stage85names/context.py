"""Python-only alternatives for child declarations, selected names and emitted pins."""
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ..round2.names import Probe, REDUCED, body, parse
from ..syntax import gates, rtlil, systemverilog
from . import check, digest, hint


def pair(exe, word):
    child = f"module Child(in x:bit,out {word}:bit){{drive {word}=x}}"
    top = f"module Parent(in x:bit,out y:bit){{inst c=Child(x=x) drive y=c.{word}}}"
    result = hint(exe, "Parent.xdl", {"Parent.xdl": top, "Child.xdl": child})
    check(result["checked"] and result["first"]["primary"]["file"] == "Parent.xdl", word)
    leaf = parse(child, "reduced").design
    rejected = {}
    for policy in ("context", "reduced"):
        if policy == "context":
            try:
                parse(child, policy)
            except ValueError as e:
                check("E_NAME:" in str(e), e)
                rejected["declaration"] = str(e)
        # Even if one allowed the output declaration, test the caller
        # separately by supplying the exact same child signature.
        caller = Probe(top, policy)
        caller.header({})
        step = body(caller)
        check(next(step)[1] == "Child", "expected one child")
        try:
            step.send(leaf.signature())
        except ValueError as e:
            check(policy == "context" and "E_NAME:" in str(e), e)
            rejected["selection"] = str(e)
        except StopIteration:
            check(policy == "reduced", word)
        else:
            raise ValueError("unexpected second instance")
    check(set(rejected) == {"declaration", "selection"}, "context changed")
    designs = (leaf, caller.design)
    outputs = {}
    with TemporaryDirectory() as tmp:
        for fmt, read in (("sv", "read_verilog -sv"), ("v", "read_verilog"),
                          ("rtlil", "read_rtlil"), ("gates", "read_rtlil")):
            if fmt in ("v", "sv"):
                code = "".join(systemverilog.emit(d, target=fmt) for d in designs)
            else:
                emitter = gates if fmt == "gates" else rtlil
                code = "".join(emitter.emit(d) for d in designs)
            check(word in code, "missing pin")
            (Path(tmp)/"dut").write_text(code)
            script = (f"{read} dut; hierarchy -check -top Parent; flatten; check -assert; "
                      "sat -verify -set x 0 -prove y 0; sat -verify -set x 1 -prove y 1")
            subprocess.run(["yosys", "-q", "-p", script], cwd=tmp, timeout=15, check=True)
            outputs[fmt] = digest(code)
    return dict(current=result["first"], restricted=rejected, reduced=outputs)


def compare(exe):
    return {key: pair(exe, key) for key in sorted(REDUCED)}
