"""Compare a hand-wired pair of paths with the same pins grouped into interfaces."""
import argparse
import json
from pathlib import Path
from shutil import copyfile, copytree
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage7a.runner import check_ports
from experiments.stage13.hardware import logic
from experiments.stage62mul.__main__ import inventory
from experiments.stage78lang.replay import bench as event_bench, call
from experiments.stage91.composition import FIXTURE
from experiments.stage91.widths.cost import FORMATS
from experiments.stage92.sharing.__main__ import cold, hot
from experiments.stage92.sharing.layout import same
from experiments.stage93.boundary.__main__ import EMIT, edits, session
from experiments.stage99.physical import bench
from xumi_tools.wiring import read_contract
from xumi_tools.wiring.check import verify

HERE = Path(__file__).resolve().parent
TOP = "pair.xum"
ROOTS = ["blocks", "storage"]
PINS = ("clk rst left_data left_valid left_ready right_data right_valid right_ready "
        "north_data north_valid north_ready south_data south_valid south_ready").split()
INPUTS = dict(clk=1, rst=1, left_data=3, left_valid=1, right_data=3, right_valid=1,
              north_ready=1, south_ready=1)
OUTPUTS = dict(left_ready=1, right_ready=1, north_data=3, north_valid=1, south_data=3, south_valid=1)
SAVED = {"pair.x.bank.saved": 4, "pair.y.bank.saved": 4}


def vectors(mode):
    """The route selects one lane per sink. A load samples payload even if invalid."""
    saved = {lane: (0, 0) for lane in ("north", "south")}
    selection = ("right", "left") if mode == "cross" else ("left", "right")
    for n in range(24):
        ins = dict(rst=int(n in (0, 15)), left_data=n % 8, right_data=7 - n % 8,
                   left_valid=int(n % 3 != 0), right_valid=int(n % 2 == 0),
                   north_ready=int(n % 4 in (1, 2)), south_ready=int(n % 4 in (2, 3)))
        ready = {src + "_ready": ins[dst + "_ready"] for src, dst in zip(selection, saved)}
        if mode == "return":
            ready["left_ready"] = ins["south_ready"]

        def sample():
            out = ready.copy()
            for lane, (data, valid) in saved.items():
                out[lane + "_data"], out[lane + "_valid"] = data, valid
            return out

        row = dict(inputs=ins)
        if n:
            row["before"] = sample()
        for source, sink in zip(selection, saved):
            if ins["rst"]:
                saved[sink] = (0, 0)
            elif ins[sink + "_ready"]:
                data_from = "right" if mode == "alias" and source == "left" else source
                saved[sink] = (ins[data_from + "_data"], ins[source + "_valid"])
        yield dict(row, expect=sample())


def structure(art, grouped):
    graph = inventory(art["ir"])
    same(graph["registers"], SAVED, "state paths")
    paths = {"pair": "pair", **graph["instances"]}
    same(set(paths), {"pair", "pair.x", "pair.y", "pair.x.bank", "pair.y.bank"}, "paths")
    groups = art["signature"].get("interface_pins", {})
    same(set(groups), set(PINS[2:]) if grouped else set(), "top-level grouping")
    for fmt in ("map", "netmap"):
        same(art[fmt]["paths"], paths, fmt)
        same(art[fmt]["definitions"]["pair"].get("interface_pins", {}), groups, fmt)
    for fmt in ("sv", "v"):
        header = art[fmt].split("module pair(")[1].split(");")[0]
        pins = [line.split("//")[0].strip().rstrip(",").split()[-1]
                for line in header.splitlines() if line.split("//")[0].strip()]
        same(pins, PINS, fmt + " port order")


def hardware(work, art, rows):
    signature = art["signature"]
    (work / "tb.v").write_text(bench("pair", signature, rows))
    expected = [" ".join(str(r[phase][k]) for k in signature["outputs"])
                for r in rows for phase in ("before", "expect") if phase in r]
    return synthesize(work, art, expected, INPUTS, OUTPUTS, PINS, "tb", 8)


