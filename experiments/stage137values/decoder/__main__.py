"""Replay instruction writes, header patches and disabled cycles from power-up."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.iteration.standalone import isolated_run
from experiments.narrow_fix.levels import masks
from experiments.stage78lang.replay import bench, require
from experiments.stage92.mask.replay import FORMATS, gate_cost, simulate

HERE = Path(__file__).parent
INPUTS = dict(clk=1, rst=1, take=1, header_only=1, raw=8)
OUTPUTS = dict(echo=8, target=2, operand=4, legal=1, clear_req=1, store_req=1, trace=4)


def stimulus():
    for line in (HERE / "startup.jsonl").read_text().splitlines():
        yield json.loads(line)["inputs"]
    for code in range(256):
        for take, patch, invert in [(1, 0, 0), (1, 1, 255), (0, 0, 15)]:
            data = code ^ invert
            for clk in (0, 1):
                yield dict(clk=clk, rst=0, take=take, header_only=patch, raw=data)


def vectors():
    # The register has no power-on value. Hold the low nibble independently.
    op, index, operand = "xx", "xx", "xxxx"
    history = "xxxx"
    for pins in stimulus():
        if pins["clk"]:
            if pins["rst"]:
                history = "0000"
                op, index, operand = "00", "00", "0000"
            elif pins["take"]:
                word = format(pins["raw"], "08b")
                op, index = word[:2], word[2:4]
                history = history[2:] + op
                if not pins["header_only"]:
                    operand = word[4:]
        # Reserved opcodes remain visible to the host but cause no request.
        flags = {"00": "100", "01": "110", "10": "101", "11": "000", "xx": "xxx"}
        yield pins, [op + index + operand, index, operand, *flags[op], history]


def variants():
    # Change just one rule between neighboring runs, keeping the datapath intact.
    design = (HERE / "manual.xum").read_text()
    yield "manual", design
    design = design.replace("Item(head = Header(op = Operation.idle, index = 0), value = 0)", "Item.zero")
    yield "record_zero", design
    design = design.replace("History(0)", "History.zero")
    yield "array_zero", design
    yield "decoder", (HERE / "decoder.xum").read_text()


def run(work, compiler, design):
    source = "decoder.xum"
    (work / source).write_text(design)
    rows = list(vectors())
    (work / "events.jsonl").write_text("".join(json.dumps(dict(inputs=p)) + "\n" for p, _ in rows))
    xumi = isolated_run(work, compiler)
    lookalike = design.replace(
        "    sync", "    struct Reply { head: Header, value: uint[4] }\n    sync"
    ).replace("unpack(Item, raw)", "unpack(Reply, raw)").replace("Slots[1]: Item", "Slots[1]: Reply")
    (work / "wrong.xum").write_text(lookalike)
    xumi("wrong.xum", "--emit", "sv", error="E_TYPE")
    lines = xumi(source, "--events", "events.jsonl", "--known-bits").splitlines()
    summary = json.loads(lines.pop())
    require(summary == dict(checked=0, engine="interpreter", events=len(rows), status="ok"), summary)
    for i, (line, (_, bits)) in enumerate(zip(lines, rows, strict=True), 1):
        want = dict(zip(OUTPUTS, map(masks, bits), strict=True))
        require(json.loads(line) == dict(event=i, after=want), (i, want, line))

    def encode(pins):
        return "".join(format(pins[k], f"0{w}b") for k, w in INPUTS.items())

    (work / "rows.txt").write_text("".join(encode(p) + "\n" for p, _ in rows))
    (work / "bench.v").write_text(bench(INPUTS, OUTPUTS, "decoder", len(rows)))
    costs = {}
    for fmt in FORMATS:
        costs[fmt], paths = gate_cost(work, [compiler, source], "decoder", fmt, INPUTS, OUTPUTS)
        for path in paths:
            out = simulate(work, path, "decoder")
            for i, (line, (_, bits)) in enumerate(zip(out, rows, strict=True), 1):
                require(line.split() == bits, (fmt, path, i, bits, line))
    return dict(events=len(rows), costs=costs, wrong_type="E_TYPE")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    compiler = parser.parse_args().compiler.resolve(strict=True)
    results = {}
    for variant, design in variants():
        with TemporaryDirectory() as tmp:
            results[variant] = run(Path(tmp), compiler, design)
        require(results[variant] == results["manual"], results)
    print(json.dumps(results))
