"""Regenerate frozen designs and independently check source graphs, pins and hardware."""
import dataclasses
from hashlib import sha256
import json
import re
from pathlib import Path
from types import SimpleNamespace

from ..evidence import read_json
from ..legacy_release import source
from ..import_usage.cases import COMPONENTS, EXAMPLES, MODULES, TRIAL, meter
from ..stage6a.oracle import vectors_text, verify_trace
from ..stage7a.runner import check_hierarchy, invoke, success
from ..stage17 import SAMPLES, TARGETS, original
from ..stage17.check import checked_rows, sources
from ..stage17.migrate import replace
from ..stage19.projects import wrap
from .syntax import PROTOTYPES, lower, render

ARCHIVE = read_json("cf36f2446bcc72783208a0ca75538bbb240d2ecd1231474b129ffde52051bb04",
                    "experiments/stage19/projects.json")
AUDIO = "AudioMeter"
CLIP = MODULES["Samples$$Clip"]
MOVED = CLIP.parent / "deeper" / CLIP.name
RAISED = CLIP.parent.parent / CLIP.name
TRIAL_KEY = "common.math"
CHECKOUT = Path("vendor/checkout")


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
        files = {p: source(p).read_text() for p in sorted(paths)}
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


def declarations(cmd, files):
    """Return an independently constructed list of logical bindings in --emit sources."""
    require(cmd[2::2] == ["--library"] * len(cmd[3::2]), cmd)
    roots = dict(item.split("=", 1) for item in cmd[3::2])
    expected = []
    for path, source in files.items():
        for i, line in enumerate(source.splitlines(), 1):
            m = re.fullmatch(r"import ([\w.]+)(?: as (\w+))?", line)
            if not m:
                continue
            key = m[1]
            target = roots[key]
            library = re.search(r"^library (\w+) \{", files[Path(target)], re.M)[1]
            expected.append(dict(key=key, library=library, local=m[2] or key.split(".")[-1],
                                 path=target, source=str(path), line=i, column=8))
    return sorted(expected, key=lambda x: (x["source"], x["line"]))


def remap(case, bindings):
    """Remap *only* the library component of each expected definition."""
    ids = {b["library"] + "$$": b["key"].replace(".", "$") + "$$" for b in bindings}
    require(len(ids) == len(set(ids.values())) == len({b["key"] for b in bindings}), ids)

    def rename(name):
        prefix, sep, suffix = name.partition("$$")
        return ids[prefix + sep] + suffix if sep and ids else name

    graph = {rename(p): {inst: rename(c) for inst, c in children.items()}
             for p, children in case.graph.items()}
    require(len(graph) == len(case.graph), graph)
    return dataclasses.replace(case, graph=graph), ids


def inventory(work, cmd, files, case):
    raw = json.loads(success(invoke(work, cmd, "--emit", "sources")))
    bindings = declarations(cmd, files)
    require(raw.get("bindings", []) == bindings, raw.get("bindings"))
    logical, ids = remap(case, bindings)
    rows = raw["files"]
    indexed = {Path(f["path"]): f for f in rows}
    require(len(indexed) == len(rows) and indexed.keys() == files.keys(), raw)
    for p, item in indexed.items():
        require(item["sha256"] == digest(files[p]), item)
        if "library" in item and item["library"] and bindings:
            require(ids[item["library"] + "$$"] == item["key"].replace(".", "$") + "$$", item)
        if p in (CLIP, MOVED, RAISED):
            require((item["name"], item["library"], item["public"]) ==
                    ("Clip", "Samples", False), item)
    ir = json.loads(success(invoke(work, cmd, "--emit", "ir", timeout=90)))
    check_hierarchy(ir["definitions"], logical.graph)
    return ids


def observe(work, cmd, files, case, vectors, *, raw_outputs=None):
    ids = inventory(work, cmd, files, case)
    (work / "rows.jsonl").write_text(vectors_text(vectors, checks=False))
    raw = success(invoke(work, cmd, "--sim", "rows.jsonl", "--batch-size", "64", timeout=90))
    verify_trace(vectors, raw, checks=False)
    outputs = {}
    for target in TARGETS:
        code = success(invoke(work, cmd, "--emit", target, timeout=90))
        if raw_outputs is not None:
            raw_outputs[target] = digest(code)
        for before, after in ids.items():
            require(after in code, f"{target}: missing library {after}")
            code = code.replace(after, before)
        clip = next((p for p in (MOVED, RAISED) if p in files), None)
        if clip or CHECKOUT / TRIAL in files:
            old, new = ((str(clip), str(CLIP)) if clip else
                        (str(CHECKOUT / TRIAL.parent) + "/", str(TRIAL.parent) + "/"))
            require(old in code, f"{target}: missing source path {old}")
            # Only the source path in Xumi comments and RTLIL source attributes changes.
            for line in code.splitlines():
                if old in line:
                    require("// xumi:" in line or "attribute \\src " in line, line)
            code = code.replace(old, new)
        outputs[target] = digest(code)
    return dict(samples=len(vectors.vectors), pins=digest(raw), hardware=outputs)


def migrate(files, keys, style):
    reverse = {path: key for key, path in keys.items()}
    return {p: render(p, text, style, reverse) for p, text in files.items()}
