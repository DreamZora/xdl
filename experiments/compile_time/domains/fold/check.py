"""Exercise one stateless BlockFold layout against a logical lane reference."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage13.hardware import logic
from experiments.stage7a.runner import check_ports
from experiments.stage78lang.replay import bench, call, require
from experiments.stage91.types.check import bits
from experiments.stage92.mask.replay import FORMATS, simulate
from experiments.stage92.sharing.__main__ import cold

from .oracle import HERE, ORIGINAL, SHAPES, pins, vectors

TOP = "BlockFold"
FILE = TOP + ".xdl"
QUERY = "$packed_width(Result)"
OLD = (ORIGINAL / FILE).read_text()
PLAIN = (HERE / "plain" / FILE).read_text()
ORDER = ("src_valid", "src_data", "src_ready", "mode", "dst_valid", "dst_data", "dst_ready")


def extract(text, at):
    return text.splitlines()[at["line"]-1][at["column"]-1:at["end_column"]-1]


def structural(art, source, params, inputs, outputs, swapped, wide):
    sig = art["signature"]
    n, w = params["N"], params["W"]
    for kind, expected in (("inputs", inputs), ("outputs", outputs)):
        require({k: v["width"] for k, v in sig[kind].items()} == expected, sig)
    ir = art["ir"]
    sidecar = art["netmap"]["definitions"][TOP]
    for item in (ir, sig, sidecar):
        require(item["parameters"] == params, item["parameters"])
        fields = item["interface_pins"]
        for group, role, typ in (("src", "sink", "Block"), ("dst", "source", "Reply")):
            for fld in ("valid", "ready", "data"):
                p = fields[f"{group}_{fld}"]
                require((p["role"], p["kind"], p["path"]) == (role, typ, group+"."+fld), p)
                require(extract(source, p["field_at"]) == fld, p)
    layout = ir["signals"]["result"]["layout"]
    require(layout["width"] == outputs["dst_data"] and layout["name"] == "Result", layout)
    members = [(f["name"], f["low"], f["width"]) for f in layout["fields"]]
    expected = [("fault", w, 2 if wide else 1), ("value", 0, w)]
    if swapped:
        expected = [("value", 1, w), ("fault", 0, 1)]
    require(members == expected, members)
    for i in range(n):
        symbol = f"lane$gen${i}"
        entry = sidecar["signals"][symbol]
        require(extract(source, entry["source"]) == "lane", symbol)
        for fmt in ("v", "sv"):
            require(extract(art[fmt], entry[fmt]) == symbol, (fmt, symbol))
    for fmt in ("v", "sv"):
        lines = art[fmt].splitlines()[1:len(ORDER)+1]
        require(tuple(line.split()[-1].rstrip(",") for line in lines) == ORDER, lines)


def hardware(work, art, inputs, outputs, rows):
    (work / "bench.v").write_text(bench(inputs, outputs, TOP, len(rows)))
    (work / "rows.txt").write_text("".join(bits(r["inputs"], inputs)+"\n" for r in rows))
    expect = [[format(r["expect"][k], f"0{width}b") for k, width in outputs.items()] for r in rows]
    costs = {}
    for fmt, reader in FORMATS.items():
        path = "dut." + fmt
        (work / path).write_text(art[fmt])
        call(work, "yosys", "-qp",
             f"{reader} {path}; hierarchy -check -top {TOP}; proc; check -assert; "
             "select -assert-none t:$div t:$divfloor t:$mod t:$modfloor; "
             "write_verilog -noattr raw.v; synth -flatten -noabc; check -assert; "
             "scc -expect 0; write_json net.json; write_verilog -noattr net.v")
        design = json.loads((work / "net.json").read_bytes())["modules"][TOP]
        check_ports(design, inputs, outputs)
        costs[fmt] = logic(design)
        require(costs[fmt]["flops"] == 0, costs)
        for src in (path if fmt in ("v", "sv") else "raw.v", "net.v"):
            actual = simulate(work, src, TOP)
            for i, (got, want) in enumerate(zip(actual, expect, strict=True), 1):
                require(got.split() == want, (fmt, src, i, got, want))
    return costs


def compile_case(work, exe, source, params, *, swapped=False, wide=False):
    n, w = params["N"], params["W"]
    tagged = params.get("LAYOUT") == 2
    rows = list(vectors(n, w, tagged))
    inputs, outputs = pins(n, w, tagged)
    if wide:
        outputs["dst_data"] += 1
        for r in rows:
            if r["expect"]["dst_data"] >> w:
                r["expect"]["dst_data"] = 3 << w
    if swapped:
        # Same bits, but fault becomes bit zero instead of bit W.
        for r in rows:
            high, low = divmod(r["expect"]["dst_data"], 1 << w)
            r["expect"]["dst_data"] = (low << 1) | high
    (work / FILE).write_text(source)
    (work / "vectors.jsonl").write_text("".join(json.dumps(r)+"\n" for r in rows))
    req = dict(version=1, top=FILE, no_source_comments=True, params=params, sim="vectors.jsonl",
               emit=["signature", "ir", "netmap", *FORMATS])
    reply = cold(exe, work, req)
    trace = reply["trace"]
    require(trace.pop() == dict(samples=len(rows), status="ok", engine="interpreter",
                                checked=len(rows)), "missing samples")
    for i, (got, row) in enumerate(zip(trace, rows, strict=True), 1):
        require(got == dict(sample=i, before=None, after=row["expect"]), got)
    art = reply["artifacts"]
    structural(art, source, params, inputs, outputs, swapped, wide)
    result = dict(samples=len(rows), pins=inputs["src_data"], outputs=outputs["dst_data"],
                  costs=hardware(work, art, inputs, outputs, rows))
    return {k: art[k] for k in FORMATS}, result


def cases():
    for n, w in SHAPES:
        for variant in ("original", "raw", "tagged"):
            params = dict(N=n, W=w)
            if variant != "original":
                params.update(LAYOUT=1 if variant == "raw" else 2)
            yield f"{variant}/{n}/{w}", OLD if variant == "original" else PLAIN, params


if __name__ == "__main__":
    from sys import argv

    compiler = Path(argv[1]).resolve(strict=True)
    with TemporaryDirectory() as tmp:
        results = {key: compile_case(Path(tmp), compiler, source, params)[1]
                   for key, source, params in cases()}
    print(json.dumps(results, sort_keys=True, indent=2))
