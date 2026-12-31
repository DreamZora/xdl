"""Signed full product carried across module ports with ordinary local records."""
from argparse import ArgumentParser
from itertools import product
import json
from pathlib import Path
from subprocess import PIPE, Popen
from tempfile import TemporaryDirectory

from experiments.example_history import ROOT as HISTORY
from experiments.stage13.hardware import logic
from experiments.stage7a.runner import check_ports
from experiments.stage78lang.replay import bench, call, require
from experiments.stage91.types.check import bits
from experiments.stage92.mask.replay import FORMATS, simulate
from experiments.stage92.sharing.__main__ import cold, hot

EXAMPLE = HISTORY / "examples/signed"
TOP, LEAF = "threshold.xum", "multiply.xum"
SOURCES = {name: (EXAMPLE / name).read_text() for name in (TOP, LEAF)}
COMPARE = "greater(result, Signed(raw = limit))"
WORD = "uint[W + 2]"


def vectors(w):
    def values(width):
        half = 1 << (width-1)
        if w <= 3 or width == 2:
            return range(-half, half)
        return [-half, 1-half, -1, 0, 1, half-2, half-1]

    for sample, gain, limit in product(values(w), values(2), values(w+2)):
        full = sample * gain
        yield dict(inputs=dict(sample=sample % (1 << w), gain=gain % 4, limit=limit % (4 << w)),
                   expect=dict(code=full % (4 << w), negative=int(full < 0), above=int(full > limit)))


def plain():
    """Drop the wrapper only, keeping the expression and instance structure."""
    top = SOURCES[TOP].replace(COMPARE, "greater(result, limit)").replace("pack(result)", "result")
    leaf = SOURCES[LEAF].replace("Signed(raw = smul(sample, gain))", "smul(sample, gain)")
    declaration = "    struct Signed { raw: uint[W + 2] }\n"
    return {k: s.replace(declaration, "").replace("Signed", WORD).replace(".raw", "")
            for k, s in ((TOP, top), (LEAF, leaf))}


def faults():
    top = SOURCES[TOP]
    for label, before, after in (
        ("uint", "result: Signed", "result: " + WORD),
        ("raw_limit", "Signed(raw = limit)", "limit"),
        ("literal", "Signed(raw = limit)", "0"),
        ("compare", COMPARE, "result > 0"),
        ("unpack", "pack(result)", "result"),
        ("unsigned", COMPARE, "pack(result) > limit"),
    ):
        require(top.count(before) == 1, label)
        yield label, TOP, top.replace(before, after)
    yield "other_type", LEAF, SOURCES[LEAF].replace("Signed", "Magnitude")
    yield "field", LEAF, SOURCES[LEAF].replace("raw", "payload")


def edits(work, exe):
    for name, source in SOURCES.items():
        (work / name).write_text(source)
    smoke = (EXAMPLE / "short.jsonl").read_text()
    (work / "short.jsonl").write_text(smoke)
    req = dict(version=1, top=TOP, libs=[LEAF], sim="short.jsonl",
               emit=["ir", "signature", "map", "netmap", *FORMATS])
    initial = cold(exe, work, req)
    result = {}
    with Popen([exe, "--session-v1"], cwd=work, stdin=PIPE, stdout=PIPE, text=True) as live:
        require(hot(live, req) == initial, "wrong initial state")
        for label, name, altered in faults():
            path = work / name
            path.write_text(altered)
            if label == "unsigned":
                cold(exe, work, {k: v for k, v in req.items() if k != "sim"})
            answer = hot(live, req)
            d = answer["diagnostic"]
            require(d == cold(exe, work, req, ok=False)["diagnostic"], label)
            require(d["code"] == ("E_MISMATCH" if label == "unsigned" else "E_TYPE"), d)
            p = d["primary"]
            line = (work / p["file"]).read_text().splitlines()[p["line"] - 1]
            require(line[p["column"]-1:p["end_column"]-1], p)
            if label == "unsigned":
                require(d["event"] == dict(kind="sample", index=1, phase="after", signal="above",
                                           expected=0, actual=1,
                                           inputs=json.loads(smoke.splitlines()[0])["inputs"]), d)
            path.write_text(SOURCES[name])
            recovered = hot(live, req)
            for key in ("artifacts", "trace"):
                require(recovered[key] == initial[key], (label, key))
            dirty = ["threshold"] if label == "unsigned" else []
            require(recovered["rebuilt"] == dirty and recovered["plan_reused"] == (not dirty),
                    (label, recovered["rebuilt"], recovered["plan_reused"]))
            result[label] = dict(diagnostic=d, rebuilt=recovered["rebuilt"],
                                 reused=recovered["reused"], plan_reused=recovered["plan_reused"])
        # Changing both endpoint names preserves the wire layout but invalidates both definitions.
        for name, source in SOURCES.items():
            (work / name).write_text(source.replace("Signed", "Product"))
        changed = hot(live, req)
        require(changed == cold(exe, work, req) and changed["trace"] == initial["trace"], "rename")
        require(len(changed["rebuilt"]) == 2, changed["rebuilt"])
        for name, source in SOURCES.items():
            (work / name).write_text(source)
        require(hot(live, req) == initial, "rename rollback")
        result["rename"] = changed["rebuilt"]
        live.stdin.close()
        require(live.wait(timeout=10) == 1, "expected a session with rejected edits")
    return result


