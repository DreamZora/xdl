"""Compile one locked project through two edits, rollbacks and compiler changes."""

from hashlib import sha256
import json
from pathlib import Path
import shutil

from xumi_tools.project import build
from ..stage33b.__main__ import run, digest
from ..stage33b.audit import require
from . import oracle

HERE = Path(__file__).resolve().parent
FORMATS = {"default": ("sv", "v", "rtlil"), "rtl": ("sv", "v"), "word": ("rtlil",)}
EDITS = {"old": ("Join.xum", "read_new", "read_old", "payload", 44),
         "poly": ("Crc8Byte.xum", "POLY = 7", "POLY = 29", "check", 45)}
ARGS = ("Join.xum", "--lib", "Crc8Byte.xum", "--image", "OLD=old.hex")


def trace(fault=None):
    lines = []
    for step, row in enumerate(oracle.rows(fault), 1):
        for phase, key in (("P", "before"), ("S", "expect")):
            if key in row:
                result = row[key]
                lines.append(f"{step} {phase} {result['emit_valid']} {result['label']:04b} "
                             f"{result['payload']:016b} {result['check']:08b}")
    return "\n".join([*lines, f"END {step}", ""])


def simulate(work, name, sources, expected):
    run(work, "iverilog", "-g2012", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "tb",
        "-o", name+".vvp", *sources, HERE/"bench.sv")
    actual = run(work, "vvp", name+".vvp")
    (work/(name+".txt")).write_text(actual)
    if actual != expected:
        for a, e in zip(actual.splitlines(), expected.splitlines()):
            if a != e:
                raise ValueError(f"{work}/{name}: {a}, expected {e}")
        raise ValueError(f"{work}/{name}: unexpected framing or length")
    return sha256(actual.encode()).hexdigest()


def replay(work, compiler, fault):
    # Verify the good expectations against the actual, possibly faulty, binary.
    command = (compiler, *ARGS, "--sim", "checks.jsonl")
    output = run(work, *command, status=int(bool(fault)), log="native.log")
    lines = output.splitlines()
    expected = list(oracle.rows())
    if fault:
        _, _, _, signal, line = EDITS[fault]
        mutated = next(row for i, row in enumerate(oracle.rows(fault), 1) if i == 4)
        value, bad = expected[3]["expect"][signal], mutated["expect"][signal]
        message = (f"E_MISMATCH: sample 4 phase=after signal={signal} "
                   f"expected={value} actual={bad} ")
        error = (work/"native.log").read_text()
        require(len(lines) == 3 and error.startswith(f"Join.xum:{line}:") and message in error,
                f"wrong native failure at {work}: {error}")
    else:
        require(json.loads(lines.pop()) == dict(checked=len(expected), engine="interpreter",
                samples=len(expected), status="ok"), "partial interpreter result")
        require(len(lines) == len(expected), "missing sample")
    for i, (line, row) in enumerate(zip(lines, expected), 1):
        require(json.loads(line) == dict(sample=i, before=row.get("before"), after=row["expect"]),
                f"native sample {i}")
    return error.strip() if fault else "ok"


def snapshot(work, compiler, cache, state):
    built = build(work/"xumi.toml", compiler, locked=True, cache=cache)
    root = built.report["units"]["@root"]
    require(root["state"] == state, f"wrong cache state, expected {state}")
    return built.artifacts


def export(work, compiler, original, fault):
    command = (compiler, *ARGS)
    verify = ["--verify-map", "map.json"]
    for fmt in ("sv", "v", "rtlil", "gates", "netmap"):
        path = "map.json" if fmt == "netmap" else "j."+fmt
        run(work, *command, "--emit", fmt, "-o", path)
        if fmt in ("sv", "v"):
            require((work/path).read_text() == original[fmt], "CLI and manifest differ")
        if fmt != "netmap":
            verify.extend(("--verify-"+fmt, path))
    checked = json.loads(run(work, *command, *verify))
    require(checked["ok"] and set(checked["verified"]) == {"map", "sv", "v", "rtlil", "gates"},
            "incomplete mapping")
    meta = json.loads((work/"map.json").read_bytes())
    require(meta["paths"] == {"Join": "Join", "Join.first": "Crc8Byte", "Join.second": "Crc8Byte"},
            "wrong hierarchy")
    read = meta["definitions"]["Join"]["memories"]["fragments"]["read"]
    require(read["latency"] == 1 and read["source"]["line"] == 27 and
            read["mode"] == ("read_old" if fault == "old" else "read_new"), "wrong read map")
    checksums = {k: digest(work/("j."+k)) for k in ("sv", "v", "rtlil", "gates")}
    checksums["map"] = digest(work/"map.json")
    return checksums


def exercise(out, compilers):
    cache = out/"cache"
    counts = oracle.prepare(out)
    results, control = {}, {}
    for version in FORMATS:
        compiler = compilers[version]
        for case in ("good", *EDITS):
            fault = None if case == "good" else case
            work = out/version/case
            shutil.copytree(HERE/"project", work)
            shutil.copyfile(out/"checks.jsonl", work/"checks.jsonl")
            if fault:
                name, before, after, *_ = EDITS[fault]
                text = (work/name).read_text()
                require(text.count(before) == 1, f"ambiguous {fault} edit")
                (work/name).write_text(text.replace(before, after))
            built = snapshot(work, compiler, cache, "rebuilt")
            artifacts = export(work, compiler, built, fault)
            native = replay(work, compiler, fault)
            if version == "default":
                control[case] = built
            else:
                for kind in ("ir", "signature", "timing"):
                    require(built[kind] == control[case][kind], f"changed {kind}")
                prior = results["default/"+case]["sha256"]
                changed = {k for k in prior if artifacts[k] != prior[k]}
                expected = set() if case == "old" else {"map", *FORMATS[version]}
                require(changed == expected, f"unexpected change {version}/{case} {changed}")
                stale = out/"default"/case/"map.json"
                if changed:
                    run(work, compiler, *ARGS, "--verify-map", stale, log="stale.log", status=1)
                    require("E_STALE_MAP:" in (work/"stale.log").read_text(), "stale map accepted")
            if fault:
                require(built["ir"] != good["ir"], "mutant has original graph")
                (work/name).write_text(text)
                require(snapshot(work, compiler, cache, "reused") == good, "edit rollback")
                (work/name).write_text(text.replace(before, after))
            else:
                good = built
            results[version+"/"+case] = dict(native=native, sha256=artifacts)
    base = out/"default/good"
    restored = snapshot(base, compilers["default"], cache, "reused")
    require(restored == control["good"], "compiler rollback")
    require(export(base, compilers["default"], restored, None) == results["default/good"]["sha256"],
            "different output after compiler rollback")
    return dict(counts=counts, builds=results,
                stimuli={name: digest(out/name) for name in ("checks.jsonl", "stimulus.txt")})
