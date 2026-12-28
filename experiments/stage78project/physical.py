"""Cross-check project-defined pin mappings with a separate HDL model."""

import json
import subprocess

from . import (ALT, CROSSED, DEP, LIB, LOCK, ORIGINAL, PACKAGE, PKG, REVERSED,
               create, digest, inputs, require)
from .driver import lock, options, run


def execute(work, dialect):
    version = "-g2012" if dialect == "sv" else "-g2005"
    subprocess.run(["iverilog", version, "-s", "tb", "-o", "tb.out", f"Panel.{dialect}",
                    f"{PKG}/PickCell.v", "tb.v"], cwd=work, check=True, timeout=20)
    values = subprocess.check_output(["vvp", "tb.out"], cwd=work, text=True, timeout=20)
    return [int(y) for y in values.splitlines()]


def physical(compiler, work, *, root=LIB, crossed=False):
    args = [*options(root), "--device", "toy"]
    report = json.loads(run(compiler, work, *args, "--emit", "binding"))
    require(report["physical_verification"] == "not_run" and
            report["lock"] == json.loads((work/LOCK).read_bytes()), "binding or lock")
    site, = report["instances"].values()
    require(site["physical"] == "Panel.selector.path.leaf.physical", "unexpected binding target")
    pins = report["definitions"][site["definition"]]["pins"]
    d = "{flags[0], flags[1]}" if crossed else "{flags[1], flags[0]}"
    require(pins == {"D": d, "Y": "y"}, "pin order")
    observed = run(compiler, work, *args, "--sim", "test.jsonl", success=False)
    require(observed.returncode == 0 and "Physical verification not run" in observed.stderr, observed.stderr)
    trace = [json.loads(line) for line in observed.stdout.splitlines()]
    expected = REVERSED if root == ALT else ORIGINAL
    require(trace.pop() == dict(status="ok", engine="interpreter", samples=4, checked=0)
            and [row["after"]["y"] for row in trace] == expected, "logical behavior")
    result = dict(lock=digest(work/LOCK), xdl=expected, pins=pins)
    for lang, line in [("v", "rtl_line"), ("sv", "sv_line")]:
        source = work/f"Panel.{lang}"
        text = run(compiler, work, *args, "--emit", lang)
        source.write_text(text)
        require(digest(source) == report["sha256"]["bound."+lang], "stale RTL")
        require(f".D({d})" in text.splitlines()[site[line]-1], "pin location")
        for key, details in site["bound_connections"].items():
            loc = details[lang]
            row = text.splitlines()[loc["line"]-1]
            require(row[loc["column"]-1:loc["end_column"]-1] == key == loc["name"], "port location")
        actual = execute(work, lang)
        require(actual == (REVERSED if crossed else expected), (lang, actual))
        result[lang] = dict(sha256=digest(source), physical=actual,
                            wrong=[i for i, y in enumerate(actual, 1) if y != expected[i-1]])
    return result


def relocation(compiler, work, copy):
    require(all((work/key).read_text() == text for key, text in inputs().items()), "dirty fixture")
    create(copy)
    original = (work/LOCK).read_text()
    (copy/LOCK).write_text(original)
    # Validate the whole lock against the file tree, not just its package count.
    closed = json.loads(original)
    require(closed["roots"] == {"flow": "flow"} and set(closed["packages"]) == {"flow", "tone"},
            "wrong package scope")
    for pkg, name in ((PKG, "flow"), (DEP, "tone")):
        info = closed["packages"][name]
        files = {p.name: digest(p) for p in (work/pkg).iterdir()}
        require((info["path"], info["files"]) == (pkg, files), "unlocked input")
    normal = physical(compiler, work)
    require(physical(compiler, copy) == normal, "relocated lock or RTL changed")
    other = physical(compiler, copy, root=ALT)
    (copy/PKG/"package.toml").write_text(CROSSED)
    for args in (["--emit", "binding"], ["--sim", "test.jsonl"], ["--emit", "sv"]):
        failed = run(compiler, copy, *options(), "--device", "toy", *args, success=False)
        require(failed.returncode == 1 and "E_LOCK" in failed.stderr and not failed.stdout, "stale lock")
    require(lock(compiler, copy) != original, "mapping mutation missing")
    fault = physical(compiler, copy, crossed=True)
    (copy/PKG/"package.toml").write_text(PACKAGE)
    require(original == lock(compiler, copy) and physical(compiler, copy) == normal, "not recovered")
    return dict(normal=normal, alternate=other, crossed=fault)
