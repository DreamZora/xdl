"""Sealed stimuli, independent bit-by-bit oracle, pin faults and software replay."""
import argparse
import json
import re
import subprocess
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
BASE = HERE / "Task.xdl"
PROBE = HERE / "Probe.xdl"
INPUTS = dict(sheet=36, glyph=3, column=3, put=1)
OUTPUTS = dict(dots=6, cursor=5, store_en=1, need_glyph=1, need_cell=1)
STUCK = {"glyph_low": ("glyph_ok", 0), "glyph_high": ("glyph_ok", 1),
         "cell_low": ("cell_ok", 0), "cell_high": ("cell_ok", 1)}
EDITS = {
    "dots_shift": ("drive dots = pattern",
                   "drive dots = cat(slice(pattern, 4, 0), bit_at(pattern, 5))"),
    "cursor_shift": ("drive cursor = cells",
                     "drive cursor = cat(slice(cells, 3, 0), bit_at(cells, 4))"),
    "always_put": ("let request: bit = put", "let request: bit = 1"),
}
FAULTS = (*STUCK, *EDITS)


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def vectors():
    addresses = ["".join(v) for v in product("01X", repeat=3)]
    for words, put in [
        ((0, 1, 21, 42, 63, 32), 1),
        ((63, 0, 33, 4, 3, 31), 0),
        ((0,) * 6, 1),
        ((63,) * 6, 1),
        (("X00000", 42, 0, 63, 1, "101X01"), 1),
    ]:
        sheet = "".join(w if isinstance(w, str) else f"{w:06b}" for w in reversed(words))
        for glyph, column in product(addresses, repeat=2):
            yield dict(sheet=sheet, glyph=glyph, column=column, put=str(put))


def completions(bits):
    """Enumerate all consistent integers, including unknown bits in unused words."""
    return [int("".join(v), 2) for v in product(*("01" if b == "X" else b for b in bits))]


def concrete(sheet, glyph, column, put, fault):
    words = [(sheet >> (6 * n)) % 64 for n in range(6)]
    cells = [1, 2, 4, 8, 16]
    dots = words[glyph] if glyph < len(words) else 0
    cursor = cells[column] if column < len(cells) else 0
    if fault == "dots_shift":
        dots = (dots * 2) % 63 if dots != 63 else 63
    if fault == "cursor_shift":
        cursor = (cursor * 2) % 31
    flags = dict(glyph_ok=glyph < len(words), cell_ok=column < len(cells))
    if fault in STUCK:
        key, value = STUCK[fault]
        flags[key] = value
    active = put or fault == "always_put"
    return (dots, cursor, int(active and all(flags.values())),
            int(active and not flags["glyph_ok"]), int(active and not flags["cell_ok"]))


def oracle(row, fault=None):
    """Consensus over the Cartesian product, independent of the XDL operators."""
    require(fault is None or fault in FAULTS, fault)
    variants = product(*(completions(row[p]) for p in INPUTS))
    outputs = [concrete(*pins, fault) for pins in variants]
    answer = {}
    for (pin, width), vals in zip(OUTPUTS.items(), zip(*outputs), strict=True):
        mask = (1 << width) - 1
        for val in vals:
            mask &= ~(val ^ vals[0])
        answer[pin] = dict(known=mask, value=vals[0] & mask)
    return answer


def inject(text, fault):
    if fault in STUCK:
        # Disconnect exactly the valid binding. Keep the original data driver.
        name, level = STUCK[fault]
        pattern = rf"^    let {name} = [^\n]+$"
        mutant, count = re.subn(pattern, f"    let {name}: bit = {level}", text, flags=re.M)
        require(count == 1, (fault, count))
        return mutant
    old, new = EDITS[fault]
    require(text.count(old) == 1, (fault, old))
    return text.replace(old, new)


def verify_structure(cmd, text, variant, library):
    ir = json.loads(subprocess.check_output([*cmd, "--emit", "ir"], timeout=15))
    defs = ir.get("definitions", {"Task": ir})
    top = defs["Task"]
    for unit in defs.values():
        require(not unit.get("domains") and not unit.get("latch"), unit["module"])
    if variant == "explicit":
        require(text == BASE.read_text() and not top.get("instances"), "changed explicit source")
        return

    # Only one block can change. Both data and valid must be direct references
    # to ports of the same instance. The consumers outside the block are fixed.
    original = BASE.read_text()
    prefix = "import std.coding as C\n\n" + original.split(f"// {variant} begin\n")[0]
    ending = f"    // {variant} end\n"
    require(text.startswith(prefix + f"// {variant} begin\n")
            and text.endswith(ending + original.split(ending)[1]), "outside permitted block")
    if variant == "select":
        name, params = "XMux", dict(N=6, W=6)
        inputs, outputs = dict(words="sheet", index="glyph"), dict(pattern="data_out", glyph_ok="valid")
    else:
        name, params = "XOneHotDecode", dict(N=5)
        inputs, outputs = dict(index="column"), dict(cells="one_hot", cell_ok="valid")
    (instance, call), = top["instances"].items()
    child = defs[call["definition"]]
    require(child["module"] == "std$coding$$" + name and child["parameters"] == params
            and Path(child["source"]).resolve() == library.resolve().with_name(name + ".xdl"),
            (child["module"], child["parameters"], child["source"]))

    def ref(i):
        node = top["nodes"][i]
        require(node["op"] == "ref", node)
        return node["signal"]

    require({pin: ref(i) for pin, i in call["inputs"].items()} == inputs, call)
    for wire, pin in outputs.items():
        driver = ref(top["signals"][wire]["bind"])
        require(driver == f"{instance}.{pin}" == call["outputs"][pin], (wire, driver))


