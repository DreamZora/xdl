"""Regenerate frozen designs and independently check source graphs, pins and hardware."""
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

from ..import_usage.cases import COMPONENTS, EXAMPLES, MODULES, TRIAL, meter
from ..stage6a.oracle import vectors_text, verify_trace
from ..stage7a.runner import check_hierarchy, invoke, success
from ..stage17 import SAMPLES, TARGETS, original
from ..stage17.check import checked_rows, sources
from ..stage17.migrate import replace
from ..stage19.projects import wrap
from ..syntax.verify_rtl import ROOT
from .syntax import PROTOTYPES, lower, render

ARCHIVE = json.loads((ROOT / "experiments/stage19/projects.json").read_bytes())
AUDIO = "AudioMeter"
CLIP = MODULES["Samples$$Clip"]
MOVED = CLIP.parent / "deeper" / CLIP.name
TRIAL_KEY = "common.math"


def digest(text):
    return sha256(text.encode()).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def fixture(work, top):
    """Obtain inputs, expected graph and vectors without invoking the compiler."""
    if top == AUDIO:
        case = meter(10, 8)
        paths = case.sources | case.declarations | {MODULES["Trial$$" + c] for c in COMPONENTS}
        files = {p: (ROOT / p).read_text() for p in sorted(paths)}
        keys = {"board.Samples": EXAMPLES / "samples.xdl",
                "board.Alerts": EXAMPLES / "alerts.xdl", TRIAL_KEY: TRIAL}
        return case.path, files, keys, case, case.design

    project = ARCHIVE["projects"][top]
    case = original(work, top)
    replace(top, work, case)
    wrap(work, top, case)
    require(sources(work) == project["sources"], f"{top}: stage 19 files changed")
    require(digest(checked_rows(case, case.rows)) == project["vectors"] and
            len(case.rows) == SAMPLES[top], f"{top}: changed workload")
    files = {Path(p): (work / p).read_text() for p in sorted(project["sources"])}
    return (Path(top + ".xdl"), files, {"board.Design": Path("design.xdl")},
            case, SimpleNamespace(vectors=case.rows))


def install(root, entry, files, keys, style, binary):
    """Each run starts with an empty directory, so a stale source cannot mask a miss."""
    if style in PROTOTYPES:
        files = {p: lower(p, text, style, keys, files) for p, text in files.items()}
    for path, text in files.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    cmd = [binary, str(entry)]
    if style == "native":
        for key, path in keys.items():
            cmd.extend(("--library", f"{key}={path}"))
    return cmd, files


def inventory(work, cmd, files, graph):
    raw = json.loads(success(invoke(work, cmd, "--emit", "sources")))
    rows = raw["files"]
    indexed = {Path(f["path"]): f for f in rows}
    require(len(indexed) == len(rows) and indexed.keys() == files.keys(), raw)
    for p, item in indexed.items():
        require(item["sha256"] == digest(files[p]), item)
        if p in (CLIP, MOVED):
            require((item["name"], item["library"], item["public"]) ==
                    ("Clip", "Samples", False), item)
    ir = json.loads(success(invoke(work, cmd, "--emit", "ir", timeout=90)))
    check_hierarchy(ir["definitions"], graph)


def observe(work, cmd, files, case, vectors):
    inventory(work, cmd, files, case.graph)
    (work / "rows.jsonl").write_text(vectors_text(vectors, checks=False))
    raw = success(invoke(work, cmd, "--sim", "rows.jsonl", "--batch-size", "64", timeout=90))
    verify_trace(vectors, raw, checks=False)
    outputs = {}
    for target in TARGETS:
        code = success(invoke(work, cmd, "--emit", target, timeout=90))
        if MOVED in files:
            # Only the source path in XDL comments and RTLIL source attributes changes.
            for line in code.splitlines():
                if str(MOVED) in line:
                    require("// xdl:" in line or "attribute \\src " in line, line)
            code = code.replace(str(MOVED), str(CLIP))
        outputs[target] = digest(code)
    return dict(samples=len(vectors.vectors), pins=digest(raw), hardware=outputs)


def migrate(files, keys, style):
    reverse = {path: key for key, path in keys.items()}
    return {p: render(p, text, style, reverse) for p, text in files.items()}
