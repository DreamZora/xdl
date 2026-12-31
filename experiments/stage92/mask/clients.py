"""Only modify mask calculation. Caller-owned state, offsets and priority stay explicit."""

import json
import re
import subprocess

from ...stage78lang.replay import bench, call, fingerprint, require
from experiments.example_history import ROOT as HISTORY
from . import gpio, view, pick
from .replay import FORMATS, binding, gate_cost, simulate

EXPERIMENT = HISTORY / "experiments/stdlib/std"
CLIENTS = {
    "ApbGpio": (gpio, dict(clk=1, rst=1, psel=1, penable=1, pwrite=1, paddr=32,
                          pwdata=32, pstrb=4, pprot=3, gpio_in=32),
                dict(pready=1, pslverr=1, prdata=32, gpio_out=32)),
    "ProductView": (view, dict(a=4, b=4, signed_mode=1, offset=4, patch=3),
                    dict(valid=1, old_field=3, updated=8)),
    "MaskedPick": (pick, dict(prior=8, replacement=8, mask=8),
                   dict(selected=8, valid=1, multiple=1, changed=1)),
}


def edit(text, old, new):
    require(text.count(old) == 1, old)
    return text.replace(old, new)


def circuit(work, top, library, fault=False):
    from ...legacy_release import ROOT as V1

    examples = V1 / "examples"
    extra = []
    files = {}
    if top == "ApbGpio":
        text = (examples / "mcu/ApbGpio.xdl").read_text()
        if library:
            start, end = text.index("        let d0"), text.index("        drive pready")
            text = 'import std.bits as B\n' + text[:start] + """        let m0 = repeat(bit_at(pstrb, 0), 8)
        let m1 = repeat(bit_at(pstrb, 1), 8)
        let m2 = repeat(bit_at(pstrb, 2), 8)
        let m3 = repeat(bit_at(pstrb, 3), 8)
        let mask = cat(cat(m3, m2), cat(m1, m0))
        inst u = B.XMaskMerge[W = 32](prior = pins, replacement = pwdata, mask = mask)
        next pins = update ? u.merged : pins

""" + text[end:]
        if fault:
            text = edit(text, "bit_at(pstrb, 1)", "bit_at(pstrb, 0)")
    elif top == "ProductView":
        text = (examples / "word_view/ProductView.xdl").read_text()
        field = (EXPERIMENT / "XWindow.xdl").read_text()
        if library:
            field = 'import std.bits as B\n' + edit(
                field, "let keep = shl(shr(repeat(one, W), W - N), offset) ^ repeat(one, W)",
                """let mask = shl(shr(repeat(one, W), W - N), offset)
    let shifted = shl(patch, offset)
    inst u = B.XMaskMerge[W = W](prior = data_in, replacement = shifted, mask = mask)""")
            field = edit(field, "(data_in & keep) | shl(patch, offset)", "u.merged")
        if fault:
            field = edit(field, "ok ? u.merged : data_in", "u.merged")
        files["XWindow.xdl"] = field
        files["words.xdl"] = 'library Words { export XWindow from "XWindow.xdl" }\n'
        extra = ["--library", "std.words=words.xdl"]
    elif top == "MaskedPick":
        text = (examples / "std/MaskedPick.xdl").read_text()
        # Give both clients exactly the same explicit XFirstOne dependency.
        text = edit(text, "B.XFirstOne", "XFirstOne")
        files["XFirstOne.xdl"] = (EXPERIMENT / "XFirstOne.xdl").read_text()
        extra = ["--lib", "XFirstOne.xdl"]
        if not library:
            text = edit(text, "import std.bits as B\n", "")
            text = edit(text, "    inst merged = B.XMaskMerge[W = W](prior = prior, replacement = replacement, mask = mask)",
                        """    for i in W {
        let piece[i] = bit_at(mask, i) ? slice(replacement, i, i) : slice(prior, i, i)
        if i == 0 {
            let acc[i] = piece[i]
        } else {
            let acc[i] = cat(piece[i], acc[i - 1])
        }
    }""")
            text = edit(text, "merged.merged", "acc[W - 1]")
            text = edit(text, "merged.changed", "((prior ^ replacement) & mask) != 0")
        if fault:
            text = edit(text, "merged.changed", "mask != 0")
    else:
        raise ValueError(top)
    files[top + ".xdl"] = text
    for name, body in files.items():
        (work / name).write_text(body)
    return extra, fingerprint(files)