def replay(cmd, inputs, expected, engine, events):
    mode = ["--events", "-", "--known-bits"] if events else ["--sim", "-", "--engine", engine]
    data = "".join(json.dumps(dict(inputs=row)) + "\n" for row in inputs)
    lines = subprocess.check_output([*cmd, *mode], input=data, text=True, timeout=30).splitlines()
    key = "event" if events else "sample"
    summary = dict(engine=engine, status="ok", checked=0)
    summary[key + "s"] = len(inputs)
    require(json.loads(lines.pop()) == summary, (key, "bad summary"))
    for i, (line, ref) in enumerate(zip(lines, expected, strict=True), 1):
        actual = json.loads(line)
        want = {key: i, "after": ref}
        if not events:
            want["before"] = None
        require(actual == want and type(actual[key]) is int, (engine, key, i, inputs[i - 1], ref, actual))
        for value in actual["after"].values():
            require(all(type(n) is int for n in value.values()) if events else type(value) is int,
                    ("non-integer output", i, value))


def software(compiler, orc, path, libs, rows, answers):
    events, inputs, known = [], [], []
    for row, answer in zip(rows, answers, strict=True):
        bits = "".join(row[p] for p in INPUTS)
        events.append(dict(clk=0, rst=0, payload=int(bits.replace("X", "0"), 2),
                           mask=int("".join("1" if x == "X" else "0" for x in bits), 2)))
        if "X" not in bits:
            inputs.append({pin: int(value, 2) for pin, value in row.items()})
            known.append({pin: val["value"] for pin, val in answer.items()})
    replay([compiler, PROBE, "--lib", path, *libs], events, answers, "interpreter", True)
    replay([compiler, path, *libs], inputs, known, "interpreter", False)
    if orc:
        replay([orc, path, *libs], inputs, known, "orc", False)


def first_difference(rows, good, bad, unknown):
    for i, (row, a, b) in enumerate(zip(rows, good, bad, strict=True), 1):
        if ("X" in "".join(row.values())) == unknown:
            for pin in OUTPUTS:
                if a[pin] != b[pin]:
                    return i, pin, a[pin], b[pin]
    raise ValueError("fault not observable")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", default="target/release/xdl")
    parser.add_argument("--orc")
    parser.add_argument("--variant", choices=["explicit", "select", "decode"], default="explicit")
    parser.add_argument("--source", type=Path, default=BASE)
    parser.add_argument("--library", type=Path, help="explicit path to std/coding.xdl")
    args = parser.parse_args()
    require((args.variant == "explicit") == (args.library is None), "wrong binding")
    libs = ["--library", f"std.coding={args.library}"] if args.library else []
    text = args.source.read_text()
    verify_structure([args.compiler, args.source, *libs], text, args.variant, args.library)
    rows = list(vectors())
    require(len(rows) == len({tuple(v.values()) for v in rows}) == 3645, "stimulus count")
    require(sum("X" not in "".join(v.values()) for v in rows) == 256, "known count")
    good = [oracle(row) for row in rows]
    software(args.compiler, args.orc, args.source, libs, rows, good)
    print(f"{len(rows)} events agree, ORC {'checked on known inputs' if args.orc else 'not run'}")
    with TemporaryDirectory() as folder:
        path = Path(folder) / BASE.name
        for fault in FAULTS:
            bad = [oracle(row, fault) for row in rows]
            if fault in STUCK:
                changed = {pin for a, b in zip(good, bad, strict=True) for pin in OUTPUTS
                           if a[pin] != b[pin]}
                diagnostic = "need_glyph" if fault.startswith("glyph") else "need_cell"
                require(changed == {"store_en", diagnostic}, (fault, changed))
            first = [first_difference(rows, good, bad, unknown) for unknown in (False, True)]
            path.write_text(inject(text, fault))
            software(args.compiler, args.orc, path, libs, rows, bad)
            print(fault, *first)
        path.write_text(text)
        software(args.compiler, args.orc, path, libs, rows, good)
        print("restored")


if __name__ == "__main__":
    main()
