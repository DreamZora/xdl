"""Cross-check a trusted trial kit against two engines and eight hardware runs."""
import argparse
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ..stage18.source import revision
from .kit import check_linkage, unique, unpack
from .probes import confirm

HERE = Path(__file__).resolve().parent
TOP = "examples/word_view/ProductView.xdl"
FLAGS = (TOP, "--library", "std.words=stdlib/std/words.xdl")
COUNT = 65536


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def expected(a, b, signed, offset, patch):
    def operand(x):
        return x - 16 if signed and x >= 8 else x

    scaled = operand(a) * operand(b) // 2 % 256
    if offset > 5:
        return dict(valid=0, old_field=0, updated=scaled)
    weight = 2**offset
    old = scaled // weight % 8
    return dict(valid=1, old_field=old, updated=scaled + (patch-old)*weight)


def vectors(root):
    inputs = product(range(16), range(16), range(2), range(16), range(8))
    with (root/"rows").open("w") as rows, (root/"expected.hex").open("w") as words:
        for a, b, mode, offset, patch in inputs:
            want = expected(a, b, mode, offset, patch)
            ins = dict(a=a, b=b, signed_mode=mode, offset=offset, patch=patch)
            print(json.dumps(dict(inputs=ins, expect=want), separators=(",", ":")), file=rows)
            word = (want["valid"] << 11) | (want["old_field"] << 8) | want["updated"]
            print(f"{word:03x}", file=words)

def validate(root, kit, compiler, jit, *, ref="HEAD", receipt=None):
    data = kit.read_bytes()
    meta = unpack(root, data, revision(ref), receipt)
    binaries = {"default": compiler, "orc": jit, "static": root/"xdl"}
    hashes = {name: digest(path) for name, path in binaries.items()}
    check_linkage(binaries)
    probes = confirm(root, meta, binaries)
    sources = [p for p in meta["sha256"] if p.startswith(("stdlib/std/", "stdlib/trial/"))]
    vectors(root)

    def xdl(name, *args):
        return subprocess.check_output([binaries[name], *FLAGS, *args], cwd=root,
                                       env={} if name == "static" else None, timeout=90)

    summaries = {}
    for i, name in enumerate(binaries):
        engine = "orc" if name == "orc" else "interpreter"
        lines = xdl(name, "--sim", "rows", "--engine", engine,
                    "--batch-size", ("1", "7", "256")[i]).splitlines()
        summary = json.loads(lines.pop())
        require(summary == dict(samples=COUNT, checked=COUNT, engine=engine, status="ok"), summary)
        require(len(lines) == COUNT, name)
        with (root/"rows").open() as source:
            for index, (line, row) in enumerate(zip(lines, source, strict=True), 1):
                expected_row = dict(sample=index, before=None, after=json.loads(row)["expect"])
                require(json.loads(line) == expected_row, (name, index))
        summaries[name] = summary
    artifacts, hardware = {}, {}
    for fmt in ("ir", "netmap", "sv", "v", "rtlil", "gates"):
        source = xdl("default", "--emit", fmt)
        for name in ("orc", "static"):
            require(source == xdl(name, "--emit", fmt), (name, fmt))
        artifacts[fmt] = sha256(source).hexdigest()
        if fmt in ("ir", "netmap"):
            continue
        direct = fmt in ("rtlil", "gates")
        (root/"design").write_bytes(source)
        reader = "read_rtlil" if direct else "read_verilog -sv" if fmt == "sv" else "read_verilog"
        for stage in ("raw", "synth"):
            path = "design"
            if direct or stage == "synth":
                synth = "synth -top ProductView -flatten -noabc; " if stage == "synth" else ""
                cmd = f"{reader} design; {synth}write_verilog -noattr out.v"
                subprocess.run(["yosys", "-q", "-p", cmd], cwd=root, check=True, timeout=60)
                path = "out.v"
            subprocess.run(["iverilog", "-g2012", "-s", "tb", "-o", "dut", path, HERE/"view.sv"],
                           cwd=root, check=True, timeout=30)
            output = subprocess.check_output(["vvp", "dut"], cwd=root, timeout=90)
            require(output == b"checked 65536\n", (fmt, stage, output[:80]))
            hardware[f"{fmt}/{stage}"] = COUNT

    require(hashes == {name: digest(path) for name, path in binaries.items()}, "program changed during run")
    return dict(kit=sha256(data).hexdigest(), commit=meta["commit"], library_files=len(sources),
                probes=probes, manifest=meta,
                binaries=hashes,
                inputs=digest(root/"rows"), expected=digest(root/"expected.hex"),
                bench=digest(HERE/"view.sv"), sources=digest(root/TOP),
                artifacts=artifacts, hardware=hardware, summaries=summaries)

def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for field in ("kit", "compiler", "jit"):
        cli.add_argument("--" + field, type=Path, required=True)
    cli.add_argument("--revision", default="HEAD", help="trusted Git commit, independent of kit")
    cli.add_argument("--receipt", type=Path, help="trusted stage18 stdout, else rebuild static kit")
    cli.add_argument("--json", type=Path, help="save all checks, including build identities")
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    with TemporaryDirectory() as work:
        receipt = json.loads(args.receipt.read_bytes(), object_pairs_hook=unique) if args.receipt else None
        report = validate(Path(work), args.kit.resolve(), args.compiler.resolve(), args.jit.resolve(),
                          ref=args.revision, receipt=receipt)
    output = json.dumps(report, indent=2, sort_keys=True)
    if args.compare:
        previous = json.loads((HERE/"view.json").read_bytes())
        for key in ("kit", "commit", "binaries", "library_files"):
            if previous[key] != report[key]:
                print("different build", key, report[key])
            del previous[key]
        require({k: report[k] for k in previous} == previous, "changed artifact, input or validation result")
        print("verified")
    else:
        print(output)
    if args.json:
        args.json.write_text(output + "\n")


if __name__ == "__main__":
    main()
