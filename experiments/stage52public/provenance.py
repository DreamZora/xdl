"""Read the paired source identities back from the actual four emitted files."""
from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..baselines.runner import FORMATS
from ..rtl_map.audit import require, token
from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest
from . import HERE, TOPS
from .runner import matrix, prepare


def inspect(work, cmd, case, variant, evidence):
    def emit(fmt):
        return success(invoke(work, cmd, "--emit", fmt)).encode()

    mapping = emit("netmap")
    require(sha256(mapping).hexdigest() == evidence["netmap"], "wrong mapping")
    meta = json.loads(mapping)
    files = {}
    for fmt in FORMATS:
        hardware = emit(fmt)
        require(sha256(hardware).hexdigest() == evidence["hardware"][fmt]["sha256"], "output drift")
        files[fmt] = hardware.splitlines()
    sig = json.loads(emit("signature"))
    ir = json.loads(emit("ir"))
    top = meta["definitions"][case.name]
    pins = top.get("interface_pins", {})
    require(sig.get("interface_pins", {}) == ir.get("interface_pins", {}) == pins, "interface drift")
    if case.name in TOPS:
        require(set(pins) == (set(case.inputs) | set(case.outputs))-{"clk", "rst"}, "missing pin")
    count = Counter()
    for unit in meta["definitions"].values():
        src = (work/unit["source"]).read_bytes().splitlines()
        for name, record in unit["signals"].items():
            at = record["source"]
            original = token(src, at).decode()
            if name in pins:
                pin = pins[name]
                end, field = name.split("_")
                role = "sink" if end == "src" else "source"
                require(pin["path"] == end+"."+field and pin["role"] == role, "pin endpoint")
                require(token(src, pin["type_at"]).decode() == pin["kind"], "interface name")
                require(token(src, pin["field_at"]).decode() == field, "field location")
                require(original == end, "endpoint location")
                count["pins"] += 1
            elif name.startswith("xumi$fn$"):
                fn = name.split("$")[2]
                if name.endswith("$$result"):
                    require(original == fn, "function call")
                    bind = record["drivers"]["bind"]["source"]
                    require("fn "+fn+"(" in src[bind["line"]-1].decode(), "return location")
                    count["calls"] += 1
                else:
                    require(original == name.split("$")[-1], "function argument")
            else:
                require(original == name.split(".")[0].split("$gen$")[0], (name, original))
                if "$gen$" in name:
                    count["generated"] += 1
            for fmt in FORMATS:
                loc = record[fmt]
                actual = loc["name"]
                require(actual.strip().lstrip("\\") == name.replace(".", "$"), (name, actual))
                line = files[fmt][loc["line"]-1].decode()
                if fmt in ("sv", "v"):
                    require(token(files[fmt], loc).decode() == actual, (fmt, name))
                    require(f'xumi:{at["line"]}:{at["column"]}' in line, (name, line))
                else:
                    require(line.split()[-1] == "\\"+actual, (fmt, name, line))
            count["signals"] += 1
    n = case.params.get("N")
    if case.name == "PatchRange":
        require(count["calls"] == (n-1)*2 and count["generated"] == n*3, count)
    if case.name == "ClaimSet":
        if variant == "native":
            require(count["calls"] == n-1 and count["generated"] == n*2, count)
        else:
            require(count["calls"] == 1 and count["generated"] == 0, count)
    if case.name == "CountTop":
        for i in range(8):
            site = f"CountTop.unit.chunk$gen${i}"
            require(meta["paths"][site] == "std$coding$$XCount8", site)
    return dict(count)


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("--compiler", type=Path, required=True)
    p.add_argument("--json", type=Path)
    p.add_argument("--compare", action="store_true")
    args = p.parse_args()
    exe = args.compiler.resolve(strict=True)
    prior = json.loads((HERE/"results.json").read_bytes())
    records = {}
    before = digest(exe)
    for key, (case, variant, _, change) in matrix(False):
        if not variant.startswith("native") or change:
            continue
        with TemporaryDirectory(prefix="xumi52-origin-") as tmp:
            work = Path(tmp)
            cmd, _ = prepare(work, exe, case, variant, None)
            records[key] = inspect(work, cmd, case, variant, prior["rows"][key])
    require(before == digest(exe), "compiler changed")
    print(len(records), sum((Counter(x) for x in records.values()), Counter()))
    if args.json:
        args.json.write_text(json.dumps(records, sort_keys=True, indent=2)+"\n")
    if args.compare:
        require(records == json.loads((HERE/"provenance.json").read_bytes()), "inventory changed")


if __name__ == "__main__":
    main()
