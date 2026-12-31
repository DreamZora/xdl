"""Exercise the isolated Python tools against real typed IR and record codecs."""
from itertools import product
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

# tools.sh runs this file inside the pinned pre-migration Python probe.
# Current callers import the helpers from the installed Xumi tool package.
if __name__ == "__main__":
    from xdl_tools.ranges import check
    from xdl_tools.records import Catalog
else:
    from xumi_tools.ranges import check
    from xumi_tools.records import Catalog

HERE = Path(__file__).resolve().parent
EXE = HERE.parents[2] / "target/stage95signed/probe/target/release/xdl"


def build(*args, stdin=""):
    p = subprocess.run([EXE, *args], input=stdin, text=True, check=True, timeout=15, capture_output=True)
    return p.stdout


def expect(got, wanted):
    if got != wanted:
        raise ValueError((got, wanted))


def bounds():
    graph = json.loads(build(HERE / "typed/Control.xum", "--lib", HERE / "typed/multiply.xum",
                             "--emit", "ir"))
    for signal, misses in (("sum", 0), ("wrapped", 16)):
        report = check(graph, signal)
        expect(report["bound"], [-8, 6])
        expect(report["overflows"], misses)
        expect(report["checked"], 64)
        expect(report["signed"], True)
    report = check(graph, "below", assume=dict(value=[-4, -1], limit=[0, 3]))
    expect(report["bound"], [1, 1])
    expect(report["signed"], False)
    graph = json.loads(build(HERE / "typed/multiply.xum", "--emit", "ir"))
    expect(check(graph, "result")["bound"], [-6, 8])
    graph = json.loads(build(HERE / "plain/multiply.xum", "--emit", "ir"))
    expect(check(graph, "result", signed=True)["bound"], [-6, 8])
    expect(check(graph, "result")["bound"], [0, 31])


def codecs(work):
    catalog = work / "layout.json"
    count = 0
    for w, extra in ((1, False), (3, False), (3, True)):
        fields = [["delta", 0, f"sint[{w}]"]]
        if extra:
            fields.append(["flag", w, "bit"])
        spec = dict(records=dict(pair=dict(width=w + int(extra), fields=fields)))
        catalog.write_text(json.dumps(spec))
        path = work / "pair.xum"
        path.write_text(Catalog(catalog).codec("pair"))
        sig = json.loads(build(path, "--emit", "signature"))
        expect(sig["outputs"]["read_delta"]["type"], f"sint[{w}]")
        expect(sig["outputs"]["packed_word"]["type"], f"uint[{w + int(extra)}]")
        mask = (1 << w) - 1
        rows = []
        for value, raw in product(range(1 << (w + int(extra))), repeat=2):
            inputs = dict(value_delta=value & mask, raw_word=raw)
            outputs = dict(packed_word=value, mask_delta=mask, read_delta=raw & mask)
            if extra:
                inputs.update(value_flag=value >> w)
                outputs.update(mask_flag=1 << w, read_flag=raw >> w)
            rows.append(json.dumps(dict(inputs=inputs, expect=outputs)) + "\n")
        result = json.loads(build(path, "--sim", "-", stdin="".join(rows)).splitlines()[-1])
        expect(result["checked"], len(rows))
        count += len(rows)
    return count


if __name__ == "__main__":
    bounds()
    with TemporaryDirectory() as tmp:
        print("range checks passed, codec samples:", codecs(Path(tmp)))
