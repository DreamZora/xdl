"""Cross-check a trusted trial kit against two engines and eight hardware runs."""
import argparse
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import subprocess
import tarfile
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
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

def validate(root, kit, compiler, jit):
    with tarfile.open(kit) as archive:
        archive.extractall(root, filter="data")
    meta = json.loads((root/"manifest.json").read_bytes())
    for path, checksum in meta["sha256"].items():
        require(digest(root/path) == checksum, path)
    sources = {str(p.relative_to(ROOT)) for folder in ("stdlib/std", "stdlib/trial")
               for p in (ROOT/folder).glob("*.xdl")}
    require(len(sources) == 63, "unexpected library inventory")
    for path in sources | {TOP}:
        require(digest(root/path) == digest(ROOT/path), path)
    legacy = ["local-types", "word-ops", "full-product"]
    if meta["features"] == legacy + ["native"]:
        extras = {str(p.relative_to(ROOT)) for folder in ("stdlib/native", "examples/native")
                  for p in (ROOT/folder).iterdir() if p.suffix in (".xdl", ".jsonl")}
        require(len(extras) == 7, "alternate library and examples")
        for path in extras:
            require(digest(root/path) == meta["sha256"][path] == digest(ROOT/path), path)
        block = "examples/native/BlockFold.xdl"
        for fmt in ("signature", "ir", "netmap", "sv", "v", "rtlil", "gates"):
            cmd = [block, "--emit", fmt]
            outputs = [subprocess.check_output([exe, *cmd], cwd=root, timeout=20)
                       for exe in (compiler, jit, root/"xdl")]
            require(len(set(outputs)) == 1, (block, fmt))
    else:
        require(meta["features"] == legacy and "examples/native/BlockFold.xdl" not in meta["sha256"],
                "kit features")
    vectors(root)
    binaries = {"default": compiler, "orc": jit, "static": root/"xdl"}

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

    return dict(kit=digest(kit), commit=meta["commit"], library_files=len(sources),
                binaries={name: digest(path) for name, path in binaries.items()},
                inputs=digest(root/"rows"), expected=digest(root/"expected.hex"),
                bench=digest(HERE/"view.sv"), sources=digest(root/TOP),
                artifacts=artifacts, hardware=hardware, summaries=summaries)

def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for field in ("kit", "compiler", "jit"):
        cli.add_argument("--" + field, type=Path, required=True)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    with TemporaryDirectory() as work:
        report = validate(Path(work), args.kit.resolve(), args.compiler.resolve(), args.jit.resolve())
    if args.compare:
        previous = json.loads((HERE/"view.json").read_bytes())
        for key in ("kit", "commit", "binaries"):
            if previous[key] != report[key]:
                print("different build", key, report[key])
            del previous[key], report[key]
        require(report == previous, "changed artifact, input or validation result")
        print("verified")
    else:
        print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
