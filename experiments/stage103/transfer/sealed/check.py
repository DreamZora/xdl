"""Independent position trace, gate replay and seeded failures. Run with Python 3.11+."""
from collections import Counter
from itertools import product
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ORDER = random.Random(103).sample(("xdl", "chisel", "spinal", "veryl"), 4)
INS = {"clk": 1, "rst": 1, "home": 1, "en": 1, "ab": 2}
RING = (0, 1, 3, 2)


def stimuli():
    # Directed witnesses, then cover all sampled pairs under every control value.
    for bits in (31, 5, 3, 5, 6, 4, 11, 6, 13, 4, 5, 31, 5):
        yield bits >> 4, bits >> 3 & 1, bits >> 2 & 1, bits & 3
    for old, new, rst, home, en in product(range(4), range(4), *([range(2)] * 3)):
        yield 0, 1, 0, old
        yield rst, home, en, new
        yield 0, 0, 1, old
    for sign in (1, -1):
        yield 1, 1, 1, 2
        for i in range(1, 66):
            yield 0, 0, 1, RING[(sign * i) % 4]
    rng = random.Random(10307)
    for _ in range(1024):
        yield int(rng.randrange(53) == 0), int(rng.randrange(17) == 0), rng.randrange(2), rng.randrange(4)


def trace(updated):
    """Use rotation distances, not DUT state or an RTL transition table."""
    pos = last = 0
    previous = None
    for rst, home, en, ab in stimuli():
        current = RING.index(ab)
        tick = fault = 0
        if rst or home:
            pos = 0
            last = 0 if rst else current
        elif en:
            distance = (current - last) % 4
            last = current
            if updated:
                fault = int(distance == 2)
                delta = (0, 1, 0, -1)[distance]
            else:
                delta = int(distance != 0)
            pos = (pos + delta) % 16
            tick = abs(delta)
        after = dict(pos_q=pos, tick=tick)
        if updated:
            after["fault"] = fault
        yield dict(inputs=dict(rst=rst, home=home, en=en, ab=ab), before=previous, expect=after)
        previous = after


def run(work, *cmd):
    r = subprocess.run(cmd, cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       text=True, timeout=90)
    if r.returncode:
        raise RuntimeError(f"{cmd[0]} exit={r.returncode} {r.stdout[-1600:]}")
    return r.stdout


def bench(work, rows, outs):
    code = ['module tb;', 'reg clk,rst,home,en;', 'reg [1:0] ab;',
            'wire [3:0] pos_q;', 'wire tick,fault;', 'Trial dut(.*);', 'integer i;',
            f'reg [4:0] stim [0:{len(rows)-1}];', 'initial begin',
            '$readmemb("steps",stim);', 'clk=0;',
            f'for(i=0;i<{len(rows)};i=i+1) begin',
            '{rst,home,en,ab}=stim[i]; #2;']
    show = '$display("' + ' '.join(['%0d'] * len(outs)) + '",' + ','.join(outs) + ');'
    code.extend([show, 'clk=1; #2;', show, 'clk=0; #1;', 'end', 'end', 'endmodule'])
    (work / "tb.sv").write_text("\n".join(code) + "\n")
    (work / "steps").write_text("".join(
        "".join(f"{v:0{INS[k]}b}" for k, v in row["inputs"].items()) + "\n" for row in rows))


class Mismatch(ValueError):
    pass


def replay(work, dut, rows):
    run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", dut, "tb.sv")
    lines = run(work, "vvp", "sim").splitlines()
    if len(lines) != len(rows) * 2:
        raise ValueError(f"{dut}: unexpected output length {len(lines)}")
    for i, row in enumerate(rows):
        for j, phase in enumerate(("before", "expect")):
            ref = row[phase]
            if ref is None:
                continue  # no assumption before the first synchronous reset
            for (pin, expected), actual in zip(ref.items(), lines[2*i+j].split(), strict=True):
                if str(expected) != actual:
                    raise Mismatch(f"{i} {phase} {pin} {expected} {actual}")


