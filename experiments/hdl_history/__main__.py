"""Compare parameterized sampling histories with an independent, unbounded log."""
import argparse
import csv
import json
from pathlib import Path
import random
import shutil
import subprocess

from ..stage7a.runner import check_ports
from ..stage13.hardware import logic
from ..stage92.mask.clients import pack, testbench
from ..stage92.mask.replay import gate_cost, simulate
from ..stage94.check import run

HERE = Path(__file__).resolve().parent
CASES = {"base": (8, 0, True), "mix": (13, 2, False),
         "wide": (65, 1, True), "edge": (1, 0, False)}
MUTATIONS = {
    "xumi": ("Trial.xum", "if TAG_MSB {", "if !TAG_MSB {"),
    "chisel": ("Trial.scala", "if (tagMsb)", "if (!tagMsb)"),
    "spinal": ("Trial.scala", "if (tagMsb)", "if (!tagMsb)"),
    "veryl": ("history.veryl", "if TAG_MSB ?", "if !TAG_MSB ?"),
}


def samples(width, extra, high):
    rng = random.Random(165)
    limit = (1 << width) - 1
    # rst, flush, en, valid, data
    drives = [(1, 0, 1, 1, limit)] + [(0, 0, 1, 1, 0)] * 3
    drives += [(0, 1, 0, 1, limit), (0, 0, 0, 1, limit)]
    drives += [(0, 0, 1, 0, limit)] * 3
    drives += [(0, 0, 0, 1, 0), (0, 1, 1, 1, 0), (1, 0, 0, 1, limit)]
    for _ in range(257 - len(drives)):
        drives.append((int(rng.randrange(31) == 0), int(rng.randrange(17) == 0),
                       rng.getrandbits(1), rng.getrandbits(1), rng.getrandbits(width)))

    accepted = []
    frame = 0
    for i, (rst, flush, en, valid, data) in enumerate(drives):
        row = {"inputs": dict(rst=rst, flush=flush, en=en, valid=valid, data=data)}
        if i:
            row["before"] = {"frame": frame}
        if rst or flush:
            accepted.clear()
        elif en:
            accepted.append((valid, data))
        if len(accepted) > extra:
            tag, value = accepted[-1-extra]
            frame = tag * (1 << width) + value if high else 2 * value + tag
        else:
            frame = 0
        row["expect"] = {"frame": frame}
        yield row


def build(out, lang, exe):
    name, cond, flipped = MUTATIONS[lang]
    src = HERE if lang == "xumi" else HERE / lang
    bad = out / "mutant"
    bad.mkdir()
    if lang != "xumi":
        shutil.copytree(src, bad, dirs_exist_ok=True)
    text = (src / name).read_text()
    if text.count(cond) != 1:
        raise ValueError(f"Expected one packing decision in {name}")
    (bad / name).write_text(text.replace(cond, flipped))
    for root, dest in ((bad, out / "bad"), (src, out / "good")):
        dest.mkdir()
        if lang == "xumi":
            for case, args in CASES.items():
                sv = run(out, exe, root / name, *params(*args), "--emit", "sv")
                (dest / (case + ".sv")).write_text(sv)
        else:
            log = run(HERE.parents[1], "sh", root / "build.sh", dest)
            (dest / "build.log").write_text(log)


def params(width, extra, high):
    return ["-P", f"W={width}", "-P", f"EXTRA={extra}", "-P", f"TAG_MSB={str(high).lower()}"]


def check_trace(work, file, expected, fault=None):
    actual = simulate(work, file, "Trial")
    if len(actual) != len(expected):
        raise ValueError((work, file, len(actual), len(expected)))
    for i, (got, want) in enumerate(zip(actual, expected)):
        if got != want:
            # sample 1 has only a post-edge value; subsequent samples have both.
            sample = (i + 1) // 2 + 1
            if fault == sample and i % 2 == 0 and set(got) <= {"0", "1"}:
                return f"{sample}: {int(want, 2)}->{int(got, 2)}"
            raise ValueError((work, file, sample, i % 2, want, got, fault))
    if fault:
        raise ValueError(f"Missed fault at sample {fault}: {work}/{file}")


def check_xumi(work, exe, orc, args, rows, inputs, outputs, expected, flops):
    source = [HERE / "Trial.xum", *params(*args)]
    (work / "stim.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    for binary, engine in ((exe, "interpreter"), (orc, "orc")):
        trace = run(work, binary, *source, "--engine", engine, "--sim", "stim.jsonl")
        summary = json.loads(trace.splitlines()[-1])
        if summary != dict(engine=engine, checked=len(rows), samples=len(rows), status="ok"):
            raise ValueError(summary)
    for fmt in ("v", "rtlil", "gates"):
        costs, files = gate_cost(work, [exe, *source], "Trial", fmt, inputs, outputs)
        if costs["flops"] != flops:
            raise ValueError((fmt, costs))
        for file in files:
            check_trace(work, file, expected)


def check(out, lang, case, exe, orc):
    width, extra, high = CASES[case]
    work = out / case
    work.mkdir()
    inputs = dict(clk=1, rst=1, flush=1, en=1, valid=1, data=width)
    outputs = dict(frame=width + 1)
    rows = list(samples(width, extra, high))
    (work / "rows.txt").write_text("".join("".join(pack(r["inputs"], inputs)) + "\n" for r in rows))
    expected = [pack(r[k], outputs)[0] for r in rows for k in ("before", "expect") if k in r]
    bench = testbench(inputs, outputs, "Trial", rows)
    (work / "bench.v").write_text(bench)
    tag = check_trace(work, f"../bad/{case}.sv", expected, 2 + extra)
    shutil.copy(out / "good" / (case + ".sv"), work / "dut.sv")
    (work / "bench.v").write_text(bench.replace(".flush(flush)", ".flush(flush & en)"))
    clear = check_trace(work, "dut.sv", expected, 5)
    (work / "bench.v").write_text(bench)
    check_trace(work, "dut.sv", expected)
    run(work, "yosys", "-q", "-p", "read_verilog -sv dut.sv; hierarchy -check -top Trial; "
        "synth -flatten -noabc; scc -expect 0; check -assert; write_verilog -noattr net.v; "
        "write_json net.json")
    check_trace(work, "net.v", expected)
    net = json.loads((work / "net.json").read_text())["modules"]["Trial"]
    check_ports(net, inputs, outputs)
    cost = logic(net)
    if cost["flops"] != (width + 1) * (extra + 1):
        raise ValueError((work, cost))
    if lang == "xumi":
        check_xumi(work, exe, orc, CASES[case], rows, inputs, outputs, expected, cost["flops"])
    return dict(language=lang, case=case, observations=len(expected), tag=tag, clear=clear, **cost)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--orc", type=Path, required=True)
    args = parser.parse_args()
    out, exe, orc = args.out.resolve(), args.compiler.resolve(), args.orc.resolve()
    out.mkdir(parents=True)
    for invalid in ("W=0", "EXTRA=-1", "TAG_MSB=1"):
        result = subprocess.run([exe, HERE / "Trial.xum", "-P", invalid, "--emit", "sv"],
                                text=True, capture_output=True, timeout=15)
        if result.returncode != 1 or "E_PARAM" not in result.stderr or result.stdout:
            raise ValueError((invalid, result))
    records = []
    for lang in MUTATIONS:
        root = out / lang
        root.mkdir()
        build(root, lang, exe)
        for case in CASES:
            records.append(check(root, lang, case, exe, orc))
            print(records[-1], flush=True)
    with (out / "report.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, records[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


if __name__ == "__main__":
    main()
