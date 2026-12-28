"""One-line SB_IO experiment in a private tool directory."""
from difflib import unified_diff
from hashlib import sha256
from pathlib import Path

from ..stage33b.__main__ import digest, run
from ..stage36a.audit import elaborated
from ..stage36a.oracle import require

HERE = Path(__file__).resolve().parent
ORIGINAL = "b5b2bcd86c0d6eea269015aaebff1d5fb66e7ec3f7eded0bde07406e5ac99527"
CONTROL = "bd89507cf7dd1c25a3d490d846c3dab36ea6d63e8a33e72ffbe59598897ab0e4"
TRACES = dict(original=["1 0 x x", "11 0 x x"], control=["1 0 0 0", "11 0 0 0"])
TAIL = ["21 1 1 1", "31 0 0 0", "41 x x x", "51 z z z", "61 0 0 0"]


def change(source):
    require(sha256(source).hexdigest() == ORIGINAL, "unexpected model")
    start = source.index(b"\nmodule SB_IO (")
    end = source.index(b"\nendmodule", start)
    block = source[start:end]
    old = b"\talways @* begin\n\t\tif (PIN_TYPE[3])\n"
    require(block.count(old) == 1, "output selector changed")
    revised = source[:start] + block.replace(old, old.replace(b"always @*", b"always_comb")) + source[end:]
    lines = source.splitlines(keepends=True)
    changed = revised.splitlines(keepends=True)
    require([i for i,(a,b) in enumerate(zip(lines, changed, strict=True), 1) if a != b] == [75]
            and sha256(revised).hexdigest() == CONTROL, "unexpected second edit")
    delta = "".join(unified_diff(source.decode().splitlines(True), revised.decode().splitlines(True),
                                 fromfile="original.v", tofile="control.v", n=0))
    return revised, delta


def probe(work, path):
    source = path.read_bytes()
    revised, delta = change(source)
    (work/"model.diff").write_text(delta)
    traces = {}
    for name, data in (("original", source), ("control", revised)):
        model = name+".v"
        (work/model).write_bytes(data)
        run(work, "iverilog", "-g2012", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "tb", "-o",
            name+".vvp", HERE/"Pin.sv", model, log=name+".warnings")
        require(not (work/(name+".warnings")).read_bytes() and
                elaborated(work/(name+".vvp")) == {"SB_IO": 1}, "unexpected elaboration")
        traces[name] = run(work, "vvp", name+".vvp").splitlines()
        require(traces[name] == TRACES[name]+TAIL, f"different minimal trace: {traces[name]}")
    require(digest(path) == ORIGINAL, "source model changed")
    return dict(source=ORIGINAL, control=CONTROL, bench=digest(HERE/"Pin.sv"), diff=delta, traces=traces)
