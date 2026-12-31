"""Compare the original recorder with the same design using typed FIFO words."""
import argparse
import json
import os
from pathlib import Path
import subprocess

from ..stage94.check import run, simulate
from .__main__ import exercise
from .bench import ROOT
from .framed import reorder

TYPED = ROOT / "xumi" / "typed"


def wrong_payload(work, compiler):
    source = (TYPED / "Trial.xum").read_text()
    item, = (line for line in source.splitlines() if "struct Item " in line)
    old = "send link(occupied, stage)"
    other = "Other(data = stage.data, tag = stage.tag, error = stage.error, last = stage.last)"
    result = {}
    for name, payload, message in (
        ("raw", "pack(stage)", "expected Item instead of a raw value"),
        ("alias", other, "expected Item with matching layout, got Other"),
    ):
        path = work / (name + ".xum")
        code = source.replace(old, f"send link(occupied, {payload})")
        if name == "alias":
            code = code.replace(item, item + "\n" + item.replace("Item", "Other"))
        path.write_text(code)
        out = path.with_suffix(".sv")
        proc = subprocess.run([compiler, path, "--emit", "sv", "-o", out], text=True,
                              capture_output=True, timeout=90)
        line = next(i for i, text in enumerate(code.splitlines(), 1) if "send link" in text)
        if (proc.returncode != 1 or f":{line}:" not in proc.stderr
                or "E_TYPE: " + message not in proc.stderr or out.exists()):
            raise ValueError((path, proc.returncode, proc.stderr))
        result[name] = message
    return result


def check_layout(work, compiler, src, swapped):
    contract = TYPED / "link.json"
    layout = json.loads(contract.read_text())["banks"][0]["word"]["layout"]
    proc = subprocess.run([compiler, "memory", src, "--check", contract],
                          cwd=work, capture_output=True, text=True, timeout=90)
    result = json.loads(proc.stdout)
    if result["checked"] != 1 or result["missing"] or result["uncovered"]:
        raise ValueError(result)
    if swapped:
        # The visible pins do not change, but a trace reader using old bit numbers must fail.
        layout["fields"][2]["name"], layout["fields"][3]["name"] = "last", "error"
        diff, = result["differences"]
        if (proc.returncode != 2 or result["status"] != "mismatch"
                or diff["path"] != "Trial.link$slots" or diff["field"] != "word"
                or diff["actual"] != {"type": "Item", "layout": layout}):
            raise ValueError(result)
    elif proc.returncode or result["status"] != "matched" or result["differences"]:
        raise ValueError(result)
    ir = json.loads(run(work, compiler, src, "--emit", "ir"))
    registers = ("a", "b", "stage", "front", "rear")
    for name in (*registers, "link$head", "link$data"):
        signal = ir["signals"][name]
        if signal["layout"] != layout:
            raise ValueError(signal)
        if name in registers:
            reset = ir["nodes"][signal["reset_value"]]
            if (signal["role"], reset["op"], reset["value"]) != ("register", "const", 0):
                raise ValueError((signal, reset))
    return result["status"]


def other_outputs(work, compiler, src, steps):
    for fmt in ("v", "rtlil", "gates"):
        design = src.stem + "-" + fmt
        if fmt == "v":
            run(work, compiler, src, "--emit", "v", "-o", design + ".v")
        else:
            run(work, compiler, src, "--emit", fmt, "-o", design + ".il")
            run(work, "yosys", "-qp",
                f"read_rtlil {design}.il; hierarchy -check -top Trial; "
                f"check -assert; write_verilog -noattr {design}.v")
        run(work, "iverilog", "-g2005", "-s", "Trial", "-tnull", design + ".v")
        simulate(work, design + ".v", "Trial", steps)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--compiler", type=Path, required=True)
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    os.environ["XUMI136"] = str(compiler)
    output = args.out.resolve()
    output.mkdir(parents=True)
    report = {}
    for version in ("after", "typed"):
        work = output / version
        work.mkdir()
        faults = wrong_payload(work, compiler) if version == "typed" else {}
        result = exercise(work, "xumi", version)
        steps = result["device"]["bitstream_steps"]
        result["reordered"] = reorder(work, version, steps)
        if version == "typed":
            result["payload_faults"] = faults
            for swapped, src in ((True, work / "reordered.xum"), (False, TYPED / "Trial.xum")):
                result[src.stem + "_layout"] = check_layout(work, compiler, src, swapped)
                other_outputs(work, compiler, src, steps)
        report[version] = result
        print(version, result["synthesis"], result["reordered"], flush=True)
    (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
