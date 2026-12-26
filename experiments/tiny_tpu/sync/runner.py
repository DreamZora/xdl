"""Replay unmodified N2 and the synchronous N3.1 extension separately."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ...stage6a.oracle import vectors_text, verify_trace
from ...stage7a.runner import invoke, success
from ..__main__ import digest
from ..full.__main__ import inventory
from ..full.oracle import vectors
from ..full.project import project
from ..replay import interpret
from . import manifest, materialize
from .oracle import events, samples, workload


def program(work, binary):
    top, *libs = materialize(work)
    command = [binary, top.name]
    for path in libs:
        command.extend(("--lib", path.name))
    return command


def implicit(work, command, rows, jit=None):
    case = SimpleNamespace(vectors=samples(rows))
    text = vectors_text(case)
    (work / "edges.jsonl").write_text(text)
    output = success(invoke(work, command, "--sim", "edges.jsonl"))
    verify_trace(case, output)
    result = dict(edges=len(case.vectors), vectors_sha256=sha256(text.encode()).hexdigest(),
                  trace_sha256=sha256(output.encode()).hexdigest())
    if jit:
        proc = invoke(work, [jit, *command[1:]], "--sim", "edges.jsonl", "--engine", "orc")
        if (proc.returncode != 1 or proc.stdout or "E_TARGET:" not in proc.stderr
                or "got 512 bits" not in proc.stderr):
            raise ValueError(f"expected ORC refusal before the first edge: {proc.stderr}")
        result["orc_rejection"] = dict(compiler=digest(jit), diagnostic=proc.stderr.strip())
    return result


def n2(binary):
    """Directly exercise the original async version, including a reset while loading."""
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        old = project(work, binary)
        rows = list(vectors())
        result = inventory(rows) | interpret(work, old, rows, None)
        # t=3 of the first block, just after the rising edge. Holding the
        # output here is *wrong* for N2. The async reset must clear it.
        probe = rows[:10]
        held = probe[-1]["expect"]
        probe.append(dict(inputs=dict(probe[-1]["inputs"], rst_n=0), expect=held))
        fault = (11, "dbg_fsm_state", 1, 0)
        interpret(work, old, probe, fault)
        result["first_pulse_difference"] = list(fault)
        return result


def replay(binary, work, jit=None):
    rows = list(events())
    command = program(work, binary)
    report = dict(compiler=digest(binary), sources=manifest(work), n2=n2(binary),
                  coverage=workload(rows), explicit=interpret(work, command, rows, None),
                  implicit=implicit(work, command, rows, jit))
    return report