def check(source, updated=True):
    rows = list(trace(updated))
    outs = {"pos_q": 4, "tick": 1}
    if updated:
        outs["fault"] = 1
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        bench(work, rows, outs)
        rtl = "dut" + source.suffix
        shutil.copyfile(source, work / rtl)
        if source.suffix == ".il":
            load = f"read_rtlil {rtl}"
            rtl = "translated.v"
            run(work, "yosys", "-q", "-p",
                f"{load}; hierarchy -check -top Trial; write_verilog -noattr {rtl}")
        else:
            load = ("read_verilog -sv " if source.suffix == ".sv" else "read_verilog ") + rtl
        mode = "-g2012" if rtl.endswith(".sv") else "-g2005"
        run(work, "iverilog", mode, "-s", "Trial", "-tnull", rtl)
        replay(work, rtl, rows)
        run(work, "yosys", "-q", "-p",
            f"{load}; hierarchy -check -top Trial; synth -top Trial -flatten -noabc; "
            "check -assert; scc -expect 0; select -assert-none t:$_DLATCH*; "
            "write_json net.json; write_verilog -noattr net.v")
        replay(work, "net.v", rows)
        net = json.loads((work / "net.json").read_text())["modules"]["Trial"]
        pins = {k: (p["direction"], len(p["bits"])) for k, p in net["ports"].items()}
        expected = {name: (kind, w) for kind, group in (("input", INS), ("output", outs))
                    for name, w in group.items()}
        if pins != expected:
            raise ValueError(pins.items() ^ expected.items())
        cells = Counter(d["type"] for d in net["cells"].values())
        cells.pop("$scopeinfo", None)
        state = sum(v for k, v in cells.items() if "DFF" in k)
        if state != 7 + updated:
            raise ValueError(f"state bits: {state}")
        return dict(rtl=len(rows), net=len(rows), flops=state, cells=cells.total())


def native(src, xdl, out, updated):
    rows = list(trace(updated))
    del rows[0]["before"]
    vectors = out / "vectors.jsonl"
    vectors.write_text("".join(json.dumps(x) + "\n" for x in rows))
    last = run(out, xdl, src, "--sim", vectors).splitlines()[-1]
    if json.loads(last) != dict(engine="interpreter", samples=len(rows), checked=len(rows), status="ok"):
        raise ValueError(last)
    report = {"interpreter": len(rows)}
    for fmt, suffix in [("v", ".v"), ("rtlil", ".il"), ("gates", ".gates.il")]:
        path = out / ("Trial" + suffix)
        run(out, xdl, src, "--emit", fmt, "-o", path)
        report[fmt] = check(path, updated)
    return report


def faults():
    # Zero-based step, sample phase, signal, expected value, actual value.
    errors = [
        ("direction", "prev[1] ^ ab[0]", "prev[0] ^ ab[1]", "1 expect pos_q 1 15"),
        ("hold_tick", "tick <= 0;", "if (rst) tick <= 0;", "2 expect tick 0 1"),
        ("disabled", "tick <= 0;", "prev <= ab; tick <= 0;", "3 expect pos_q 1 0"),
        ("lost_fault", "fault <= diagonal;", "fault <= 0;", "4 expect fault 1 0"),
        ("bad_history", "prev <= ab;\n      fault", "if (!diagonal) prev <= ab;\n      fault",
         "5 expect pos_q 2 0"),
        ("home_en", "prev <= ab;\n      pos_q", "if (en) prev <= ab;\n      pos_q",
         "7 expect pos_q 1 15"),
        ("clamp", "pos_q - 1;", "pos_q == 0 ? 0 : pos_q - 1;", "9 expect pos_q 15 0"),
    ]
    text = (HERE / "specimen.sv").read_text()
    detected = {}
    with tempfile.TemporaryDirectory() as tmp:
        for name, src, changed, expected in errors:
            if text.count(src) != 1:
                raise ValueError(name)
            mutant = Path(tmp) / (name + ".sv")
            mutant.write_text(text.replace(src, changed))
            try:
                check(mutant)
            except Mismatch as err:
                if str(err) != expected:
                    raise
                detected[name] = str(err)
            else:
                raise ValueError("undetected " + name)
    return detected


def test():
    report = {"specimen": check(HERE / "specimen.sv"), "faults": faults()}
    for lang in ORDER:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            run(HERE / lang, "sh", "build.sh", out)
            report[lang] = {"sv": check(out / "Trial.sv", False)}
            if lang == "xdl":
                report[lang].update(native(HERE / lang / "Trial.xdl", os.environ["XDL103"], out, False))
    return report


if __name__ == "__main__":
    print(json.dumps(test(), indent=2))
