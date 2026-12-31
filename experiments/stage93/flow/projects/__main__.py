"""Replay the real UART and RLE callers with each explicit buffer choice."""
import argparse
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from experiments.baselines import rle as encoder
from experiments.baselines.runner import replay_hw
from experiments.stage5.runner import edit
from experiments.stage7a.runner import check_ports
from experiments.stage13.cases import Case
from experiments.stage13.hardware import logic
from experiments.stage62mul.__main__ import inventory
from experiments.stage91.projects.__main__ import EXAMPLES, variants
from experiments.stage91.widths.cost import FORMATS, run_xumi
from experiments.syntax.verify_rtl import run, write_dut
from . import rle, uart


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
CANDIDATE = HERE.parent / "lib"
REPORT = HERE / "results.json"
CALLERS = {uart: EXAMPLES / "uart/UartTx.xdl", rle: EXAMPLES / "rle_fifo/BufferedRle.xdl"}
PAIR = EXAMPLES / "fifo2/next.xdl"
RAM = EXAMPLES / "storage/fifo.xdl"
QUALIFIED = "queue.valid_out ? queue.data_out : 0"


def prepare(work, app, kind, candidate):
    top = CALLERS[app]
    src = top.read_text()
    args = [top.with_suffix(".xum").name]
    width, depth = (8, "2") if app == uart else (17, "D")
    if app == rle:
        args.extend(["--lib", EXAMPLES / "rle/Rle.xdl"])
    if kind == "trial":
        # Preserve the exact stage-91 adapter, including its extra instance.
        source, root = next((src, path) for key, src, path in variants("uart", PAIR.read_text())
                            if key == "trial")
        (work / "Fifo2.xum").write_text(source)
        # Bind the same frozen library under the current index suffix.
        (work / "std").mkdir()
        (work / "trial").mkdir()
        index = (root / "std/storage.xdl").read_text()
        (work / "std/storage.xum").write_text(edit(index, "XFifo.xdl", "XFifo.xum"))
        (work / "trial/XFifo.xum").write_bytes((root / "trial/XFifo.xdl").read_bytes())
        args.extend(["--lib", "Fifo2.xum", "--library-root", "."])
    else:
        if kind in ("registers", "native"):
            component = "Fifo2" if kind == "registers" else "Fifo"
            args.extend(["--lib", PAIR if kind == "registers" else RAM])
        else:
            key = "queues" if kind in ("fifo", "sync_fifo") else "flow"
            component = f"{key}.{kind}"
            src = f"import std.{key}\n\n" + src
            args.extend(["--library-root", ROOT / "stdlib" if kind == "stored" else candidate])
        spec = f"W = {width}"
        if kind in ("native", "fifo", "sync_fifo"):
            spec += f", D = {depth}"
        elif app == rle:
            # A fixed-capacity stage must not silently ignore a caller's depth override.
            src = edit(src, "[D: pos = 3]", "")
        old = "Fifo2[W = 8]" if app == uart else "Fifo[W = 17, D = D]"
        src = edit(src, old, f"{component}[{spec}]")
    if app == rle and kind == "stored":
        src = src.replace("queue.data_out", "visible")
        src = edit(src, "        drive ready_in",
                   f"        let visible = {QUALIFIED}\n        drive ready_in")
    (work / args[0]).write_text(src)
    return args


def signals(app, rows):
    if app == uart:
        ins, outs = dict(rst=1, valid_in=1, data_in=8), dict(ready_in=1, tx=1)
    else:
        ins, outs = encoder.INPUTS, encoder.OUTPUTS
    vectors = [(r["inputs"], r["expect"], r.get("before", dict.fromkeys(outs, 0))) for r in rows]
    return Case(CALLERS[app].stem, {}, dict(clk=1, **ins), outs, vectors)


def structure(ir):
    details = inventory(ir)
    memories = [m for unit in ir["definitions"].values() for m in unit.get("memories", {}).values()]
    return dict(instances=details["instances"], registers=details["state_bits"],
                array=sum(m["width"] * m["depth"] for m in memories),
                read_register=sum(m["width"] * m["read"]["latency"] for m in memories))


def hardware(work, cmd, notice, case, fmt, fault):
    source = run_xumi(work, *cmd, "--emit", fmt, notice=notice)
    if fmt in ("sv", "v"):
        write_dut(work, source, fmt)
    else:
        (work / f"dut.{fmt}").write_text(source)
    run(work, "yosys", "-qp",
        f"{FORMATS[fmt]} dut.{fmt}; hierarchy -check -top {case.name}; proc; check -assert; "
        "write_verilog -noattr raw.v; synth -flatten -noabc; check -assert; scc -expect 0; "
        "write_json mapped.json; write_verilog -noattr mapped.v")
    module = json.loads((work / "mapped.json").read_bytes())["modules"][case.name]
    check_ports(module, case.inputs, case.outputs)
    if fmt in ("sv", "v"):
        replay_hw(work, case, fmt, fault)
    else:
        write_dut(work, (work / "raw.v").read_text(), "v")
        replay_hw(work, case, "v", fault)
    write_dut(work, (work / "mapped.v").read_text(), "v")
    replay_hw(work, case, "v", fault)
    cost = logic(module)
    return [cost["flops"] + cost["combinational"], cost["flops"], cost["depth"], cost.get("ready_depth")]