def testbench(inputs, outputs, top, rows):
    if "clk" not in inputs:
        return bench(inputs, outputs, top, len(rows))
    # A new drive may change pre-edge outputs without changing registered state.
    signals = [f"  {kind} [{width-1}:0] {name};"
               for kind, group in (("reg", inputs), ("wire", outputs))
               for name, width in group.items()]
    connections = ", ".join(f".{pin}({pin})" for pin in (*inputs, *outputs))
    names = ", ".join(k for k in inputs if k != "clk")
    show = '$display("' + " ".join("%b" for _ in outputs) + '", ' + ", ".join(outputs) + ");"
    return f"""module bench;
{chr(10).join(signals)}
  {top} dut({connections});
  reg [{sum(inputs.values())-2}:0] rows[0:{len(rows)-1}];
  integer n;
  initial begin
    $readmemb("rows.txt", rows);
    clk=0;
    for (n=0; n<{len(rows)}; n=n+1) begin
      {{{names}}}=rows[n];
      #1; if(n>0) {show}
      clk=1;
      #1; {show}
      clk=0;
      #1;
    end
  end
endmodule
"""


def pack(row, ports):
    return [format(row[k], f"0{w}b") for k, w in ports.items() if k != "clk"]


def client(work, exe, orc, root, top, explicit=True):
    vectors, inputs, outputs = CLIENTS[top]
    rows = list(vectors())
    (work / "sim.jsonl").write_text("".join(json.dumps(row)+"\n" for row in rows))
    (work / "rows.txt").write_text("".join("".join(pack(r["inputs"], inputs))+"\n" for r in rows))
    (work / "bench.v").write_text(testbench(inputs, outputs, top, rows))
    observations = [pack(row[phase], outputs) for row in rows for phase in ("before", "expect")
                    if phase in row]
    result = dict(samples=len(rows), observations=len(observations), vectors=fingerprint(rows))
    for label in ("explicit", "library", "fault"):
        use = label != "explicit"
        if not use and not explicit:
            continue
        source = top+".xdl"
        extra, origin = circuit(work, top, use, label == "fault")
        if use:
            binding(work, exe, source, root, extra)
        cmd = [exe, source, *extra] + (["--library-root", root] if use else [])
        if label == "fault":
            proc = subprocess.run([*cmd, "--sim", "sim.jsonl"], cwd=work,
                                  text=True, capture_output=True, timeout=60)
            witness = re.search(r"E_MISMATCH: sample \d+ phase=\w+ signal=\w+ expected=\d+ actual=\d+",
                                proc.stderr)
            require(proc.returncode == 1 and witness, (top, proc.stderr[-300:]))
            result[label] = dict(source=origin, first=witness.group())
            continue
        sample = ["--sim", "sim.jsonl", "--batch-size", "128"]
        trace = call(work, *cmd, *sample).splitlines()
        jit = call(work, orc, *cmd[1:], *sample, "--engine", "orc").splitlines()
        require(json.loads(jit.pop()) == dict(status="ok", engine="orc",
                                               samples=len(rows), checked=len(rows)), top)
        require(json.loads(trace.pop()) == dict(status="ok", engine="interpreter",
                                                samples=len(rows), checked=len(rows)), top)
        require(jit == trace, (top, "ORC differs from interpreter"))
        for i, (row, line) in enumerate(zip(rows, trace, strict=True), 1):
            observed = json.loads(line)
            require(observed["sample"] == i and observed["after"] == row["expect"], (top, i, row))
            if "before" in row:
                require(observed["before"] == row["before"], (top, i, row))
        costs = {}
        for fmt in FORMATS:
            costs[fmt], files = gate_cost(work, cmd, top, fmt, inputs, outputs, lut=True)
            for file in files:
                log = simulate(work, file, top)
                for i, (want, line) in enumerate(zip(observations, log, strict=True), 1):
                    require(want == line.split(), (top, label, fmt, file, i, want, line))
        result[label] = dict(source=origin, costs=costs, lines=sum(
            bool(line.strip()) and not line.strip().startswith("//")
            for f in work.glob("*.xdl") for line in f.read_text().splitlines()))
    return result
