"""Replay original RTL in Icarus, synthesized RTL in parallel and RTLIL via eval."""
import json
import re
import subprocess

from experiments.stage13.cases import Case
from experiments.stage50hw.wide import packed
from experiments.stage78lang.replay import bench, call, require, word
from experiments.stage92.mask.replay import FORMATS, simulate


def check_eval(work, script, outputs, rows):
    (work / "check.ys").write_text(script)
    run = subprocess.run(["yosys", "-Q", "-T", "check.ys"], cwd=work, text=True,
                         capture_output=True, timeout=360)
    require(run.returncode == 0, (run.returncode, run.stdout[-200:], run.stderr[-500:]))
    results = re.findall(r"^Eval result: \\(\w+) = (\d+)'([01]+)\.$", run.stdout, re.M)
    require(len(results) == len(rows) * len(outputs), ("observations", len(results)))
    for i, row in enumerate(rows):
        start = i * len(outputs)
        pins = {pin: (int(width), text) for pin, width, text in results[start:start + len(outputs)]}
        for pin, width in outputs.items():
            want = (width, word(row["expect"][pin], width))
            require(pins[pin] == want, (i + 1, pin, want, pins[pin]))


def hardware(work, cmd, top, inputs, outputs, rows):
    (work / "bench.v").write_text(bench(inputs, outputs, top, len(rows)))
    data = ["".join(word(r["inputs"][k], w) for k, w in inputs.items()) for r in rows]
    (work / "rows.txt").write_text("\n".join(data) + "\n")
    evaluate = "".join("eval" + "".join(f" -set {k} {w}'h{row['inputs'][k]:x}"
                                        for k, w in inputs.items()) + "\n" for row in rows)
    case = Case(top, dict(W=inputs["a"]), inputs, outputs,
                [(r["inputs"], r["expect"]) for r in rows])
    counts = {}
    for fmt, reader in FORMATS.items():
        name = "dut." + fmt
        call(work, *cmd, "--emit", fmt, "-o", name)
        script = f"{reader} {name}; hierarchy -check -top {top}; proc; check -assert\n"
        pending = []
        if fmt == "gates":
            script += evaluate
            pending.extend(rows)
        elif fmt == "rtlil":
            script += "write_verilog -noattr raw.v\n"
        script += "synth -flatten -noabc; scc -expect 0; check -assert\n"
        if fmt in ("v", "sv"):
            # On the largest generated RTL, running 47 separate eval passes
            # after synthesis exhausted the original 180-second tool budget.
            subprocess.run(["yosys", "-qp", script + "write_json net.json"], cwd=work,
                           check=True, timeout=360)
            packed(json.loads((work / "net.json").read_bytes())["modules"][top], case)
        else:
            check_eval(work, script + evaluate, outputs, pending + rows)
        if fmt != "gates":
            source = "raw.v" if fmt == "rtlil" else name
            values = simulate(work, source, top)
            for n, (row, text) in enumerate(zip(rows, values, strict=True), 1):
                for (pin, w), got in zip(outputs.items(), text.split(), strict=True):
                    want = word(row["expect"][pin], w)
                    require(got == want, (cmd, fmt, source, n, pin, want, got))
        counts[fmt] = dict(raw=len(rows), synthesized=len(rows))
    return counts
