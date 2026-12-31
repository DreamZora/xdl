"""Pass a typed input through both V2 forms without changing the physical word."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage33b.__main__ import run
from ..stage36a.oracle import require
from ..stage64ram.__main__ import host
from ..stage66route import PACKAGE
from ..stage101.devices.memory import load
from .__main__ import HERE, IMAGE, ROOT, TOP, route
from .oracle import rows


def check(compiler, work):
    extension = host(work, PACKAGE, compiler)
    raw = (HERE/"after/try1.xum").read_text()
    typed = raw.replace("sample: uint", "sample: sint").replace("slot, sample,", "slot, as_uint(sample),")
    child = work/"forward.xum"
    child.write_text("module forward(in arg: uint[16], out value: uint[16]) {\n    drive value = arg\n}\n")
    nested = typed.replace("        write entries",
                           "        inst pass = forward(arg = as_uint(sample))\n        write entries")
    nested = nested.replace("slot, as_uint(sample),", "slot, pass.value,")
    vectors = work/"rows.jsonl"
    inputs = rows()
    vectors.write_text("".join(json.dumps(v)+"\n" for v in inputs))
    for kind, text, libs in (("ir", typed, []), ("project", nested, ["--lib", child])):
        src = work/(kind+".xum")
        src.write_text(text)
        cmd = [compiler, src, *libs, "--image", IMAGE]
        ir = json.loads(run(ROOT, *cmd, "--emit", "ir"))
        require(ir["format"] == f"xumi-{kind}-v2", "signed format")
        if libs:
            require(ir["definitions"]["forward"]["format"] == "xumi-ir-v1", "expected unsigned leaf")
            ir = ir["definitions"][TOP]
        require(ir["signals"]["sample"]["type"] == "sint[16]", "lost signed input")
        result = json.loads(run(ROOT, *cmd, "--sim", vectors).splitlines()[-1])
        require(result["status"] == "ok" and result["checked"] == len(inputs), result)
        route(extension, compiler, [src, *libs], work/kind)
        record = load(work/kind/"coverage.json")
        require(record["spec"]["ports"]["sample"] == dict(direction="input", width=16),
                "changed pin width")
        print(kind, result["checked"], record["status"], record["fmax"])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    args = cli.parse_args()
    with TemporaryDirectory() as temp:
        check(args.compiler.resolve(strict=True), Path(temp))
