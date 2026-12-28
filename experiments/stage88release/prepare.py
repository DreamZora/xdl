"""Create three reusable workloads and compare every output and complete CLI reply."""
import argparse
from contextlib import contextmanager
import gzip
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ..stage74 import digest
from ..stage74.report import require
from ..stage74systems import _materialize
from ..stage83edge.__main__ import collect as difference, review
from ..stage83perf import reference, variants
from ..stage88map import SYSTEMS, edges
from ..stage88map.limits import transplant
from ..stage88stream.ram import check_ram
from . import OUTPUTS, flags
from .build import binary, identity


def save(path, item):
    with path.open("xb") as f:
        f.write(gzip.compress(json.dumps(item, sort_keys=True).encode(), mtime=0))


def stamp(path):
    return dict(bytes=path.stat().st_size, sha256=digest(path))


def confirm(folder, data):
    for group in ("inputs", "files"):
        for filename, info in data[group].items():
            require(stamp(folder / filename) == info, filename)


def run(folder, args):
    p = subprocess.run(args, cwd=folder, capture_output=True, timeout=60)
    return [p.returncode, p.stdout.decode(), p.stderr.decode()]


@contextmanager
def truncate(path):
    with path.open("r+b") as f:
        f.seek(-1, 2)
        length = f.tell()
        last = f.read(1)
        f.truncate(length)
    try:
        yield
    finally:
        with path.open("ab") as f:
            f.write(last)


def inputs(name, folder, programs):
    folder.mkdir()
    args, _ = _materialize(name, folder)
    files = {}
    sources = {p: p.read_bytes() for p in folder.glob("*.xdl")}
    original = {p.name: stamp(p) for p in (*sources, *folder.glob("*.hex"))}

    def emit(fmt, filename):
        path = folder / filename
        for exe in programs:
            path.unlink(missing_ok=True)
            result = run(folder, [exe, *args, "--emit", fmt, "-o", filename])
            require(result == [0, "", ""], result)
            info = stamp(path)
            require(info["bytes"] and files.setdefault(filename, info) == info, filename)

    for fmt in (*OUTPUTS["netmap"], *OUTPUTS):
        emit(fmt, fmt)
    if name in reference()["cases"]:
        frozen = reference()["cases"][name]["artifacts"]
        require(all(files[k] == v for k, v in frozen.items()), "prior artifact changed")
    try:
        for path, data in sources.items():
            path.write_bytes(b"\n" + data)
        emit("netmap", "older")
    finally:
        for path, data in sources.items():
            path.write_bytes(data)

    for mapping in ("map", "netmap"):
        raw = (folder / mapping).read_bytes()
        newer = next(variants(raw))[1]
        require(len(raw) == len(newer) and raw != newer, "same-length reordering")
        for suffix, data in (("new", newer), ("duplicate", raw[:-2] + b',"format":"unknown"}\n'),
                             ("depth", raw[:-2] + b',"x":' + b"["*128 + b"0" + b"]"*128 + b"}\n")):
            path = folder / (mapping + "." + suffix)
            path.write_bytes(data)
            files[path.name] = stamp(path)
        fresh = json.loads(raw)
        require(fresh["top"] == SYSTEMS[name] and set(fresh["outputs"]) == set(OUTPUTS[mapping]),
                "wrong design or format")
        for fmt, row in fresh["outputs"].items():
            require(row["sha256"] == files[fmt]["sha256"], fmt)
    coverage = transplant(fresh, json.loads((folder / "older").read_bytes()))
    tables = folder / "tables"
    tables.write_text(json.dumps(fresh, ensure_ascii=False, indent=2) + "\n")
    files[tables.name] = stamp(tables)
    return dict(args=args, files=files, inputs=original, coverage=coverage, replies={})


def check_system(name, folder, programs):
    data = inputs(name, folder, programs)
    for mapping, formats in OUTPUTS.items():
        replies = data["replies"][mapping] = {}

        def verify(mode, expected=None):
            for program in programs:
                cmd = [program, *data["args"], *flags(mapping, mode)]
                answer = run(folder, cmd)
                code, out, err = answer
                if expected:
                    require(code == 1 and not out and expected in err, (mode, answer))
                else:
                    success = dict(top=SYSTEMS[name], verified=["map", *sorted(formats)], ok=True)
                    require(code == 0 and not err and json.loads(out) == success, (mode, answer))
                require(replies.setdefault(mode, answer) == answer, (name, mapping, mode))
            return answer

        ok = verify("verify")
        require(verify("reordered") == ok, "reordered reply")
        verify("duplicate", "duplicate key")
        verify("depth", "recursion limit")
        if mapping == "netmap":
            verify("older", "E_STALE_MAP: RTL map mismatch in sources")
            tables = verify("tables", "E_STALE_MAP: RTL map mismatch in definitions")
        for fmt in formats:
            with truncate(folder / fmt):
                verify("broken-" + fmt, f"E_STALE_RTL: {fmt} expected 0x0a, found EOF")
                if fmt == "gates":
                    require(verify("both", "E_STALE_MAP") == tables, "first error changed")
        require(verify("restored") == ok, "recovery")
        confirm(folder, data)
    return data


def prepare(root):
    programs = [binary(root, k) for k in "AB"]
    receipt = identity(root)
    require(receipt == json.loads((root / "build.json").read_bytes()), "changed binaries")
    folder = root / "systems"
    folder.mkdir()
    with TemporaryDirectory() as tmp:
        controls = difference(*programs, Path(tmp))
        review(controls)
    data = dict(build=receipt, edges=controls, pair=edges.check(programs), ram=check_ram(programs),
                systems={})
    print("CLI controls passed", flush=True)
    for name in SYSTEMS:
        data["systems"][name] = check_system(name, folder / name, programs)
        print(name, "controls passed", flush=True)
    require(identity(root) == receipt, "changed programs")
    save(root / "controls.json.gz", data)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    prepare(cli.parse_args().root.resolve())
