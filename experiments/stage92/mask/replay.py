"""Keep interpretation, direct exports, generic synthesis and LUT costs distinct."""

from collections import Counter
import json
import re
import subprocess

from ...narrow_fix.levels import masks
from ...stage13.hardware import logic
from ...stage7a.runner import check_ports
from ...stage78lang.replay import bench, call, digest, fingerprint, require
from . import HERE, words, expected

FORMATS = {"v": "read_verilog", "sv": "read_verilog -sv", "rtlil": "read_rtlil", "gates": "read_rtlil"}


def run(work, *cmd, notice=False):
    proc = subprocess.run(cmd, cwd=work, text=True, capture_output=True, timeout=120)
    require(proc.returncode == 0, (cmd, proc.stderr[:500]))
    lines = proc.stderr.splitlines()
    require(len(lines) == int(notice) and all("NOTICE N_UNVERIFIED_PARAMS: std.bits.XMaskMerge" in s
                                              for s in lines), (cmd, lines[:5]))
    return proc.stdout


def binding(work, exe, source, root, extra=()):
    report = json.loads(call(work, exe, source, *extra, "--library-root", root, "--emit", "sources"))
    imported, = [f for f in report["files"] if f["name"] == "XMaskMerge"]
    actual = root / "std/XMaskMerge.xdl"
    require(imported["key"] == "std.bits" and imported["path"] == str(actual)
            and imported["sha256"] == digest(actual), imported)
    return imported["sha256"]


def pins(observed, width):
    values = dict(clk=0, rst=0)
    for key, word in zip("abm", observed, strict=True):
        pair = masks(word)
        values[key] = pair["value"]
        values[key+"x"] = (1 << width) - 1 - pair["known"]
    return values


def events(work, cmd, rows, w, notice=False):
    with (work / "inputs.jsonl").open("w") as f:
        for observed, _ in rows:
            print(json.dumps(dict(inputs=pins(observed, w))), file=f)
    text = run(work, *cmd, "--events", "inputs.jsonl", "--known-bits", "--batch-size", "64",
               notice=notice)
    lines = text.splitlines()
    require(json.loads(lines.pop()) == dict(events=len(rows), checked=0, engine="interpreter",
                                             status="ok"), (cmd, w))
    for i, ((ins, want), line) in enumerate(zip(rows, lines, strict=True), 1):
        record = json.loads(line)
        expected = {k: masks(value) for k, value in want.items()}
        require(record["event"] == i and record["after"] == expected, (w, i, ins, expected, record))


def gate_cost(work, cmd, top, fmt, inputs, outputs, notice=False, lut=False):
    file = "dut." + fmt
    (work / file).write_text(run(work, *cmd, "--emit", fmt, notice=notice))
    script = (f"{FORMATS[fmt]} {file}; hierarchy -check -top {top}; proc; check -assert; "
              "write_verilog -noattr raw.v; synth -flatten -noabc; scc -expect 0; check -assert; "
              "write_verilog -noattr mapped.v; write_json generic.json")
    if lut:
        script += ("; abc -lut 4; clean; check -assert; write_json lut.json; "
                   "write_verilog -noattr lut.v")
    call(work, "yosys", "-q", "-p", script)
    generic = json.loads((work / "generic.json").read_text())["modules"][top]
    check_ports(generic, inputs, outputs)
    costs = logic(generic)
    sources = [file if fmt in ("v", "sv") else "raw.v", "mapped.v"]
    if lut:
        mapped = json.loads((work / "lut.json").read_text())["modules"][top]
        check_ports(mapped, inputs, outputs)
        types = Counter(c["type"] for c in mapped["cells"].values())
        require(all(k in ("$lut", "$scopeinfo") or "DFF" in k for k in types), types)
        require(sum(v for k, v in types.items() if "DFF" in k) == costs["flops"], types)
        costs["lut4"] = types["$lut"]
        log = call(work, "yosys", "-p", "read_json lut.json; ltp -noff")
        level, = re.findall(r"Longest topological path in \w+ \(length=(\d+)\)", log)
        costs["lut_depth"] = int(level)
        sources.append("lut.v")
    return costs, sources


def simulate(work, source, top):
    dialect = "-g2012" if source.endswith(".sv") else "-g2005"
    call(work, "iverilog", dialect, "-s", top, "-tnull", source)
    call(work, "iverilog", dialect, "-s", "bench", "-o", "sim", source, "bench.v")
    return call(work, "vvp", "sim").splitlines()


