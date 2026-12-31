"""Compare catalog signatures to direct index builds and exercise emitted bindings."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

from experiments.legacy_release import ROOT as V1, source as v1_source
from xumi_tools.catalog import bindings, select
from xumi_tools.project import digest
from .evidence import CALLERS, CATALOG, HERE, require, signature_hash, trace, verify


def run(*command):
    return subprocess.check_output(command, timeout=60)


def inventory(compiler):
    mapping = bindings([CATALOG], [])
    files, signatures = {}, {}
    with select(compiler, mapping, []) as chosen:
        for src in chosen.graph.values():
            if src.path != chosen.probe:
                path = src.path.relative_to(V1).as_posix()
                files[path] = dict(**src.metadata(), sha256=src.sha256)
        for name in sorted(chosen.public):
            result = chosen.signature(name)
            key, module = name.rsplit(".", 1)
            sig = result["signature"]
            # Direct path builds retain declaration identity. Compare every
            # other signature field first, then normalize the checkout root.
            direct = json.loads(run(compiler, sig["source"], "--lib", mapping[key], "--emit", "signature"))
            original = chosen.groups[key]["name"]+"$$"+module
            require(direct["module"] == original and direct == dict(sig, module=original), name)
            sig["source"] = Path(sig["source"]).relative_to(V1).as_posix()
            signatures[name] = dict(interface=sig, sha256=signature_hash(sig))
    return dict(files=files, signatures=signatures, map=digest(CATALOG))


def callers(compiler, files):
    targets = {path: meta["key"]+"."+meta["name"] for path, meta in files.items()
               if meta["kind"] == "module"}
    for root, groups in CALLERS.items():
        path = v1_source(root+".xdl")
        keys = sorted("std."+key for key in groups)
        flags = json.loads(run(sys.executable, "-m", "xumi_tools", "catalog", "select", "--catalog", CATALOG,
                               "--compiler", compiler, "--json", *keys))
        require(flags[::2] == ["--library"]*len(keys)
                and [arg.split("=", 1)[0] for arg in flags[1::2]] == keys, flags)
        cmd = [compiler, path, *flags]
        ir = json.loads(run(*cmd, "--emit", "ir"))
        sources = [Path(d["source"]).resolve() for d in ir["definitions"].values()]
        modules = {targets[p.relative_to(V1).as_posix()] for p in sources if p != path}
        row = dict(keys=keys, source=digest(path), modules=sorted(modules))
        if root.startswith("examples/std/"):
            field, vectors = trace(root)
            actual = run(*cmd, "--sim" if field == "samples" else "--events", vectors)
            row.update(input=digest(vectors), summary=json.loads(actual.splitlines()[-1]),
                       output=sha256(actual).hexdigest())
        yield root, row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    original = digest(compiler)
    report = inventory(compiler)
    report["callers"] = dict(callers(compiler, report["files"]))
    require(digest(compiler) == original, "compiler changed during query")
    report["compiler"] = original
    verify(report)
    if args.compare:
        saved = json.loads((HERE/"results.json").read_bytes())
        verify(saved, rc1=True)
        # The F47 fix changes only this digest. Signatures, including positions,
        # and all 15 callers retain the archived expectations.
        mask = "stdlib/trial/XMaskMerge.xum"
        current = json.loads((HERE.parent/"stage78mask/after22.json").read_bytes())
        saved["files"][mask]["sha256"] = current["files"][mask]
        require(dict(saved, compiler=original) == report, "changed inventory, signatures or callers")
        print(f"{len(report['signatures'])} signatures and {len(CALLERS)} callers matched. Same compiler:", saved["compiler"] == original)
    else:
        print(json.dumps(report, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
