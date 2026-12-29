"""Audit all public default calls, including alias paths, on both 1.0.1 binaries."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

from ...patch_migration import vectors
from ...legacy_patch import release_tree
from ...patch_migration.trials import wrapper
from ...patch_release import PACKAGE, REV, verify
from . import (BUILD, COMPILERS, EXPERIMENT, FORMATS, POINTS, REPORT, ROOT, digest, encode,
               inventory, require, review)

VIEWS = {
    "standard": ["--std"],
    "grouped": ["--catalog", EXPERIMENT / "catalog.toml"],
    "trial": ["--library", f"trial={EXPERIMENT}/trial.xdl"],
    "native": ["--library", f"native.coding={EXPERIMENT}/native/coding.xdl"],
}


def run(*cmd, fail=False, cwd=ROOT):
    result = subprocess.run(cmd, cwd=cwd, capture_output=True, timeout=30)
    require(result.returncode == int(fail) and bool(result.stderr) == fail
            and bool(result.stdout) != fail, (cmd, result.returncode, result.stderr[:512]))
    return result.stderr.decode() if fail else result.stdout


def rejection(*cmd):
    diagnostic = run(*cmd, fail=True)
    return re.search(r"\bE_[A-Z_]+\b", diagnostic)[0]


def identify(kit, compilers, tree):
    files = verify((kit.parent / PACKAGE).read_bytes(), BUILD["package"]["sha256"], REV)
    require(all((kit / name).read_bytes() == blob for name, blob in files.items()), "kit differs from archive")
    shipped = {k for k in files if k.startswith("stdlib/")}
    for folder in (kit, tree):
        sources = {str(p.relative_to(folder)) for p in (folder / "stdlib").rglob("*.xdl")}
        require(sources == shipped and all((folder / k).read_bytes() == files[k] for k in shipped),
                f"wrong installed sources {folder}")
    require({k: digest(exe.read_bytes()) for k, exe in compilers.items()} == COMPILERS, "wrong compiler")
    for exe in compilers.values():
        require(run(exe, "--version").strip() == b"xdl 1.0.1", exe)


def catalog(exe, view, tree):
    def call(action, *extra, fail=False):
        return json.loads(run(sys.executable, "-m", "xdl_tools", "catalog", action,
                              "--compiler", exe, "--json", *VIEWS[view], *extra, fail=fail, cwd=tree))
    listed, checked = call("list"), call("check")
    names = {key + "." + name: info["sha256"] for key, entry in listed.items()
             for name, info in entry["exports"].items()}
    require(checked["status"] == "ok" and checked["keys"] == sorted(listed)
            and checked["checked"] == names, view)
    if view != "grouped":
        conflict = call("check", *VIEWS["grouped"], fail=True)
        marker = "duplicate" if view == "standard" else "already belongs"
        require(conflict["code"] == "E_LIBRARY" and marker in conflict["message"], conflict)
    base = tree / "stdlib" if view == "standard" else EXPERIMENT
    files = {}
    for entry in listed.values():
        path = Path(entry["source"])
        for member in [path, *(path.parent / p for p in re.findall(r'from "([^"]+)"', path.read_text()))]:
            files[str(member.resolve().relative_to(base))] = digest(member.read_bytes())
        for item in [entry, *entry["exports"].values()]:
            require(files[str(Path(item["source"]).resolve().relative_to(base))] == item["sha256"], item)
    require(checked["sources"] == len(files), "source closure")
    return listed, files


def instance(cmd, source):
    ir = json.loads(run(*cmd, "--emit", "ir"))
    defs = ir["definitions"]
    top = defs["Caller"]
    device = top["instances"]["device"]
    child = defs[device["definition"]]
    require(ir["top"] == "Caller" and set(top["instances"]) == {"device"}
            and Path(child["source"]).resolve() == source.resolve()
            and device["outputs"].keys() == top["signature"]["outputs"].keys()
            and child["signature"]["parameters"] == top["signature"]["parameters"], source)
    return child["signature"]["parameters"]


def commitments(exe, source, name, caller, text):
    from ...release_std.boundaries import drive
    # Forward each parameter explicitly. An override of Caller alone would leave device at its default.
    params = ", ".join(f"{p} = {p}" for p in POINTS[name][0])
    caller.write_text(text.replace(f"Lib.{name}(", f"Lib.{name}[{params}]("))
    results = []
    for point in POINTS[name]:
        options = [arg for k, v in point.items() for arg in ("-P", f"{k}={v}")]
        cmd = [exe, caller, "--library-root", source.parents[1], *options]
        require(instance(cmd, source) == point, point)
        rows = list(vectors(name, point["W"]))
        drive(cmd, rows)
        results.append(dict(params=point, checks=len(rows), probe_sha256=digest(encode(rows))))
    return results


def examples(exe, canonical):
    members = {Path(r["source"]).resolve(): key for key, r in canonical.items()}
    sites = {}
    dependencies = {"alerts": "Flags", "samples": "Clip"}
    # Only consumers shipped at 1.0.1 use the catalog audited here. Later
    # examples such as Blend target the development library.
    files = run("git", "ls-tree", "-r", "--name-only", REV, "--", "examples").decode().splitlines()
    for path in map(Path, files):
        if path.suffix != ".xdl":
            continue
        if not re.search(r'^\s*import\s+(?:std\.|trial\b|native\.coding\b|.*experiments/stdlib/)',
                         (ROOT / path).read_text(), re.M):
            continue
        cmd = [exe, path, "--library-root", EXPERIMENT]
        if path.name == "Channel.xdl" and path.parent.name in dependencies:
            cmd.extend(["--lib", path.parent / "detail" / (dependencies[path.parent.name]+".xdl")])
        ir = json.loads(run(*cmd, "--emit", "ir"))
        defs = ir["definitions"]
        calls = {}
        for inst in defs[ir["top"]]["instances"].values():
            child = defs[inst["definition"]]
            member = Path(child["source"]).resolve()
            if member in members:
                calls.setdefault(members[member], []).append(child["signature"]["parameters"])
        require(calls, path)
        sites[str(path)] = dict(direct=calls)
    return sites


def collect(exe, standard, work, probes, tree):
    from ...release_std.boundaries import drive
    from .probes import EVENTS

    experiment = {}
    views = {}
    promises = {}
    caller = work / "Caller.xdl"
    old = inventory()
    canonical = {k.split(".")[-1]: k for k in old}
    require(canonical.keys() == probes.keys(), "missing independent oracle")
    for view in VIEWS:
        root = standard if view == "standard" else EXPERIMENT
        listed, files = catalog(exe, view, tree)
        calls = {}
        for key, entry in listed.items():
            for name, info in entry["exports"].items():
                public = key + "." + name
                path = Path(info["source"]).resolve()
                relative = path.relative_to(tree / "stdlib" if view == "standard" else root)
                source = root / relative
                text = wrapper(key, name, source.read_text())
                caller.write_text(text)
                cmd = [exe, caller, "--library-root", root]
                params = instance(cmd, source)
                require(rejection(exe, caller, "--emit", "ir") == "E_IMPORT", public)
                outputs = {}
                for fmt in FORMATS:
                    blob = run(*cmd, "--emit", fmt)
                    outputs[fmt] = digest(blob.replace(bytes(work), b"$WORK").replace(bytes(root), b"$LIB"))
                if view == "standard" and name != "XStored":
                    rows = list(vectors(name, params["W"]))
                else:
                    rows = probes[name]
                drive(cmd, rows, events=name in EVENTS)
                header = source.read_text().split("module " + name, 1)[1].split("{", 1)[0]
                constraints = [" ".join(s.split()) for s in header.split("where")[1:]]
                row = dict(component=canonical[name], defaults=params, where=constraints,
                           source=str(relative), checks=len(rows),
                           events=name in EVENTS, probe_sha256=digest(encode(rows)), output_sha256=digest(encode(outputs)))
                if view == "standard":
                    promises[name] = commitments(exe, source, name, caller, text)
                elif view == "grouped":
                    experiment[public] = info
                    row["changed_since_1_0_0"] = info["sha256"] != old[public]["source"]
                    mixed = [*cmd, "--library-root", standard]
                    if key in ("std.flow", "std.numeric"):
                        row["mixed_roots"] = rejection(*mixed, "--emit", "ir")
                    else:
                        instance(mixed, source)
                        row["mixed_roots"] = "ok"
                    if name == "XStored":
                        instance([exe, caller, "--library-root", standard], standard / "std/XStored.xdl")
                        row["on_standard"] = "ok"
                    else:
                        row["on_standard"] = rejection(exe, caller, "--library-root", standard, "--emit", "ir")
                calls[public] = row
        views[view] = dict(keys=sorted(listed), files=files, calls=calls)
    rejects = {}
    for name, bad in {"XStored": ["W=17"], "XExtend": ["W=9", "E=8"],
                      "XNarrow": ["W=10", "N=7"]}.items():
        for assignment in bad:
            code = rejection(exe, standard / f"std/{name}.xdl", "-P", assignment, "--emit", "ir")
            require(code == "E_CONSTRAINT", (name, assignment))
            rejects[name+"."+assignment] = code
    return dict(views=views, promises=promises, refusals=rejects, examples=examples(exe, experiment))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kit", type=Path)
    parser.add_argument("--default", type=Path, default=ROOT / "target/v101/revised/matrix/default/release/xdl")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if not args.kit:
        if args.out:
            parser.error("--out requires --kit")
        print(json.dumps(review(), sort_keys=True))
        return
    kit = args.kit.resolve()
    compilers = dict(static=kit / "xdl", default=args.default.resolve())
    results = []
    with release_tree(catalog=True) as tree:
        identify(kit, compilers, tree)
        from .probes import defaults
        probes = defaults()
        for exe in compilers.values():
            with TemporaryDirectory() as tmp:
                results.append(collect(exe, kit / "stdlib", Path(tmp), probes, tree))
    require(results[0] == results[1], "compiler disagreement")
    data = dict(compilers=COMPILERS, **results[0])
    summary = review(data)
    if args.out:
        args.out.write_bytes(encode(data))
    else:
        require(data == json.loads(REPORT.read_bytes()), "changed result")
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()