def synthesize(work, art, expected, inputs, outputs, pins, harness, flops):
    top = art["signature"]["module"]
    cost = {}
    for fmt, read in FORMATS.items():
        src = "dut." + fmt
        (work / src).write_text(art[fmt])
        if fmt in ("sv", "v"):
            call(work, "iverilog", "-g2012" if fmt == "sv" else "-g2005", "-s", top, "-tnull", src)
        call(work, "yosys", "-qp",
             f"{read} {src}; hierarchy -check -top {top}; proc; check -assert; write_json raw.json; "
             "write_verilog -noattr raw.v; synth -flatten -noabc; scc -expect 0; check -assert; "
             "write_json net.json; write_verilog -noattr net.v")
        for stage in ("raw", "net"):
            module = json.loads((work / (stage + ".json")).read_text())["modules"][top]
            check_ports(module, inputs, outputs)
            if stage == "raw":
                same(list(module["ports"]), pins, fmt + " port order")
            else:
                cost[fmt] = logic(module)
            dut = src if stage == "raw" and fmt in ("sv", "v") else stage + ".v"
            call(work, "iverilog", "-g2012", "-s", harness, "-o", "sim", dut, "tb.v")
            trace = call(work, "vvp", "sim").splitlines()
            same(trace, expected, (top, fmt, stage))
    same(list(cost.values()), [dict(flops=flops, combinational=0, depth=0)] * 4, top + " costs")
    return cost["sv"]


def rejected(spec, art, pin, point):
    try:
        verify(spec, {}, art["ir"], art["map"])
    except ValueError as error:
        text = str(error)
        same(text.startswith("pair." + pin + " "), True, text)
        same(f"expression at {TOP}:{point}" in text, True, text)
        return text
    raise AssertionError("wrong route accepted")


def first_difference(trace, rows):
    for i, (step, row) in enumerate(zip(trace[:-1], rows, strict=True), 1):
        for phase, key in (("before", "before"), ("after", "expect")):
            for pin, want in row.get(key, {}).items():
                got = step[phase][pin]
                if want != got:
                    return dict(sample=i, phase=phase, pin=pin, expected=want, actual=got)
    raise AssertionError("no observable difference")


def pair(work, compiler):
    for folder in ROOTS:
        copytree(FIXTURE / folder, work / folder)
    copyfile(HERE / TOP, work / TOP)
    raw = (work / TOP).read_text()
    spec, _ = read_contract(HERE / "pair.json")
    flat, _ = read_contract(HERE / "flat.json")
    crossed = {"top": "pair", "links": {"pair": [
        ["right", "x.a"], ["left", "y.a"], ["x.b", "north"], ["y.b", "south"]]}}
    rows = list(vectors("direct"))
    result = dict(cycles=len(rows), pins=PINS, registers=SAVED, edits={})
    with session(work, compiler, TOP, ROOTS, {}) as build:
        base = build(rows)
        art = base["artifacts"]
        structure(art, True)
        direct = verify(spec, {}, art["ir"], art["map"])
        same(len(direct["checked"]), 12, "directional field count")
        same(set(direct["checked"]["pair.x.a.data"]["through"]), {"pair.left_word"}, "alias")
        result["direct_cost"] = hardware(work, art, rows)
        result["reverse_contract"] = rejected(crossed, art, "x.a.data", "11:30-34")

        def undo():
            snapshot = build(rows)
            art = snapshot["artifacts"]
            same(art, base["artifacts"], "restored artifacts")
            same(snapshot["trace"], base["trace"], "restored trace")
            same(verify(spec, {}, art["ir"], art["map"]), direct, "restored route")
            return snapshot["rebuilt"]

        for name, old, new, code, line, token in [
            ("direction", "a.valid=left.valid", "a.ready=left.valid", "E_PORT", 14, "a.ready"),
            ("missing", "a.valid=left.valid, ", "", "E_PORT", 13, "x"),
            ("duplicate", "drive left.ready = x.a.ready",
             "drive left.ready = x.a.ready\n        drive left.ready = y.a.ready", "E_DUP", 18, "left.ready"),
        ]:
            with edits(work, [(TOP, old, new)]):
                diag = build(rows, reject=(code, TOP, line, token))
            result["edits"][name] = dict(code=code, at=diag["primary"], message=diag["message"], undo=undo())

        sources = "a.data=left_word, a.valid=left.valid"
        for name, changes in [
            ("flat", [(raw, (HERE / "flat/pair.xum").read_text())]),
            ("reorder", [(sources, "a.valid=left.valid, a.data=left_word")]),
            ("alias", [("left_word = left.data", "left_word = right.data")]),
            ("return", [("left.ready = x.a.ready", "left.ready = y.a.ready")]),
            ("cross", [
                (sources + ", b.ready=north.ready", "a.data=right_word, a.valid=right.valid, b.ready=north.ready"),
                ("a.data=right_word, a.valid=right.valid, b.ready=south.ready", sources + ", b.ready=south.ready"),
                ("left.ready = x.a.ready", "left.ready = y.a.ready"),
                ("right.ready = y.a.ready", "right.ready = x.a.ready"),
            ]),
        ]:
            changed = list(vectors(name))
            with edits(work, [(TOP, *change) for change in changes]):
                current = build(changed)
                item = result["edits"][name] = dict(rebuilt=current["rebuilt"], reused=current["reused"])
                art = current["artifacts"]
                structure(art, name != "flat")
                if name in ("alias", "return", "cross"):
                    point = {"alias": ("x.a.data", "11:31-35"), "return": ("left.ready", "17:30-37"),
                             "cross": ("x.a.data", "12:32-36")}[name]
                    item["rejection"] = rejected(spec, art, *point)
                    item["first_vs_direct"] = first_difference(current["trace"], rows)
                else:
                    same(current["trace"], base["trace"], name)
                if name in ("cross", "flat", "reorder"):
                    expected = {"cross": crossed, "flat": flat, "reorder": spec}[name]
                    same(len(verify(expected, {}, art["ir"], art["map"])["checked"]), 12, name)
                    item["cost"] = hardware(work, art, changed)
            item["undo"] = undo()
    return result


