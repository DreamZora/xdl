"""Run each static program against its own library and replay the original installation."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from . import POINTS, RELEASE, digest, encode, read, require, review, samples, vectors
from ..legacy_patch import release_tree


def call(*args, error=None, stdin=None, cwd=None):
    p = subprocess.run(args, capture_output=True, input=stdin, timeout=60, cwd=cwd)
    if error:
        require(p.returncode == 1 and error in p.stderr.decode() and not p.stdout, str(p))
        return error
    require(p.returncode == 0, str(p))
    return p.stdout


def identity(kit, version):
    path = kit / "release.json"
    require(digest(path.read_bytes()) == RELEASE[version], "wrong release")
    meta = read(path)
    require(call(kit / "xdl", "--version").decode().strip() == "xdl " + version, "compiler version")
    paths = {str(p.relative_to(kit)) for p in (kit / "stdlib").rglob("*") if p.is_file()}
    require(paths == {p for p in meta["sha256"] if p.startswith("stdlib/")}, "wrong library files")
    for item in paths | {"xdl"}:
        require(digest((kit / item).read_bytes()) == meta["sha256"][item], item)
    return dict(commit=meta["commit"], release=RELEASE[version], compiler=meta["sha256"]["xdl"])


def command(kit, name, point):
    group = "std" if read(kit / "release.json")["version"] == "1.0.1" else "trial"
    return [kit / "xdl", kit / "stdlib" / group / (name + ".xdl"),
            *(part for k, v in point.items() for part in ("-P", f"{k}={v}"))]


def signature(cmd):
    record = json.loads(call(*cmd, "--emit", "signature"))
    require(record.pop("source") == str(cmd[1]), "wrong source")
    record.pop("constraints")
    for section in ("inputs", "outputs", "domains"):
        for entry in record[section].values():
            entry.pop("at")
    return record


def probe(kit, name, point):
    cmd = command(kit, name, point)
    pins = signature(cmd)
    require(pins["module"] == name and pins["parameters"] == point, "wrong specialization")
    rows = list(vectors(name, point["W"]))
    stream = b"".join(json.dumps(row).encode() + b"\n" for row in rows)
    out = call(*cmd, "--sim", "/dev/stdin", stdin=stream)
    reply = [json.loads(line) for line in out.splitlines()]
    require(encode(reply) == encode(samples(rows)), "independent pin expectations")
    return dict(signature=pins, vectors=digest(encode(rows)), reply=digest(encode(reply)))


def explicit(kit):
    return {name: [probe(kit, name, p) for p in points] for name, points in POINTS.items()}


def defaults(old, new):
    records = {}
    for name, port, width, out, message in (
            ("XExtend", "zero_ext", 8, 16, "E_TYPE: expected Uint(16), got Uint(11)"),
            ("XNarrow", "low_bits", 10, 8, "E_TYPE: expected Uint(9), got Uint(10)")):
        a, b = [signature(command(kit, name, {})) for kit in (old, new)]
        require(a["inputs"]["data_in"]["width"] == width and a["outputs"][port]["width"] == out
                and b["parameters"] == POINTS[name][0], "defaults")
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "Legacy.xdl"
            path.write_text("import std.numeric as Q\n"
                            f"module Legacy(in a: uint[{width}], out z: uint[{out}]) {{\n"
                            f" inst x = Q.{name}(data_in = a)\n drive z = x.{port}\n}}\n")
            for kit, error in ((old, None), (new, message), (old, None)):
                call(kit / "xdl", path, "--library-root", kit / "stdlib", "--emit", "sv", error=error)
        reject = call(*command(new, name, a["parameters"]), "--emit", "signature", error="E_CONSTRAINT")
        records[name] = dict(old=a["parameters"], new=b["parameters"], implicit=message, explicit=reject)
    slot = [signature(command(kit, "XStored", {})) for kit in (old, new)]
    require(slot[0] == slot[1] and slot[0]["parameters"] == {"W": 8}, "changed default slot")
    return dict(records, XStored={"W": 8})


def catalogs(kit):
    cli = [sys.executable, "-m", "xdl_tools", "catalog", "check", "--compiler", kit / "xdl", "--json"]
    with release_tree(catalog=True) as tree:
        std = json.loads(call(*cli, "--std", cwd=tree))
        trial = json.loads(call(*cli, "--catalog", Path("experiments/stdlib/catalog.toml").resolve(), cwd=tree))
    official = {f"std.{group}.{name}": digest((kit / "stdlib/std" / (name + ".xdl")).read_bytes())
                for group, names in (("flow", ["XStored"]), ("numeric", ["XExtend", "XNarrow"]))
                for name in names}
    require(std["checked"] == official and len(trial["checked"]) == 45
            and trial["checked"].keys() > official.keys(), "wrong catalog")
    return dict(standard=std, experiment=trial)


def collect(old, new):
    from . import lock, trials
    kits = {v: identity(k, v) for k, v in zip((old, new), RELEASE)}
    return dict(kits=kits, old=explicit(old), new=explicit(new), defaults=defaults(old, new),
                catalogs=catalogs(new), trials=trials.run(old, new), locks=lock.run(old, new),
                rollback=explicit(old))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", nargs=2, type=Path, metavar=("OLD", "NEW"))
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.run:
        report = collect(*(p.resolve() for p in args.run))
        print(review(report))
        if args.out:
            with args.out.open("xb") as stream:
                stream.write(encode(report))
    elif args.out:
        parser.error("--out requires --run")
    else:
        print(review())