def hardware(work, artifacts, inputs, outputs, rows):
    expected = [[format(row["expect"][p], f"0{w}b") for p, w in outputs.items()] for row in rows]
    (work / "bench.v").write_text(bench(inputs, outputs, "threshold", len(rows)))
    (work / "rows.txt").write_text("".join(bits(row["inputs"], inputs) + "\n" for row in rows))
    area = {}
    for fmt, read in FORMATS.items():
        src = "dut." + fmt
        (work / src).write_text(artifacts[fmt])
        call(work, "yosys", "-qp",
             f"{read} {src}; hierarchy -check -top threshold; proc; check -assert; "
             "write_verilog -noattr raw.v; synth -flatten -noabc; scc -expect 0; check -assert; "
             "write_verilog -noattr net.v; write_json net.json")
        module = json.loads((work / "net.json").read_text())["modules"]["threshold"]
        check_ports(module, inputs, outputs)
        area[fmt] = logic(module)
        require(area[fmt]["flops"] == 0, area)
        for path in (src if fmt in ("sv", "v") else "raw.v", "net.v"):
            lines = simulate(work, path, "threshold")
            for i, (got, want) in enumerate(zip(lines, expected, strict=True), 1):
                require(got.split() == want, (fmt, path, i, got, want))
    return area


def compare(work, exe, w):
    inputs = dict(sample=w, gain=2, limit=w+2)
    outputs = dict(code=w+2, negative=1, above=1)
    rows = list(vectors(w))
    (work / "inputs").write_text("".join(json.dumps(row) + "\n" for row in rows))
    result = dict(samples=len(rows))
    for variant, texts in (("plain", plain()), ("record", SOURCES)):
        for name, src in texts.items():
            (work / name).write_text(src)
        req = dict(version=1, top=TOP, libs=[LEAF], sim="inputs", params={"W": w}, emit=["ir", *FORMATS])
        reply = cold(exe, work, req)
        records = reply["trace"]
        require(records.pop() == dict(engine="interpreter", checked=len(rows), samples=len(rows),
                                      status="ok"), w)
        for i, (t, row) in enumerate(zip(records, rows, strict=True), 1):
            require(t == dict(sample=i, before=None, after=row["expect"]), (i, t, row))
        artifacts = reply["artifacts"]
        definitions = artifacts["ir"]["definitions"]
        leaf = definitions[f"multiply$W${w}"]
        layout = None
        if variant == "record":
            field = dict(name="raw", low=0, type=f"uint[{w+2}]", width=w+2)
            layout = dict(name="Signed", fields=[field], width=w+2)
        for sig in (leaf["signature"]["outputs"]["product"],
                    definitions["threshold"]["signals"]["result"]):
            require(sig.get("layout") == layout and sig["type"] == f"uint[{w+2}]", sig)
        result[variant] = hardware(work, artifacts, inputs, outputs, rows)
    return result


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    exe = parser.parse_args().compiler.resolve(strict=True)
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        results = dict(edits=edits(root, exe), widths={})
        for width in (1, 3, 17, 65, 129):
            results["widths"][width] = compare(root, exe, width)
    print(json.dumps(results, indent=2))
