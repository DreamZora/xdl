"""Test result contexts separately from operand inference and trailing uses."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..round2.widths.front import rejection
from ..stage7a.runner import invoke, success
from . import HERE, require

# A diagnostic has an exact token, including which occurrence of '?'.
INNER = ("E_TYPE", "?", 2)
TYPE = ("E_TYPE", "y", 1)  # at the drive, not the declaration
# name, result type, expression, bare rejection, annotated rejection
CASES = (
    ("branch", "uint[W]", "sel ? 0 : x", None, None),
    ("branch_nested", "uint[W]", "sel ? x : (sel ? 1 : 2)", INNER, None),
    ("nested_pair", "uint[W]", "sel ? (sel ? 128 : 127) : (sel ? 0 : 255)", INNER, None),
    ("nested_bit", "bit", "sel ? (sel ? 0 : 1) : 1", INNER, None),
    ("one_bit_vec", "uint[1]", "sel ? 0 : 1", ("E_TYPE", "?", 1), None),
    ("unary_bit", "bit", "!0", None, None),
    ("bit_index", "bit", "bit_at(x, W - 1)", None, None),
    ("slice_bit", "bit", "slice(x, 0, 0)", TYPE, ("E_TYPE", "slice", 1)),
    ("index_uint", "uint[1]", "bit_at(x, 0)", TYPE, ("E_TYPE", "bit_at", 1)),
    ("concat_short", "uint[W]", "cat(sel, x)", TYPE, ("E_TYPE", "cat", 1)),
    ("carry", "uint[W]", "sel ? 0 : (sel ? 128 : x +& 1)", TYPE, ("E_TYPE", "?", 1)),
    ("anchor", "uint[W]", "1 +% (x & 0)", None, None),
    ("outer_anchor", "uint[W]", "(x & 0) | (sel ? (sel ? 1 : 2) : 0)", INNER, INNER),
    ("constant_cat", "uint[W]", "cat(1, 2)", ("E_TYPE", "cat", 1), ("E_TYPE", "cat", 1)),
    ("constant_slice", "uint[W]", "slice(255, W - 1, 0)",
     ("E_TYPE", "slice", 1), ("E_TYPE", "slice", 1)),
    ("constant_cmp", "bit", "1 == 2", ("E_TYPE", "==", 1), ("E_TYPE", "==", 1)),
    ("unsigned_cmp", "bit", "x == 256", ("E_RANGE", "256", 1), ("E_RANGE", "256", 1)),
    ("truncation", "uint[W]", "sel ? 0 : sel ? 128 : 256", INNER, ("E_RANGE", "256", 1)),
)


def cases():
    for key, result, expr, bare, typed in CASES:
        yield key, 8, result, result, expr, bare, typed
    for width in (8, 9, 65, 129):
        for overflow in (0, 1):
            literal = str((1 << width) + overflow - 1)
            yield (f"width{width}_{overflow}", width, "uint[W]", "uint[W + 1 - 1]",
                   f"sel ? 0 : (sel ? 1 : {literal})", INNER,
                   ("E_RANGE", literal, 1) if overflow else None)
    for width in (8, 9):
        yield (f"stale{width}", width, "uint[W]", "uint[8]", "sel ? 128 : 127",
               ("E_TYPE", "?", 1), TYPE if width == 9 else None)


def outcome(work, exe, source, width, fault, result):
    (work/"input.xdl").write_text(source)
    proc = invoke(work, [exe, "input.xdl", "-P", f"W={width}", "--emit", "ir"])
    if fault is None:
        ir = json.loads(success(proc))
        wire = ir["signals"]["y"]
        require(wire["type"] == result.replace("W", str(width)) and wire["role"] == "wire", wire)
        return wire["type"]
    code, token, nth = fault
    line = 3 if token == "y" else 2
    text = source.splitlines()[line-1]
    start = 0
    for _ in range(nth):
        start = text.index(token, start) + len(token)
    expected = dict(code=code, token=token, line=line, column=start-len(token)+1, end_column=start+1)
    actual = rejection(proc, source)
    actual.pop("message")
    require(actual == expected, (source, expected, actual))
    return expected


def probe(work, plain, candidate):
    records = {}
    for name, width, result, annotation, expr, bare, typed in cases():
        body = ("module Probe[W:pos=8](in sel:bit, in x:uint[W], out q:"+result+") {\n"
                "    let y@ = "+expr+"\n    drive q = y\n}\n")
        untyped = body.replace("@", "")
        marked = body.replace("@", ": "+annotation)
        original = outcome(work, plain, untyped, width, bare, result)
        require(outcome(work, candidate, untyped, width, bare, result) == original, name)
        outcome(work, plain, marked, width, ("E_SYNTAX", ":", 1), result)
        records[name] = dict(bare=original,
                             marked=outcome(work, candidate, marked, width, typed, result))
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, default=Path("target/p45a"))
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    base = args.base.resolve()
    with TemporaryDirectory(dir=base) as temp:
        records = probe(Path(temp), base/"plain", base/"experimental-local-types")
    (base/"front.json").write_text(json.dumps(records, indent=2, sort_keys=True)+"\n")
    if args.compare:
        require(records == json.loads((HERE/"front.json").read_text()), "diagnostics changed")
    print(len(records), "probe pairs")


if __name__ == "__main__":
    main()
