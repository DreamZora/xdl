"""Drive a live editor, a long V1 session, independent cold builds and project locks."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from xumi_tools.coverage import require
from . import CELL, INDEX, INNER, LEAF, OTHER, ROOTS, prepare

HERE = Path(__file__).resolve().parent
FORMATS = ["v", "sv", "source-graph"]
VECTORS = [(d, m) for d in range(8) for m in range(8)]
CHANGED = CELL.replace("^", "&")


def lines(rows):
    return "".join(json.dumps(row) + "\n" for row in rows)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def inputs(root):
    prepare(root)
    # Adjacent decoy must never be read, even when no root is supplied.
    (root / "demo").mkdir()
    (root / "demo/panels.xum").write_text("broken")
    (root / "inputs.jsonl").write_text(lines(dict(inputs=dict(d=d, m=m)) for d, m in VECTORS))


def cases(root):
    base = dict(version=1, top="Top.xum", library_roots=ROOTS, sim="inputs.jsonl", emit=FORMATS)
    missing = CELL.replace("d ^ m", "d ^ missing")
    clash = {OTHER: INDEX}
    changed = {LEAF: CHANGED}
    pin = {"demo.ops": "甲 目录/demo/ops.xum"}
    alternate = {"乙 目录/demo/" + f.name: f.read_text() for f in (root / "甲 目录/demo").iterdir()}
    alternate["乙 目录/demo/Mix.xum"] = CHANGED
    bad_name = ("E_NAME", LEAF, 2, 19, 26)
    ambiguous = ("E_LIBRARY", INNER, 1, 8, 16)
    no_key = ("E_IMPORT", "Top.xum", 1, 8, 19)
    for name, edits, expected, options in (
        ("first", {}, "^", {}), ("warm", {}, "^", {}),
        ("name", {LEAF: missing}, bad_name, {}),
        ("repair", {}, "^", {}), ("change", changed, "&", {}),
        ("conflict", clash, ambiguous, {}),
        ("reversed", clash, ambiguous, dict(library_roots=ROOTS[::-1])),
        ("pin", clash, "^", dict(libraries=pin)),
        ("switch", alternate, "&", dict(library_roots=ROOTS[1:])),
        ("unbound", {}, no_key, dict(library_roots=[])),
        ("restore", {}, "^", {}),
    ):
        yield name, edits, expected, base | options


def invoke(cmd, path, *, data=None, code=0):
    proc = subprocess.run(cmd, cwd=path, input=data, capture_output=True, timeout=15, text=True)
    require(proc.returncode == code, (cmd, proc.returncode, proc.stderr, proc.stdout[:256]))
    return proc


def check_cold(exe, root, case, live):
    name, edits, expected, request = case
    inputs(root)
    for path, text in edits.items():
        (root / path).write_text(text)
    bad = isinstance(expected, tuple)
    cold = json.loads(invoke([exe, "--session-v1"], root, data=lines([request]), code=int(bad)).stdout)
    cli = [exe, "Top.xum"]
    for directory in request["library_roots"]:
        cli.extend(["--library-root", directory])
    for key, path in request.get("libraries", {}).items():
        cli.extend(["--library", f"{key}={path}"])
    if bad:
        code, path, row, a, b = expected
        err = invoke([*cli, "--emit", "sv"], root, code=1).stderr
        issue = live["diagnostic"]
        require(cold["diagnostic"] == issue and not live["ok"] and not cold["ok"], name)
        require(issue["code"] == code and issue["primary"] == dict(file=path, line=row, column=a,
                                                                   end_column=b), issue)
        require(f"{path}:{row}:{a}: {code}:" in err and f"(end column {b})" in err, err)
        if code == "E_NAME":
            require(issue["instance"] == "Top.stage.unit" and issue["secondary"] ==
                    dict(file=INNER, line=3, column=10, end_column=14), issue)
        return dict(code=code, primary=issue["primary"])
    require(live["ok"] and cold["ok"] and cold["artifacts"] == live["artifacts"], name)
    trace = [json.loads(s) for s in invoke([*cli, "--sim", "inputs.jsonl"], root).stdout.splitlines()]
    reference = [dict(after=dict(q=d ^ m if expected == "^" else d & m), before=None, sample=i)
                 for i, (d, m) in enumerate(VECTORS, 1)]
    require(trace == cold["trace"] == live["trace"] and trace[:-1] == reference and
            trace[-1] == dict(status="ok", engine="interpreter", checked=0, samples=64), name)
    graph = live["artifacts"]["source-graph"]
    selected = request["library_roots"][0]
    require({row["key"]: row["path"] for row in graph["bindings"]} ==
            {f"demo.{key}": f"{selected}/demo/{key}.xum" for key in ("panels", "ops")}, name)
    hashes = {}
    for kind in FORMATS:
        text = invoke([*cli, "--emit", kind], root).stdout
        value = json.loads(text) if kind == "source-graph" else text
        require(value == live["artifacts"][kind], (name, kind))
        if kind != "source-graph":
            require(f"assign q = (d {expected} m);  // xumi:2:17" in text.splitlines()[5], name)
        hashes[kind] = digest(text.encode())
    return dict(rebuilt=live["rebuilt"], plan_reused=live["plan_reused"], operator=expected,
                samples=len(reference), sha256=hashes)


def session(exe, work):
    live = work / "未保存"
    inputs(live)
    sequence = list(cases(live))
    requests = [dict(req, overlays={str(live / p): text for p, text in edits.items()})
                for _, edits, _, req in sequence]
    raw = invoke([exe, "--session-v1"], live, data=lines(requests), code=1).stdout
    results = {case[0]: check_cold(exe, work / case[0], case, json.loads(row))
               for case, row in zip(sequence, raw.splitlines(), strict=True)}
    require(results["warm"]["plan_reused"] and not results["warm"]["rebuilt"], "warm hit")
    for name in ("first", "change", "switch", "restore"):
        require(not results[name]["plan_reused"] and set(results[name]["rebuilt"]) ==
                {"demo$ops$$Mix", "demo$panels$$Merge", "Top"}, name)
    for name in ("warm", "repair", "pin", "restore"):
        require(results[name]["sha256"] == results["first"]["sha256"], name)
    require((live / LEAF).read_text() == CELL and not (live / OTHER).exists(), "leaked overlay")
    return results


def locks(exe, work):
    root = work / "锁检查"
    prepare(root)
    command = [sys.executable, "-m", "xumi_tools", "project", root / "xumi.toml", "--compiler", exe]
    cache = ["--cache", work / "cache"]
    invoke([*command, *cache, "--write-lock"], HERE.parents[1])
    lock = (root / "xumi.lock").read_bytes()
    history = {}
    for name, text, expected in (("hot", CELL, None), ("save", CHANGED, "E_LOCK"),
                                 ("undo", CELL, None), ("add", CELL, "E_LIBRARY"),
                                 ("remove", CELL, None)):
        (root / LEAF).write_text(text)
        if name == "add":
            (root / OTHER).write_text(INDEX)
        if name == "remove":
            (root / OTHER).unlink()
        pair = []
        for flags in (cache, []):
            result = invoke([*command, *flags, "--locked"], HERE.parents[1], code=int(bool(expected)))
            if expected:
                error = json.loads(result.stderr)
                require(error["code"] == expected, error)
                if expected == "E_LOCK":
                    require(error["changed"] == ["imports", LEAF, "sha256"], error)
                pair.append(error)
            else:
                unit = json.loads(result.stdout)["units"]["@root"]
                require(unit.pop("state") == ("reused" if flags else "rebuilt"), name)
                pair.append(unit)
            require((root / "xumi.lock").read_bytes() == lock, name)
        require(pair[0] == pair[1], name)
        history[name] = expected or "reused=rebuilt"
    return history


def audit(exe):
    env = dict(os.environ, XUMI_EDITOR_COMPILER=str(exe))
    subprocess.run([sys.executable, "-m", "unittest", "experiments.stage81editor.test_workspace"],
                   env=env, cwd=HERE.parents[1], check=True, timeout=60)
    with TemporaryDirectory(prefix="编辑 # ") as tmp:
        return dict(session=session(exe, Path(tmp)), locks=locks(exe, Path(tmp)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, action="append", required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    programs = [path.resolve(strict=True) for path in args.compiler]
    reports = [audit(exe) for exe in programs]
    require(all(record == reports[0] for record in reports), "different compiler results")
    report = dict(compilers=[digest(p.read_bytes()) for p in programs], **reports[0])
    if args.check:
        require(report == json.loads((HERE / "results.json").read_bytes()), "results changed")
    print(json.dumps(report, ensure_ascii=False, indent=2))
