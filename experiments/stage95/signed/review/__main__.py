"""Reproduce rejected candidates, then verify the revised standalone compiler."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report
from ..check import (BASE, PROBE, HERE, ROOT, MAC, FORMATS, run, equal, trace, bench,
                     combinational, save, signed, cli, cases, control)

HERE_REVIEW = Path(__file__).resolve().parent
REVISED = ROOT / "target/stage95signed/revised"
FIX = REVISED / "target/release/xdl"


def chain(work, n):
    width = n + 3
    expr = "x" + " +& 1" * n
    source = f"module Chain(in x: sint[3], out z: sint[{width}]) {{\n    drive z = {expr}\n}}\n"
    top = f"Chain{n}.xum"
    (work / top).write_text(source)
    rows = [(dict(x=v), None, dict(z=(signed(v, 3) + n) % (1 << width))) for v in range(8)]
    trace(work, [FIX, top], rows)
    bench(work, "Chain", dict(x=3), dict(z=width), rows)
    sizes = {}
    for fmt, suffix in FORMATS.items():
        path = work / ("chain" + suffix)
        path.write_text(run(work, FIX, top, "--emit", fmt))
        combinational(work, "Chain", fmt, path.name, len(rows))
        sizes[fmt] = path.stat().st_size
    if sizes["sv"] > 200*n+250:
        raise ValueError(f"{n} adders produced {sizes['sv']} bytes")
    mapping = run(work, FIX, top, "--emit", "map")
    (work / "map.json").write_text(mapping)
    run(work, FIX, top, "--verify-map", "map.json", "--verify-sv", "chain.sv", "--verify-v", "chain.v")
    signals = json.loads(mapping)["definitions"]["Chain"]["signals"]
    wires = [s for s in signals.values() if s["role"] == "let"]
    equal(len(wires), n-1, n)
    positions = sorted(wire["source"]["column"] for wire in wires)
    equal(positions, [17 + 5*i for i in range(n-1)], n)
    for wire in wires:
        at = wire["source"]
        equal(source.splitlines()[at["line"]-1][at["column"]-1:at["end_column"]-1], "+&", n)
        for fmt in ("v", "sv"):
            equal(wire[fmt]["name"].startswith("xdl$signed_add$"), True, fmt)
    old = None
    if n <= 10:
        old = len(run(work, PROBE, top, "--emit", "sv").encode())
    return dict(depth=n, old_sv=old, sizes=sizes, wires=len(wires), samples=len(rows))


def errors(work):
    report = {}
    for name, code, token, text in [
        ("Interface", "E_INTERFACE", "sint", "unpack"),
        ("Ambiguous", "E_NAME", "as_sint", "rename"),
        ("BitProduct", "E_TYPE", "y", "bit is not a word"),
        ("NegShift", "E_TYPE", "-1", "natural or uint"),
        ("StateCast", "E_CONST", "as_sint", "integer constant")]:
        path = name + ".xum"
        source = (HERE_REVIEW / path).read_text()
        (work / path).write_text(source)
        req = json.dumps(dict(version=1, top=path)) + "\n"
        old_rc = int(name not in ("Ambiguous", "Interface"))
        old = json.loads(run(work, PROBE, "--session-v1", stdin=req, status=old_rc))
        new = json.loads(run(work, FIX, "--session-v1", stdin=req, status=1))["diagnostic"]
        p = new["primary"]
        equal(new["code"], code, name)
        equal(text in new["message"], True, name)
        equal(source.splitlines()[p["line"]-1][p["column"]-1:p["end_column"]-1], token, name)
        report[name] = dict(original=old.get("diagnostic", {}).get("message", "accepted"),
                            code=code, token=token, at=p, revised=new["message"])
    return report


def compare():
    ordinary = HERE / "plain/Names.xum"
    for fmt in ("ir", "signature", "map", "netmap", *FORMATS):
        equal(run(ROOT, FIX, ordinary, "--emit", fmt), run(ROOT, BASE, ordinary, "--emit", fmt), fmt)
    names = [(dict(data=i), None, dict(result=((i + 1) % 8) ^ 2)) for i in range(8)]
    trace(ROOT, [FIX, ordinary], names)
    control_cast = HERE_REVIEW / "NoConflict.xum"
    casts = [(dict(a=i), None, dict(raw=i, negative=i >> 2)) for i in range(8)]
    trace(ROOT, [FIX, control_cast], casts)
    # A colliding function that returns a constant formerly masqueraded as a cast.
    trace(ROOT, [PROBE, HERE_REVIEW / "Ambiguous.xum"],
          [(dict(a=7), None, dict(raw=0, negative=0))])
    examples = [[HERE / "typed/Memory.xum"], [HERE / "typed/Boundary.xum"],
                [HERE / "hold/typed/orientation.xum"],
                [HERE / "edit/answers/sint/repair/limit_drive.xdl"]]
    for width in (1, 3, 17, 65, 129):
        args = cli("typed", "Control", {"W": width})[1:]
        trace(ROOT, [FIX, *args], control(width)[2])
        examples.append(args)
    for key, params in MAC.items():
        args = cli("typed", "Trial", dict(zip("WSL", params)))[1:]
        trace(ROOT, [FIX, *args], list(cases(key)))
        examples.append(args)
    for args in examples:
        for fmt in ("v", "sv", "rtlil", "gates", "map", "netmap"):
            equal(run(ROOT, FIX, *args, "--emit", fmt), run(ROOT, PROBE, *args, "--emit", fmt), fmt)
        sig = json.loads(run(ROOT, FIX, *args, "--emit", "signature"))
        equal(sig["format"], "xdl-signed-signature-probe", args)
        ir = json.loads(run(ROOT, FIX, *args, "--emit", "ir"))
        expected = "project" if "definitions" in ir else "ir"
        equal(ir["format"], f"xdl-signed-{expected}-probe", args)
    return dict(comparisons=len(examples), ordinary_names=len(names), casts=len(casts))


def ranges():
    _, *args = cli("typed", "Control", {"W": 3})
    frozen = run(ROOT, PROBE, *args, "--emit", "ir")
    revised = run(ROOT, FIX, *args, "--emit", "ir")
    command = ["python3", "-m", "xdl_tools.ranges", "-", "sum"]
    old = json.loads(run(ROOT, *command, stdin=frozen, status=1))
    equal(old["overflows"], 28, "old consumer silently treated sint as unsigned")
    rejected = subprocess.run(command, text=True, cwd=ROOT, input=revised, capture_output=True, timeout=15)
    equal(rejected.returncode, 2, "old tools must reject signed format")
    equal("E_RANGE_INPUT" in rejected.stderr, True, rejected.stderr)
    fixed = json.loads(run(REVISED, *command, stdin=revised))
    equal((fixed["overflows"], fixed["bound"], fixed["checked"]), (0, [-8, 6], 64), fixed)
    wrap = json.loads(run(REVISED, *command[:-1], "wrapped", stdin=revised, status=1))
    equal(wrap["overflows"], 16, wrap)
    return dict(false_reports=old["overflows"], revised=fixed["overflows"], wrapped=wrap["overflows"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", type=new_report, metavar="NEW_FILE")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        report = dict(errors=errors(Path(tmp)), accepted=compare(), ranges=ranges(),
                      chain=[chain(Path(tmp), n) for n in (2, 4, 6, 8, 10, 32, 64)])
    save(report, "review.json", args.record)