def levels(work, compiler):
    """Both edges together must sample the old source and previous synchronizer stage."""
    copyfile(HERE / "levels.xum", work / "levels.xum")
    rows = []
    # sclk, dclk, synchronous resets, held request; lower both clocks between pulses.
    for src, dst, rst, request in [(1, 1, 1, 0), (1, 1, 0, 1), (0, 1, 0, 1), (0, 1, 0, 1),
                                   (1, 0, 0, 0), (0, 1, 0, 0), (0, 1, 0, 0)]:
        for s, d in [(0, 0), (src, dst)]:
            rows.append(dict(inputs=dict(sclk=s, dclk=d, srst=rst, drst=rst, command_high_level=request)))
    expected = [None, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 1, 1, 0]
    for row, value in zip(rows, expected, strict=True):
        row["expect"] = dict(status_high_level=value)
    (work / "events.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    req = dict(version=1, top="levels.xum", events="events.jsonl", emit=EMIT)
    with subprocess.Popen([compiler, "--session-v1"], cwd=work, text=True,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as live:
        clean = cold(compiler, work, req)
        same(hot(live, req), clean, "dual-domain initial snapshot")
        trace = clean["trace"]
        same([event["after"]["status_high_level"] for event in trace[:-1]], expected, "level transfer")
        with edits(work, [("levels.xum", "status.high_level = sampled", "status.high_level = requested")]):
            failure = cold(compiler, work, req, ok=False)
            same(hot(live, req), failure, "dual-domain live diagnostic")
            diag = failure["diagnostic"]
            pos = diag["primary"]
            same((diag["code"], pos["file"], pos["line"], pos["column"]),
                 ("E_CDC", "levels.xum", 15, 35), "cross-domain read")
        current = hot(live, req)
        for key in ("artifacts", "trace"):
            same(current[key], clean[key], "dual-domain undo")
        live.stdin.close()
        same(live.wait(timeout=15), 1, "expected one failed edit")
    inputs = dict(sclk=1, dclk=1, srst=1, drst=1, command_high_level=1)
    outputs = dict(status_high_level=1)
    (work / "tb.v").write_text(event_bench(inputs, outputs, "levels", len(rows)))
    (work / "rows.txt").write_text("".join(
        "".join(str(row["inputs"][k]) for k in inputs) + "\n" for row in rows))
    cost = synthesize(work, clean["artifacts"], ["x" if bit is None else str(bit) for bit in expected],
                      inputs, outputs, [*inputs, *outputs], "bench", 3)
    return dict(events=len(rows), after=expected, cost=cost, diagnostic=diag, undo=current["rebuilt"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    exe = parser.parse_args().compiler.resolve(strict=True)
    with TemporaryDirectory() as tmp:
        result = dict(pair=pair(Path(tmp), exe), levels=levels(Path(tmp), exe))
    print(json.dumps(result, indent=2))
