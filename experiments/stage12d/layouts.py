"""Word-to-lanes and lanes-to-word are checked independently of the contract file."""
import json
from pathlib import Path
import subprocess
import sys

HERE = Path("experiments/stage12d")
TOOL = [sys.executable, "-m", "xumi_tools.wiring"]
# Independent, low lane first. Absolute offsets and masks are not read from the contract.
WORDS = {
    "Pixel": ("video", dict(strength=8, x=3, y=3, last=1)),
    "Patch": ("video", dict.fromkeys("nw n ne w center e sw s se".split(), 8)),
    "Address": ("mcu", dict(offset=4, slot=28)),
    "Data": ("mcu", dict.fromkeys("lane0 lane1 lane2 lane3".split(), 8)),
}


def run(command, *, status=0, **kwargs):
    result = subprocess.run(command, text=True, capture_output=True, **kwargs)
    if result.returncode != status or (status and not result.stderr):
        raise ValueError(f"{command} expected exit {status}, got {result.returncode}: {result.stderr}")
    return result


def vectors(fields):
    width = sum(fields.values())
    # Never set the read input to the same one-hot bit as the pack inputs.
    for index in range(width + 2):
        if index < width:
            raw, word = 1 << index, 1 << ((index + 1) % width)
        elif index == width:
            raw, word = (1 << width) - 1, 0
        else:
            raw, word = 0, (1 << width) - 1
        expected, inputs = dict(packed_word=word), dict(raw_word=raw)
        offset = 0
        for pin, bits in fields.items():
            inputs["value_" + pin] = word % (1 << bits)
            expected["read_" + pin] = raw % (1 << bits)
            expected["mask_" + pin] = ((1 << bits) - 1) << offset
            raw >>= bits
            word >>= bits
            offset += bits
        yield dict(inputs=inputs, expect=expected)


def audit(module, fields):
    if module["cells"]:
        raise ValueError(f"unexpected cell(s) {module['cells'].keys()}")
    ports = module["ports"]
    actual = {name: (pin["direction"], pin["bits"]) for name, pin in ports.items()}
    width = sum(fields.values())
    raw = ports["raw_word"]["bits"]
    packed = []
    want = dict(raw_word=("input", raw), packed_word=("output", packed))
    for pin, bits in fields.items():
        source = ports["value_" + pin]["bits"]
        if len(source) != bits:
            raise ValueError(f"wrong width {pin}")
        offset = len(packed)
        packed.extend(source)
        want["value_" + pin] = ("input", source)
        want["read_" + pin] = ("output", raw[offset:offset+bits])
        mask = ["1" if offset <= i < offset + bits else "0" for i in range(width)]
        want["mask_" + pin] = ("output", mask)
    if (actual != want or len(raw) != width or len(set(raw + packed)) != 2 * width
            or not all(type(bit) is int for bit in raw + packed)):
        raise ValueError(f"synthesized connections differ, expected {want}, got {actual}")


def synthesize(work, compiler, name, fields):
    top = "Layout_" + name
    reads = dict(sv="read_verilog -sv", v="read_verilog", rtlil="read_rtlil", gates="read_rtlil")
    for fmt, read in reads.items():
        run([compiler, name + ".xum", "--emit", fmt, "-o", "dut." + fmt], cwd=work)
        run(["yosys", "-q", "-p", f"{read} dut.{fmt}; hierarchy -check -top {top}; "
             f"synth -top {top} -flatten -noabc; check -assert; write_json synth.json"], cwd=work)
        audit(json.loads((work / "synth.json").read_text())["modules"][top], fields)
    return list(reads)


def exercise(work, compiler, hardware):
    result = {}
    for name, (group, fields) in WORDS.items():
        path = work / (name + ".xum")
        text = run([*TOOL, "layout", HERE / (group + ".json"), name]).stdout
        for index in range(len(fields)):
            if f"#/layouts/{name}/fields/{index}" not in text:
                raise ValueError(f"missing origin {name} field {index}")
        path.write_text(text)
        rows = list(vectors(fields))
        data = "".join(json.dumps(row) + "\n" for row in rows)
        lines = run([compiler, path, "--sim", "-"], input=data).stdout.splitlines()
        count = len(rows)
        if (len(lines) != count + 1 or json.loads(lines[-1]) !=
                dict(status="ok", samples=count, checked=count, engine="interpreter")):
            raise ValueError(f"{path}: incomplete simulation")
        result[name] = dict(bits=sum(fields.values()), checked=count,
                            synthesized=synthesize(work, compiler, name, fields) if hardware else None)
    return result
