"""Rebuild the same three XNarrow calls in two independently installed source trees."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess

from experiments.legacy_release import ROOT
from xumi_tools.coverage import require
from xumi_tools.project import ProjectError, build, digest, encoded
from ...stage76 import fingerprint, inventory, lines
from ...stage76.recovery import edit

from experiments.holdout import original

HERE = original(Path(__file__).resolve().parents[1]) / "locks"
WIDTHS = (9, 13, 26)
SOURCE = "stdlib/trial/XNarrow.xdl"
LIB = "stdlib/std/numeric.xdl"
UNUSED = "stdlib/trial/XExtend.xdl"
FILES = (LIB, SOURCE, UNUSED, "stdlib/std/XRoundEven.xdl")
TOP = "WidthAudit.xdl"
TARGETS = ("sv", "v", "gates", "rtlil")


def install(root, base):
    for name in FILES:
        (root/name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(base/name, root/name)


def vectors(w, faulty):
    for value in (127, 128, -129, -128, -1, 0, 1, -(1 << (w-1)), (1 << (w-1))-1):
        limited = min(127, max(-128, value))
        yield dict(inputs=dict(data_in=value % (1 << w)),
                   expect=dict(raw=value % 256, limited=(value if faulty else limited) % 256,
                               exceeded=int(value != limited)))


def session(work, exe, w, project, faulty):
    data = list(vectors(w, faulty))
    (work/"trace.jsonl").write_text(lines(data))
    req = dict(version=1, top=TOP, params=dict(W=w), library_roots=["stdlib"], sim="trace.jsonl",
               emit=[*TARGETS, "netmap", "ir", "signature", "timing"])
    raw = subprocess.check_output([exe, "--session-v1"], input=lines([req]), text=True, cwd=work, timeout=30)
    reply = json.loads(raw)
    expect = [dict(sample=i, before=None, after=r["expect"]) for i, r in enumerate(data, 1)]
    expect.append(dict(status="ok", engine="interpreter", samples=len(data), checked=len(data)))
    require(reply["ok"] and reply["trace"] == expect, "wrong narrowed values")
    art = reply["artifacts"]
    require(all(art[k] == v for k, v in project.items()), "locked and direct builds differ")
    mapping = art["netmap"]
    key = f"std$numeric$$XNarrow$W${w}$N$8"
    cell = mapping["definitions"]["WidthAudit"]["instances"]["narrow"]
    require(mapping["sources"] == {k: digest(work/k) for k in (*FILES, TOP)}
            and mapping["paths"]["WidthAudit.narrow"] == cell["definition"] == key
            and cell["source"] == dict(line=7, column=10, end_column=16)
            and cell["pins"]["data_in"]["references"] == ["data_in"], "wrong source binding")
    child = art["ir"]["definitions"][key]
    sig = child["signature"]
    require(child["source"] == sig["source"] == SOURCE and not sig["domains"]
            and sig["parameters"] == child["parameters"] == {"N": 8, "W": w}
            and sig["inputs"]["data_in"]["width"] == w
            and {k: v["width"] for k, v in sig["outputs"].items()} ==
            dict(low_bits=8, saturated=8, clipped=1), "wrong signature")
    for target in TARGETS:
        line = art[target].splitlines()[cell[target]["line"]-1]
        require(key in line and "narrow" in line and
                (target not in ("sv", "v") or "// xdl:7:10" in line) and
                sha256(art[target].encode()).hexdigest() == mapping["outputs"][target]["sha256"],
                f"incorrect emitted instance {target}")
    return dict(signature=fingerprint(sig), artifacts=fingerprint(art), trace=fingerprint(reply["trace"]),
                vectors=digest(work/"trace.jsonl"),
                instance=key, samples=len(data), result128=expect[1]["after"])


def trial(work, exe, cache, w, *, create=False, faulty=False):
    manifest = work/"xdl.toml"
    manifest.write_text('version = 1\ntop = "WidthAudit"\nsource = "WidthAudit.xdl"\n'
                        f'library_roots = ["stdlib"]\n[params]\nW = {w}\n')
    if create:
        build(manifest, exe, write_lock=True)
    locked = build(manifest, exe, locked=True, cache=cache)
    clean = build(manifest, exe, locked=True)
    require(locked.report["compiler_sha256"] == digest(exe)
            and locked.artifacts == clean.artifacts, "cold build mismatch")
    result = session(work, exe, w, clean.artifacts, faulty)
    return result, locked.report["units"]["@root"]["state"]


def stale(work, exe, cache, name, data):
    frozen = inventory(work)
    with edit(work/name, data):
        try:
            build(work/"xdl.toml", exe, locked=True, cache=cache)
        except ProjectError as error:
            require(error.code == "E_LOCK" and name in str(error), str(error))
        else:
            raise ValueError(f"stale lock accepted for {name}")
    require(inventory(work) == frozen, "failed build changed project")
    return "E_LOCK"
