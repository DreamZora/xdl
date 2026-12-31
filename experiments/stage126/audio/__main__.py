"""Exercise explicit scalar bindings through all five stream components."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import require
from experiments.stage96.runner import EMIT, session
from experiments.stage107.__main__ import expected, write_rows
from ..replay import hardware
from .traffic import workload

HERE = Path(__file__).resolve().parent
STD = HERE.parents[2] / "stdlib"
ORDER = ("clk rst stop sample_data sample_valid sample_ready reference_data reference_valid "
         "reference_ready meter_data meter_valid meter_ready record_data record_valid record_ready "
         "negative used").split()


def variants(text):
    yield "signed", text, "sint[W]"
    # At the raw boundary observe the same sign bit, not an unsigned comparison.
    for typ, sign in (("uint[W]", "bit_at(copies.a.data, W - 1)"), ("bit", "copies.a.data")):
        raw = text.replace("sint[W]", typ).replace("(copies.a.data < 0)", sign)
        yield typ, raw, typ


def run(work, exe, root, w, d, n):
    inputs, outputs, rows, counts = workload(w, d, n)
    if w == 8:
        short = list(map(json.loads, (HERE / "short.jsonl").read_text().splitlines()))
        require(rows[:len(short)] == short, "audio example drift")
    write_rows(work, rows, "trace.jsonl")
    top = work / "monitor.xum"
    key = "std" if (root / "std/stream.xum").is_file() else "trial"
    text = (HERE / top.name).read_text().replace("trial.stream", key + ".stream")
    top.write_text(text)
    req = dict(version=1, top=top.name, params=dict(W=w, D=d, N=n), emit=EMIT,
               sim="trace.jsonl", library_roots=[str(root)])
    old = dict(req, library_roots=[str(STD)],
               libs=[str(HERE.parents[1] / f) for f in ("stage116/pipeline.xum", "stage96/slot.xum")],
               overlays={str(top): (HERE / "legacy/monitor.xum").read_text()})
    requests = [("legacy", old, None)]
    for label, content, typ in variants(text):
        if typ != "bit" or w == 1:
            edited = dict(req, overlays={str(top): content})
            requests.append((label, edited, typ.replace("W", str(w))))
    broken = text.replace("stream.slot[T = sint[W]]", "stream.slot[T = uint[W]]")
    bad = dict(req, overlays={str(top): broken})
    results = session(work, exe, [r for _, r, _ in requests] + [bad, req])
    report = dict(samples=len(rows), traffic=counts)
    for (label, request, typ), got in zip(requests, results[:-2], strict=True):
        cold, = session(work, exe, [request])
        require(got["ok"], got.get("diagnostic"))
        require(got["trace"] == cold["trace"] == expected(rows)
                and got["artifacts"] == cold["artifacts"], label)
        art = got["artifacts"]
        if typ:
            for unit, definition in art["ir"]["definitions"].items():
                if unit != "monitor":
                    require(definition["type_parameters"]["T"]["type"] == typ, unit)
                for pin, signal in definition["signals"].items():
                    if pin.endswith(("_data", ".q")) or pin in ("held", "d", "q"):
                        require(signal["type"] == typ, (unit, pin, signal))
        report[label] = hardware(work, "monitor", ORDER, art, inputs, outputs, rows)
    failed, undo = results[-2:]
    error = failed["diagnostic"]
    require(error["code"] == "E_TYPE" and not failed["ok"], error)
    require(undo["artifacts"] == results[1]["artifacts"] and undo["trace"] == expected(rows), w)
    report["wrong_sign"] = error["primary"]
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--library-root", type=Path, default=HERE.parent / "lib")
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    root = args.library_root.resolve(strict=True)
    with TemporaryDirectory() as tmp:
        report = {w: run(Path(tmp), exe, root, w, d, n) for w, d, n in [(8, 3, 2), (1, 1, 1)]}
    print(json.dumps(report, indent=2))
