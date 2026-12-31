"""Candidate-only IR, cold SystemVerilog, hardware replay and interactive repair."""
from hashlib import sha256
from itertools import islice
import json
from time import perf_counter_ns
from types import SimpleNamespace

from xumi_tools.coverage import require
from ..conv.edits.session import fingerprint, session
from ..mcu.replay import command
from xumi_tools.process import execute, ToolFailure
from xumi_tools.process.vvp import plugins
from ..n4a.hardware.bench import freeze, check_log
from ..n4b import generate
from ..n4b.faults import FAULTS
from ..stage5.runner import edit
from ..stage7d.check_session import request
from ..stage7d.measure import digest, run
from . import HERE, compare, inventory, load


def arguments(compiler, folder):
    images = [arg for k, v in generate.IMAGES.items() for arg in ("--image", f"{k}={v}")]
    return [compiler, *command(folder, generate.TOP), *images]


def cold(folder, args):
    raw, error, ns, rss = run(args, folder)
    require(not error, f"unexpected stderr: {error[:300]}")
    return raw, dict(ns=ns, peak_kib=rss, bytes=len(raw), sha256=sha256(raw).hexdigest())


def vectors(folder):
    with (folder/"vectors.jsonl").open() as stream:
        yield from map(json.loads, stream)


def hardware(compiler, folder, profile):
    """Repack the independently checked 174-port trace, never an old SV output."""
    args = arguments(compiler, folder)
    ir, icost = cold(folder, [*args, "--emit", "ir"])
    stats = inventory(json.loads(ir))
    sv, scost = cold(folder, [*args, "--emit", "sv"])
    (folder/"dut.sv").write_bytes(sv)
    ports = SimpleNamespace(name=generate.TOP, inputs=generate.INPUTS, outputs=generate.OUTPUTS,
                            vectors=[(r["inputs"], r["expect"], r.get("before")) for r in vectors(folder)])
    frozen = freeze(folder, ports, top=generate.TOP)
    frozen["vectors_sha256"] = digest(folder/"vectors.jsonl")
    reference = load(HERE.parent/"n4b/hardware/results.json")["profiles"][profile]["trace"]
    compare(frozen, reference, f"{profile} raw trace")
    require(not frozen["omitted"], "missing observed port")
    start = perf_counter_ns()
    build = execute(folder, "iverilog", "-g2012", "-s", "tb", "-o", "sim", "dut.sv", "tb.v",
                    records=folder/"iverilog", inputs=["dut.sv", "tb.v"], outputs=["sim"], timeout=120)
    compiled = perf_counter_ns()
    if build.status != "ok":
        raise ToolFailure(build)
    sim = build.directory/"work"/"sim"
    (folder/"sim").write_bytes(sim.read_bytes())
    test = execute(folder, "vvp", "sim", inputs=["sim", "trace.hex", "dut.sv", "tb.v"],
                   records=folder/"vvp", timeout=180, runtime_files=plugins(sim), sample_resources=True,
                   expected_stdout=f"PASS {frozen['samples']}")
    end = perf_counter_ns()
    if test.status not in ("ok", "invalid_output"):
        raise ToolFailure(test)
    check_log(test.log("stdout"), frozen["signals"], frozen["samples"])
    return dict(ir=icost, sv=scost, inventory=stats, samples=frozen["samples"],
                trace_sha256=frozen["trace_sha256"], bench_sha256=frozen["bench_sha256"],
                compile_ns=compiled-start, run_ns=end-compiled)


def checked_trace(trace, expected):
    total = len(expected)
    compare(trace[-1], dict(checked=total, samples=total, status="ok", engine="interpreter"), "footer")
    require(len(trace) == total + 1, "wrong trace size")
    for n, (actual, row) in enumerate(zip(trace[:-1], expected, strict=True), 1):
        want = dict(sample=n, after=row["expect"], before=row.get("before"))
        require(want == actual, f"first replay difference at {n}")


def throughput(compiler, folder):
    data, cost = cold(folder, [*arguments(compiler, folder), "--sim", "vectors.jsonl", "--batch-size", "256"])
    expected = list(vectors(folder))
    checked_trace([json.loads(line) for line in data.splitlines()], expected)
    return dict(cost, samples=len(expected), samples_per_s=round(1e9*len(expected)/cost["ns"], 2))


def repair(compiler, folder):
    """Compare a live edit to a new V1 process before accepting each result."""
    main = folder/(generate.TOP+".xdl")
    original = main.read_text()
    _, old, bad, *_ = FAULTS["read_decode"]
    equivalent = "let cfg_read = !(slice(bridge.araddr, 31, 4) != 512)"
    schedule = {"original": old, "edited": equivalent, "broken": bad, "repaired": equivalent, "back": old}
    stimulus = folder/"short.jsonl"
    with (folder/"vectors.jsonl").open() as source:
        stimulus.write_text("".join(islice(source, 96)))
    expected = [json.loads(line) for line in stimulus.read_text().splitlines()]
    message = dict(version=1, top=main.name, images=generate.IMAGES, sim=stimulus.name, emit=["sv"],
                   libs=[name+".xdl" for name in load(folder/"project.json")["libraries"]])
    results = {}
    with session(folder, compiler, errors=True) as warm:
        try:
            for name, expression in schedule.items():
                text = edit(original, old, expression)
                start = perf_counter_ns()
                main.write_text(text)
                reply = request(warm, message)
                ns = perf_counter_ns()-start
                with session(folder, compiler, errors=name == "broken") as fresh:
                    reference = request(fresh, message)
                require(reply["ok"] == reference["ok"] == (name != "broken"), "wrong edit outcome")
                record = dict(ns=ns, source=digest(main))
                if name == "broken":
                    compare(reply, reference, "diagnostic")
                    d = reply["diagnostic"]
                    require(d["code"] == "E_MISMATCH" and d["event"]["index"] == 64
                            and d["event"]["signal"] == "cfg_arvalid" and d["event"]["phase"] == "after"
                            and "artifacts" not in reply, "failed to detect altered read decode")
                    record["diagnostic"] = d
                else:
                    for key in ("trace", "artifacts"):
                        require(reference[key] == reply[key], f"stale {key} after {name}")
                    checked_trace(reply["trace"], expected)
                    record.update(sv=fingerprint(reply["artifacts"]["sv"]), rebuilt=reply["rebuilt"])
                results[name] = record
        finally:
            main.write_text(original)
    require(results["original"]["sv"] == results["back"]["sv"] == digest(folder/"dut.sv")
            and results["edited"]["sv"] == results["repaired"]["sv"] != results["original"]["sv"]
            and results["edited"]["rebuilt"] == [generate.TOP], "edit or rollback mismatch")
    return results
