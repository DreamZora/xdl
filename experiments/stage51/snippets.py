"""Exercise the actual Align and Gain listings in docs/syntax.md."""
import argparse
from itertools import product
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

MANUAL = Path(__file__).resolve().parents[2] / "docs/syntax.md"


def listing(name):
    blocks = re.findall(r"^```xumi\n(.*?)^```$", MANUAL.read_text(encoding="utf-8"), re.M | re.S)
    matches = [block for block in blocks if re.match(rf"module {name}\b", block)]
    if len(matches) != 1:
        raise ValueError(f"expected a single module {name} in {MANUAL}")
    return matches[0]


def vectors(name):
    if name == "Align":
        for data, distance, enable in product(range(256), range(16), range(2)):
            signed = data if data < 128 else data - 256
            value = signed // (2 ** distance) if enable else 0
            yield dict(data=data, distance=distance, enable=enable), dict(aligned=value % 256)
    elif name == "Gain":
        for sample in range(4096):
            signed = sample if sample < 2048 else sample - 4096
            yield dict(sample=sample), dict(product=(-101 * signed) % (2 ** 20))
    else:
        raise ValueError(name)


def check(root, name, compiler, engine, batch):
    module = root / f"{name}.xum"
    module.write_text(listing(name), encoding="utf-8")
    rows = root / "rows.jsonl"
    with rows.open("w", encoding="utf-8") as stream:
        for inputs, expected in vectors(name):
            print(json.dumps(dict(inputs=inputs, expect=expected)), file=stream)
    command = [compiler, module, "--sim", rows, "--engine", engine, "--batch-size", str(batch)]
    result = subprocess.check_output(command, timeout=60).splitlines()
    summary = json.loads(result.pop())
    count = {"Align": 8192, "Gain": 4096}[name]
    if summary != dict(checked=count, samples=count, engine=engine, status="ok"):
        raise ValueError((name, engine, summary))
    for index, (line, (inputs, expected)) in enumerate(zip(result, vectors(name), strict=True), 1):
        if json.loads(line) != dict(before=None, after=expected, sample=index):
            raise ValueError((name, engine, inputs, expected, line))
    # Change only the copy under the temporary directory. A parse failure is
    # not a successful detection of an arithmetic fault.
    op, wrong, first = {"Align": ("sar", "shr", 4100), "Gain": ("smul", "umul", 2)}[name]
    fault, changes = re.subn(rf"\b{op}(?=\s*\()", wrong, listing(name))
    if changes != 1:
        raise ValueError((name, op, changes))
    module.write_text(fault, encoding="utf-8")
    bad = subprocess.run(command, timeout=60, capture_output=True, text=True)
    if bad.returncode != 1 or f"E_MISMATCH: sample {first} phase=after " not in bad.stderr:
        raise ValueError((name, engine, "unexpected fault result", bad.returncode, bad.stderr))
    print(name, engine, count, "passed, fault detected at sample", first)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--jit", type=Path)
    args = cli.parse_args()
    with TemporaryDirectory() as directory:
        for name in ("Align", "Gain"):
            check(Path(directory), name, args.compiler.resolve(), "interpreter", 17)
            if args.jit:
                check(Path(directory), name, args.jit.resolve(), "orc", 128)


if __name__ == "__main__":
    main()
