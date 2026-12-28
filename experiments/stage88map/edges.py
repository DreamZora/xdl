"""Mutate generated target tables of empty and populated specializations."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ..stage74.report import require
from . import FORMATS, HERE, OPTIONS


def mutations(raw):
    def replace(path, field, change):
        tree = json.loads(raw)
        parent = tree
        for item in path:
            parent = parent[item]
        if change == "remove":
            del parent[field]
        else:
            parent[field] = change
        return tree

    stale = "RTL map mismatch in definitions"
    root = ["definitions"]
    owner = "Counter$W$16"
    prefix = [*root, owner, "netlists"]
    yield "all", replace([], "definitions", None), stale
    yield "definition", replace(root, owner, []), stale
    yield "container", replace([*root, owner], "netlists", 5), stale
    for tgt in ("rtlil", "gates"):
        for mode, value in (("missing", "remove"), ("null", None), ("empty", {})):
            yield tgt + "_" + mode, replace(prefix, tgt, value), stale
        yield tgt + "_extra", replace([*prefix, tgt], "extra", True), stale
        yield tgt + "_empty_owner", replace([*root, "Pair", "netlists"], tgt, None), stale
        for table in ("cells", "wires"):
            path = [*prefix, tgt, table]
            one = json.loads(raw)["definitions"][owner]["netlists"][tgt][table]
            for mode, key in (("first", min(one)), ("last", max(one))):
                yield tgt + "_" + table + "_" + mode, replace([*path, key], "line", -1), stale
    tree = replace(prefix, "gates", None)
    tree["options"]["source_comments"] = False
    yield "overridden", tree, "RTL map mismatch in options"
    tree["definitions"]["Pair"]["parameters"]["W"] = 7
    yield "parameters", tree, "Pair parameter W"
    tree["definitions"]["Pair"]["signals"]["a"]["drivers"]["drive"]["references"] = []
    yield "wires", tree, "Pair.a expected references"


def check(programs):
    root = HERE.parents[1] / "examples"
    with TemporaryDirectory() as tmp:
        path = Path(tmp)
        sources = ["hierarchy/Pair.xdl", "hierarchy/Lane.xdl", "counter/next.xdl"]
        names = ["Pair.xdl", "Lane.xdl", "Counter.xdl"]
        for src, dest in zip(sources, names, strict=True):
            (path / dest).write_bytes((root / src).read_bytes())
        args = [names[0], "--lib", names[1], "--lib", names[2]]

        def call(*extra):
            runs = [subprocess.run([x, *args, *extra], cwd=path, capture_output=True,
                                   timeout=20) for x in programs]
            one, two = [(r.returncode, r.stdout, r.stderr) for r in runs]
            require(one == two, "CLI difference")
            return one

        for kind in [*FORMATS, "netmap"]:
            code, output, err = call("--emit", kind)
            require(not code and not err and output, kind)
            (path / kind).write_bytes(output)
        code, _, err = call(*OPTIONS)
        require(not code and not err, "unmodified")
        raw = (path / "netmap").read_bytes()
        results = {}
        for key, data, reason in mutations(raw):
            (path / "netmap").write_text(json.dumps(data))
            code, out, err = call(*OPTIONS)
            require(code == 1 and not out and reason.encode() in err, (key, err))
            results[key] = err.decode()
        return results
