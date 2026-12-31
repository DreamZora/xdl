"""Replay whole batches, partial cancellations and signed or packet delivery."""
import argparse
import json
from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory

from experiments.iteration.standalone import isolated_run
from experiments.rtl_map.audit import require
from experiments.stage5.runner import edit
from experiments.stage7a.runner import check_ports
from experiments.stage8c import bench
from experiments.stage8c.hardware import FILES, replay
from experiments.stage13.hardware import logic
from experiments.stage96.runner import EMIT, session
from experiments.stage107.__main__ import write_rows
from .traffic import calendar

HERE = Path(__file__).resolve().parent
SIZES = [("audio", dict(N=3, D=4, W=8)), ("audio", dict(N=1, D=2, W=1)),
         ("audio", dict(N=4, D=2, W=17)), ("packets", dict(N=3, D=4)),
         ("packets", dict(N=2, D=2))]


def hardware(work, design, events, art, fault=None):
    bench.prepare(work, design, events)
    costs = {}
    for fmt, name in FILES.items():
        (work / name).write_text(art[fmt])
        replay(work, design, events, fmt, fault)
        if not fault:
            for stage in ("raw", "mapped"):
                module = json.loads((work / f"{stage}.json").read_text())["modules"][design.top]
                check_ports(module, design.inputs, design.outputs)
            costs[fmt] = logic(module)
    return costs


def layout(art, top, count, depth, key):
    defs = art["ir"]["definitions"]
    link = defs[defs[top]["instances"]["link"]["definition"]]
    leaf = {}
    for instance, name in (("make", "gather"), ("path", "crossing"), ("split", "scatter")):
        unit = link["instances"][instance]["definition"]
        require(unit.startswith(f"{key}$stream$${name}$"), unit)
        leaf[name] = defs[unit]
    word = link["type_parameters"]["T"]
    for name in ("gather", "scatter"):
        require(leaf[name]["type_parameters"]["T"] == word, name)
    batch = leaf["crossing"]["type_parameters"]["T"]
    require(batch["name"] == "Batch" and batch["shape"] == [count], batch)
    if top == "packets":
        require(batch["element_layout"] == word and word["name"] == "Beat", batch)
    else:
        require(batch["element"] == f"sint[{word['width']}]", batch)
    for name, port in (("gather", "dst_data"), ("crossing", "src_data"),
                       ("crossing", "dst_data"), ("scatter", "src_data")):
        require(leaf[name]["signals"][port]["layout"] == batch, name)
    ram = leaf["crossing"]["memories"]["bridge$slots"]
    require((ram["width"], ram["depth"]) == (word["width"] * count, depth), ram)


def faults(work, compiler, req, design, events, plain):
    expected = (57, "available", 1, 0)
    drop = ("bridge(can_take)", "bridge(1)") if plain else ("split.src.ready)", "1)")
    cases = [("transport", *drop, expected)]
    if design.top == "packets":
        cases.append(("packets", "!link.dst.data.present", "!link.dst.data.keep", (176, "m_tdata", 4, 81)))
    elif not plain:
        cases.extend([
            ("transport", "Batch", "Group", "E_TYPE"),
            ("transport", "scatter[T = T, N = N]", "scatter[T = T, N = 2]", "E_TYPE"),
            ("transport", "gather[T = T, N = N]", "gather[T = uint[8], N = N]", "E_TYPE"),
            ("transport", "D = D", "D = 3", "E_CHANNEL"),
        ])
    errors = {}
    for module, before, after, want in cases:
        src = work / (module + ".xum")
        text = src.read_text()
        edited = text.replace(before, after) if before == "Batch" else edit(text, before, after)
        require(edited != text, before)
        bad = dict(req, overlays={str(src): edited})
        check = {k: v for k, v in bad.items() if k != "events"}
        original, compiled, failed, fixed = session(work, compiler, [req, check, bad, req])
        cold, = session(work, compiler, [bad])
        require(original["ok"] and fixed["ok"] and all(
            original[k] == fixed[k] for k in ("artifacts", "trace")), "undo diverged")
        diag = failed["diagnostic"]
        require(not failed["ok"] and diag == cold["diagnostic"], diag)
        if isinstance(want, str):
            require(not compiled["ok"] and compiled["diagnostic"] == diag and diag["code"] == want, diag)
            errors[before] = dict(code=want, at=diag["primary"])
        else:
            require(compiled["ok"] and diag["code"] == "E_MISMATCH", diag)
            require(tuple(diag["event"][k] for k in ("index", "signal", "expected", "actual")) == want, diag)
            hardware(work, design, events[:want[0]], compiled["artifacts"], want)
            errors[before] = want
    return errors


def run(work, compiler, key, top, params):
    design, events, report = calendar(top, **params)
    report.update(top=top, params=params)
    name = f"{top}.xum"
    copyfile(HERE / name, work / name)
    write_rows(work, (dict(inputs=i, expect=o) for i, o in events), "events.jsonl")
    want = [dict(event=i, after=signals) for i, (_, signals) in enumerate(events, 1)]
    want.append(dict(checked=len(events), engine="interpreter", events=len(events), status="ok"))
    for version in ("plain", key):
        plain = version == "plain"
        src = "transport.xum"
        if plain:
            copyfile(HERE / "plain" / src, work / src)
        else:
            (work / src).write_text(edit((HERE / src).read_text(), "trial.stream", key + ".stream"))
        req = dict(version=1, top=name, libs=[src], library_roots=[] if plain else ["lib"],
                   params=params, events="events.jsonl", emit=EMIT)
        result, = session(work, compiler, [req])
        require(result["ok"] and result["trace"] == want, result.get("diagnostic"))
        art = result["artifacts"]
        if not plain:
            layout(art, top, params["N"], params["D"], key)
        if params["N"] == 3:
            report[version + "_errors"] = faults(work, compiler, req, design, events, plain)
        report[version] = hardware(work, design, events, art)
    if params["N"] == 3:
        isolated = isolated_run(work, compiler)
        cmd = (name, "--lib", src, "--library-root", "lib")
        isolated(name, "--lib", src, "--emit", "sv", error="E_IMPORT")
        isolated(*cmd, "-P", "N=0", "--emit", "ir", error="E_PARAM")
        isolated(*cmd, "-P", "D=1", "--emit", "ir", error="E_CHANNEL")
        for fmt in FILES:
            require(b"stream" in isolated(*cmd, "--emit", fmt), fmt)
        rows = isolated(*cmd, "--events", "events.jsonl")
        require(list(map(json.loads, rows.splitlines())) == want, "isolated events")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--library-root", type=Path, default=HERE / "lib")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    key = "std" if (args.library_root / "std/stream.xum").is_file() else "trial"
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        copytree(args.library_root / key, work / "lib" / key)
        for top, params in SIZES:
            print(json.dumps(run(work, compiler, key, top, params)), flush=True)
