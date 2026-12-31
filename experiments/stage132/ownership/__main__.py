"""Replay both scan tables and inspect each actual mapped write, including same-value writes."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage13.hardware import logic
from experiments.stage7a.runner import check_ports
from experiments.stage78lang.replay import bench, call, compare, interpreter
from experiments.stage91.widths.cost import FORMATS
from experiments.syntax.verify_rtl import check_language

from .oracle import ports, require, vectors, word

HERE = Path(__file__).resolve().parent
TOP = "scan_lut"


def faults(work, exe, old, rows):
    baseline = (HERE / "scan_lut.xum").read_text()
    path = work / "scan_lut.xum"
    if old:
        for mode, error in (("read_disjoint", ":17:22: E_RAM: expected read_old"),
                            ("read_old", ":13:13: E_RAM: missing read port for entries")):
            path.write_text(baseline.replace("read_disjoint", mode))
            msg = call(work, old, path.name, "--emit", "ir", fails=True)
            require(error in msg, msg)
            print("baseline", msg)

    path.write_text(baseline.replace("read_disjoint", "read_old"))
    msg = call(work, exe, path.name, "--emit", "ir", fails=True)
    require(":17:31: E_CDC: entries belongs to cfg, accessed from scan" in msg, msg)
    print(msg)

    path.write_text(baseline.replace("cfg_page, slot", "scan_page, slot"))
    msg = call(work, exe, path.name, "--emit", "ir", fails=True)
    require(":14:27: E_CDC: scan_page belongs to scan, accessed from cfg" in msg, msg)
    print(msg)

    # Before concurrency starts, reading the wrong page is legal but observably wrong.
    path.write_text(baseline.replace("scan_page, position", "!scan_page, position"))
    actual = interpreter(work, [exe, path.name], {"offset": 8}, rows[:29])
    fault = compare(rows[:29], actual)["offset"]
    require((fault["first"], fault["expected"], fault["observed"]) ==
            (23, "11111100", "xxxxxxxx"), fault)
    print("wrong page", fault)

    path.write_text(baseline)
    bad = [pins for pins, _ in rows[:3]]
    bad[-1] = dict(bad[-1], cfg_rst=0, scan_rst=0)
    result = subprocess.run([exe, path.name, "--events", "-"], cwd=work, timeout=30,
                            input="".join(json.dumps(dict(inputs=p)) + "\n" for p in bad),
                            text=True, capture_output=True)
    require(result.returncode == 1 and
            ":17:22: E_RAM_COLLISION: event 3: simultaneous read and write to entries at address 0"
            in result.stderr and [json.loads(s)["event"] for s in result.stdout.splitlines()] == [1, 2],
            (result.returncode, result.stdout, result.stderr))
    print(result.stderr.strip())


def probes(work, fmt, design, width):
    """Expose existing Q and E nets only after synthesis; do not infer writes from readbacks."""
    top = design["modules"][TOP]
    cells = {c["connections"]["Q"][0]: c for c in top["cells"].values() if "DFF" in c["type"]}
    bits = []
    enables = []
    for i in range(16):
        name = f"xumi$entries${i}" if fmt == "gates" else f"entries[{i}]"
        q = top["netnames"][name]["bits"]
        require(len(q) == width, name)
        bits.extend(q)
        ff = [cells[b] for b in q]
        require(all(c["type"] == "$_DFFE_PP_" and
                    c["connections"]["C"] == top["ports"]["cfg_clk"]["bits"] for c in ff), name)
        enable, = {c["connections"]["E"][0] for c in ff}
        enables.append(enable)
    require(len(set(bits)) == 16 * width and len(set(enables)) == 16, fmt)
    for bit in top["ports"]["offset"]["bits"]:
        require(cells[bit]["connections"]["C"] == top["ports"]["scan_clk"]["bits"], bit)
    top["ports"]["stored"] = dict(direction="output", bits=bits)
    top["ports"]["writes"] = dict(direction="output", bits=enables)
    (work / "probe.json").write_text(json.dumps(design))
    call(work, "yosys", "-qp", "read_json probe.json; check -assert; write_verilog -noattr mapped.v")
    check_language(work, "v", "mapped")


def replay(work, source, inputs, outputs, rows, counts):
    width = outputs["offset"]
    mapped = source == "mapped.v"
    if mapped:
        outputs = dict(outputs, stored=16 * width, writes=16)
    (work / "bench.v").write_text(bench(inputs, outputs, TOP, len(rows)))
    call(work, "iverilog", "-g2012", "-s", "bench", "-o", "sim", source, "bench.v")
    trace = call(work, "vvp", "sim").splitlines()
    previous, enables, total = 0, None, 0
    storage = ["x" * width] * 16
    for i, ((pins, expected), sample) in enumerate(zip(rows, trace, strict=True), 1):
        data = dict(zip(outputs, sample.split(), strict=True))
        require(data["offset"] == expected["offset"], (source, i, pins, expected, data))
        if not mapped:
            continue
        if pins["cfg_clk"] and not previous:
            slot = 8 * pins["cfg_page"] + pins["slot"]
            active = pins["program_en"] and not (pins["cfg_rst"] or pins.get("locked"))
            mask = 1 << slot if active else 0
            require(enables == word(mask, 16), (source, i, mask, enables))
            total += enables.count("1") * (width // 8)
            if active:
                storage[slot] = word(pins["correction"], width)
        require(data["stored"] == "".join(reversed(storage)), (source, i, storage, data["stored"]))
        previous, enables = pins["cfg_clk"], data["writes"]
    if mapped:
        require(total == counts["write_bytes"], (total, counts))


def hardware(work, fmt, text, inputs, outputs, rows, counts):
    source = "dut." + fmt
    (work / source).write_text(text)
    if fmt in ("sv", "v"):
        check_language(work, fmt)
    call(work, "yosys", "-qp",
         f"{FORMATS[fmt]} {source}; hierarchy -check -top {TOP}; proc; check -assert; "
         "write_verilog -noattr raw.v; synth -flatten -noabc; check -assert; scc -expect 0; "
         "write_json mapped.json")
    if fmt not in ("sv", "v"):
        source = "raw.v"
        check_language(work, "v", "raw")
    design = json.loads((work / "mapped.json").read_text())
    top = design["modules"][TOP]
    check_ports(top, inputs, outputs)
    cost = logic(top)
    require(cost["flops"] == 17 * outputs["offset"], cost)
    probes(work, fmt, design, outputs["offset"])
    for artifact in (source, "mapped.v"):
        replay(work, artifact, inputs, outputs, rows, counts)
    return cost


def verify(work, exe, old, edited):
    folder = HERE / "edited" if edited else HERE
    inputs, outputs = ports(edited)
    rows, counts = vectors(edited)
    if not edited:
        faults(work, exe, old, rows)
    cmd = [exe, folder / "scan_lut.xum"]
    result = interpreter(work, cmd, outputs, rows)
    diff = compare(rows, result)
    require(not diff, (folder, diff))
    print(folder.name, "events", len(rows), dict(counts))
    (work / "rows.txt").write_text("".join(
        "".join(word(row[k], w) for k, w in inputs.items()) + "\n" for row, _ in rows))
    for fmt in FORMATS:
        text = call(work, *cmd, "--emit", fmt)
        print(fmt, hardware(work, fmt, text, inputs, outputs, rows, counts))
    sv = (folder / "scan_lut.sv").read_text()
    print("explicit SV", hardware(work, "sv", sv, inputs, outputs, rows, counts))
    if edited:
        # Separate the choice of address expression from the choice of memory syntax.
        before = "reverse ? 3'd7 - position : position"
        require(sv.count(before) == 1, before)
        same = sv.replace(before, "position ^ {3{reverse}}")
        print("SV with matched XOR", hardware(work, "sv", same, inputs, outputs, rows, counts))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("baseline", type=Path, nargs="?")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        for edit in (False, True):
            verify(Path(tmp), args.compiler.resolve(), args.baseline and args.baseline.resolve(), edit)