def mismatch(work, cmd, engine):
    result = subprocess.run([*cmd, "--sim", "stim.jsonl", "--engine", engine], cwd=work,
                            capture_output=True, text=True, timeout=60)
    match = re.search(r"E_MISMATCH: sample (\d+) phase=(\w+) signal=(\w+) expected=(\d+) actual=(\d+)",
                      result.stderr)
    if result.returncode != 1 or not match:
        raise ValueError((cmd, engine, result.stderr))
    index, phase, pin, wanted, observed = match.groups()
    return [int(index), phase, pin, int(wanted), int(observed)]


def replay(work, cmd, engine, notice, app, kind, rows):
    text = run_xumi(work, *cmd, "--sim", "stim.jsonl", "--engine", engine, notice=notice)
    outputs = [json.loads(line) for line in text.splitlines()]
    if outputs.pop() != dict(status="ok", checked=len(rows), samples=len(rows), engine=engine):
        raise ValueError(f"{kind}: incomplete {engine} simulation")
    for n, (out, row) in enumerate(zip(outputs, rows, strict=True), 1):
        if out != dict(sample=n, before=row.get("before"), after=row["expect"]):
            raise ValueError((kind, engine, n, out, row))
    return app.check(kind, [r["inputs"] for r in rows], outputs)


def reject_memory(work, cmd):
    result = subprocess.run([*cmd, "--sim", "stim.jsonl", "--engine", "orc"], cwd=work,
                            capture_output=True, text=True, timeout=60)
    reason = "E_TARGET: LLVM ORC does not support memory cells"
    if result.returncode != 1 or result.stdout or reason not in result.stderr:
        raise ValueError((cmd, result.stderr))
    return reason


def verify(work, engines, app, kind, candidate):
    args = prepare(work, app, kind, candidate)
    cmd = [engines["interpreter"], *args]
    rows = app.vectors(kind)
    case = signals(app, rows)
    (work / "stim.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    notice = app == rle and kind == "stored"
    path = work / args[0]
    src = path.read_text()
    result = dict(edges=len(rows))
    ir = json.loads(run_xumi(work, *cmd, "--emit", "ir", notice=notice))
    result["source"] = structure(ir)
    if result["source"]["array"]:
        result["orc"] = reject_memory(work, [engines["orc"], *args])
        engines = {"interpreter": engines["interpreter"]}
    else:
        result["orc"] = "ok"
    if notice:
        path.write_text(edit(src, QUALIFIED, "queue.data_out"))
        result["unguarded"] = mismatch(work, cmd, "interpreter")
    if app == uart:
        broken = edit(src, "ready_out = take", "ready_out = 1")
    else:
        signal = "visible" if notice else "queue.data_out"
        broken = edit(src, f"bit_at({signal}, 16)", "encoder.last_out")
    path.write_text(broken)
    for engine, binary in engines.items():
        fault = mismatch(work, [binary, *args], engine)
        if result.setdefault("fault", fault) != fault:
            raise ValueError(f"{kind}: different first mismatch")
    for fmt in FORMATS:
        hardware(work, cmd, notice, case, fmt, fault)
    path.write_text(src)
    for engine, binary in engines.items():
        stats = replay(work, [binary, *args], engine, notice, app, kind, rows)
        if result.setdefault("transactions", stats) != stats:
            raise ValueError(f"{kind}: transaction counts differ")
    result["hardware"] = {fmt: hardware(work, cmd, notice, case, fmt, None) for fmt in FORMATS}
    if app == uart and kind in ("registers", "native", "trial", "fifo", "sync_fifo"):
        text = run_xumi(work, *cmd, "--sim", EXAMPLES / "uart/short.jsonl", notice=False)
        if json.loads(text.splitlines()[-1]) != dict(status="ok", checked=33, engine="interpreter", samples=33):
            raise ValueError("UART short replay changed")
        result["short"] = 33
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    ap.add_argument("--orc", type=Path, required=True)
    ap.add_argument("--library-root", type=Path, default=CANDIDATE)
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    engines = dict(interpreter=args.compiler.resolve(), orc=args.orc.resolve())
    result = dict(engines=list(engines), yosys=run(ROOT, "yosys", "-V").strip(),
                  iverilog=run(ROOT, "iverilog", "-V").splitlines()[0],
                  hardware_fields=["cells", "flops", "depth", "ready_depth"])
    for app, top in CALLERS.items():
        group = result[top.stem] = {}
        for kind in app.DEPTH:
            with TemporaryDirectory() as tmp:
                group[kind] = verify(Path(tmp), engines, app, kind, args.library_root.resolve())
    serial = result["UartTx"]
    for kind, expected in [("registers", [112, 33]), ("trial", [123, 36])]:
        if serial[kind]["hardware"]["v"][:2] != expected:
            raise ValueError(f"historical cost changed: {kind}")
    if args.out:
        args.out.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    elif result != json.loads(REPORT.read_bytes()):
        raise ValueError("results differ; use --out for a new comparison")
    cases = [item for app in CALLERS.values() for item in result[app.stem].values()]
    supported = sum(item["orc"] == "ok" for item in cases)
    print(f"{len(cases)} interpreter, {supported} ORC, {len(cases)-supported} memory rejections,"
          " four formats before and after synthesis")


if __name__ == "__main__":
    main()