def prove_binary_lut(work, w):
    # Independently compare every binary assignment after mapping. This
    # does not assert four-state behavior of the external LUT encoding.
    (work / "truth.v").write_text(f"""module Truth(
  input [{w-1}:0] prior, replacement, mask, output mismatch
);
  wire [{w-1}:0] merged, ideal;
  wire changed;
  Unit u(.prior(prior), .replacement(replacement), .mask(mask), .merged(merged), .changed(changed));
  genvar i;
  generate for (i=0; i<{w}; i=i+1) begin : lane
    assign ideal[i] = mask[i] ? replacement[i] : prior[i];
  end endgenerate
  assign mismatch = (ideal != merged) || (changed != (ideal != prior));
endmodule
""")
    call(work, "yosys", "-qp", "read_json lut.json; read_verilog truth.v; "
         "prep -flatten -top Truth; sat -verify -prove mismatch 0")


def component(work, exe, root, w):
    flags = ["--library-root", root, "-P", f"W={w}"]
    rows = [(ins, expected(*ins)) for ins in words(w)]
    notice = w not in (8, 32)
    events(work, [exe, HERE/"Unknown.xum", *flags], rows, w, notice)
    inputs = dict(prior=w, replacement=w, mask=w)
    outputs = dict(merged=w, changed=1)
    (work / "bench.v").write_text(bench(inputs, outputs, "Unit", len(rows)))
    (work / "rows.txt").write_text("".join("".join(ins)+"\n" for ins, _ in rows))
    mapping = json.loads(run(work, exe, HERE/"Unit.xum", *flags, "--emit", "map", notice=notice))
    unit = mapping["definitions"]["Unit"]["instances"]["unit"]
    module = mapping["definitions"][unit["definition"]]
    src = root / "std/XMaskMerge.xdl"
    require(module["source"] == str(src) and mapping["sources"][str(src)] == digest(src), w)
    for pin in inputs:
        require(unit["pins"][pin]["references"] == [pin], (w, pin))
    for name in (*inputs, *outputs, "delta"):
        sig = module["signals"][name]
        at = sig["source"]
        text = src.read_text().splitlines()[at["line"] - 1]
        require(text[at["column"] - 1:at["end_column"] - 1] == name, name)
    costs = {}
    sizes = {}
    lut_diff = {}
    for fmt in FORMATS:
        costs[fmt], sources = gate_cost(work, [exe, HERE/"Unit.xum", *flags], "Unit", fmt,
                                        inputs, outputs, notice, lut=True)
        prove_binary_lut(work, w)
        artifact = (work / ("dut." + fmt)).read_text()
        sizes[fmt] = len(artifact.replace(str(src), "std/XMaskMerge.xdl").replace(
            str(HERE / "Unit.xum"), "Unit.xum").encode())
        if fmt in ("v", "sv"):
            lines = (work / ("dut." + fmt)).read_text().splitlines()
            for pin in unit["pins"]:
                at = unit["pins"][pin][fmt]
                text = lines[at["line"] - 1]
                require(text[at["column"] - 1:at["end_column"] - 1] == pin, (w, pin))
        for source in sources[:-1]:
            actual = simulate(work, source, "Unit")
            for i, ((ins, want), got) in enumerate(zip(rows, actual, strict=True), 1):
                require(got.split() == list(want.values()), (w, fmt, source, i, ins, want, got))
        # ABC optimizes binary truth tables. Report X propagation separately,
        # but no known-input discrepancy or wrong known output bit is acceptable.
        lut_diff[fmt] = dict(merged=0, changed=0)
        for (ins, want), line in zip(rows, simulate(work, "lut.v", "Unit"), strict=True):
            for (pin, bits), actual in zip(want.items(), line.split(), strict=True):
                if actual != bits:
                    require("x" in "".join(ins) and all(a == "x" or a == b for a, b in zip(
                            actual, bits, strict=True)), (w, fmt, ins, pin, bits, actual))
                    lut_diff[fmt][pin] += 1
    require(all(c["flops"] == 0 for c in costs.values()), costs)
    return dict(count=len(rows), unknown=sum("x" in "".join(ins) for ins, _ in rows),
                changed=Counter(out["changed"] for _, out in rows), fingerprint=fingerprint(rows),
                notice=notice, costs=costs, lut_x_loss=lut_diff,
                signals=len(module["signals"]), export_bytes=sizes)


def diagnostics(work, exe, root):
    bad = (HERE / "Unit.xum").read_text().replace("mask = mask", "mask = bit_at(mask, 0)")
    (work / "Unit.xum").write_text(bad)
    flags = ["--library-root", root]
    result = {}
    for name, expected_code, source, options in (
        ("zero", "E_PARAM", HERE / "Unit.xum", [*flags, "-P", "W=0"]),
        ("width", "E_TYPE", "Unit.xum", flags),
        ("unbound", "E_IMPORT", HERE / "Unit.xum", []),
    ):
        err = call(work, exe, source, *options, "--emit", "v", fails=True)
        match = re.search(r"Unit.xum:(\d+):(\d+): (E_\w+):", err)
        require(match and match[3] == expected_code, err)
        result[name] = [expected_code, int(match[1]), int(match[2])]
    return result
