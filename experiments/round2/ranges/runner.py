"""Reproduce source binding, replay and unchanged-artifact checks."""
from hashlib import sha256
import json
import subprocess

from .cases import ROOT, SOURCES, frozen
from .oracle import compare, interpretation
from .trials import PROJECTS, analyze


def call(binary, module, *flags, data=None):
    top, *deps = PROJECTS[module]
    libs = [arg for source in deps for arg in ("--lib", source)]
    return subprocess.run([binary, top, *libs, *flags], input=data, cwd=ROOT, capture_output=True,
                          env={"PATH": ""}, timeout=60)


def export(binary, module, target):
    process = call(binary, module, "--emit", target)
    process.check_returncode()
    return process.stdout


def graphs(raw):
    decoded = {}
    for name, text in raw.items():
        doc = json.loads(text)
        root = doc["definitions"][name] if "definitions" in doc else doc
        if root["module"] != name or root["source"] != PROJECTS[name][0]:
            raise ValueError(f"unexpected IR root for {name}")
        decoded[name] = root
    return decoded


def replay(binary, module, rows, orc):
    data = "".join(json.dumps(dict(inputs=pins))+"\n" for pins, _ in rows).encode()
    engine = "orc" if orc else "interpreter"
    proc = call(binary, module, "--sim", "-", "--engine", engine, data=data)
    if module == "Writeback" and orc:
        if proc.returncode != 1 or proc.stdout or b"E_TARGET" not in proc.stderr or b"512 bits" not in proc.stderr:
            raise ValueError("expected explicit rejection of the 512-bit tile")
        return "E_TARGET"
    proc.check_returncode()
    entries = [json.loads(line) for line in proc.stdout.splitlines()]
    summary = entries.pop()
    if (summary["status"], summary["engine"], summary["samples"]) != ("ok", engine, len(rows)):
        raise ValueError(f"{module}: incomplete trace {summary}")
    for i, (actual, (_, wanted)) in enumerate(zip(entries, rows, strict=True), 1):
        if actual["sample"] != i or not wanted.items() <= actual["after"].items():
            raise ValueError(f"{module} {i}: expected {wanted}, got {actual}")
    return len(entries)


def run(binary, quick, orc=None):
    frozen()
    hashes = {name: {t: sha256(export(binary, name, t)).hexdigest()
                     for t in ("sv", "v", "rtlil", "gates")} for name in PROJECTS}
    raw = {name: export(binary, name, "ir") for name in PROJECTS}
    design = graphs(raw)
    diagnoses = analyze(design)
    signs = interpretation(design["Quant"])
    total, traces = compare(design, quick)
    engines = {"interpreter": {k: replay(binary, k, v, False) for k, v in traces.items()}}
    if orc:
        engines["orc"] = {k: replay(orc, k, v, True) for k, v in traces.items()}
    frozen()
    if graphs(raw) != design:
        raise ValueError("analysis changed IR in memory")
    for name, table in hashes.items():
        for target, digest in table.items():
            if sha256(export(binary, name, target)).hexdigest() != digest:
                raise ValueError(f"analysis changed {name} {target}")
    return dict(compiler=sha256(binary.read_bytes()).hexdigest(),
                orc=sha256(orc.read_bytes()).hexdigest() if orc else None,
                quick=quick, sources=SOURCES, artifacts=hashes,
                ir={k: sha256(v).hexdigest() for k, v in raw.items()},
                diagnoses=diagnoses, signs=signs, nearest_points=total, replays=engines), raw
