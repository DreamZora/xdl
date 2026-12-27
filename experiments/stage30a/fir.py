"""Factor the FIR migration, preserving the public traces and equal synthesis inputs."""

from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage5.runner import edit
from ..stage7a.runner import check_ports, invoke, success
from ..stage7d.measure import digest
from ..stage8b.hardware.runner import replay
from ..stage8b.simulation.runner import events
from ..stage8b.simulation.trace import implicit, samples
from ..stage26dsp.cases import corpus, fault_edit
from ..syntax.verify_rtl import check_language, run
from .circuits import CASES, FULL, prepare
from .net import TARGETS, checkpoints, start, summary, synth


def measure(compiler, data, tag, t):
    with TemporaryDirectory(prefix="fir-") as tmp:
        work = Path(tmp) / "experiments/stage26dsp/fir"
        work.mkdir(parents=True)
        cmd = prepare(work, compiler, tag)
        if t == "sv":
            (work / "pins.jsonl").write_text(samples(data.rows))
            text = success(invoke(work, cmd, "--sim", "pins.jsonl"))
            implicit(data.rows, data.case.ports[1], text)
        file = "dut." + (t if t in ("sv", "v") else "il")
        out = work / file
        out.write_text(success(invoke(work, cmd, "--emit", t)))
        m = synth(work, t, "Fir5")
        check_ports(m, dict(clk=1, **data.case.ports[0]), data.case.ports[1])
        record = dict(summary(m, fir=True), sha256=digest(out))
        if tag not in FULL:
            return record
        if t == "v":
            record["trace"] = checkpoints(work, m)
        if t in ("sv", "v"):
            check_language(work, t)
            raw = file
        else:
            run(work, "yosys", "-q", "-p", start(t, "Fir5") + "write_verilog -noattr raw.v")
            raw = "raw.v"
            check_language(work, "v", "raw")
        check_language(work, "v", "mapped")
        replay(work, data.case, data.rows, raw, None)
        record["replayed"] = len(data.rows)
        if tag in ("old", "MERN"):
            record["legacy"] = summary(synth(work, t, "Fir5", legacy=True), fir=True)
        else:
            src, old, new, expected = fault_edit(data, "zero_extend", True)
            path = work / src
            path.write_text(edit(path.read_text(), old, new))
            if t == "sv":
                events(work, cmd, data.rows, data.case.ports[1], expected=expected)
            out.write_text(success(invoke(work, cmd, "--emit", t)))
            synth(work, t, "Fir5")
            if raw != file:
                run(work, "yosys", "-q", "-p", start(t, "Fir5") + "write_verilog -noattr raw.v")
            replay(work, data.case, data.rows[:expected[0]], raw, expected)
            record["fault"] = expected
        return record


def compare(compiler, workers):
    data = corpus("fir")
    rows = {tag: {} for tag in CASES}
    tasks = [(tag, t) for tag in (*FULL, *(k for k in CASES if k not in FULL)) for t in TARGETS]
    values = workers.map(lambda args: measure(compiler, data, *args), tasks)
    for (tag, t), record in zip(tasks, values, strict=True):
        rows[tag][t] = record
        if t == "gates":
            print(tag, [x["cells"] for x in rows[tag].values()], flush=True)
    return dict(inputs=data.details, cases=rows)
