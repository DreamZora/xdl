"""Prove the presence or absence of combinational paths on actual mapped cells."""
import argparse
from functools import cache
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from experiments.iteration.standalone import RUNTIME, isolated_run
from experiments.stage5.runner import edit
from experiments.stage7a.runner import check_ports
from experiments.stage13.hardware import logic
from experiments.stage78lang.replay import bench, call, require, word
from experiments.stage92.mask.replay import FORMATS, simulate
from experiments.stage96.runner import equal
from experiments.stage107.__main__ import expected, write_rows
from experiments.stage140mathhold.__main__ import session
from .oracle import ports, vectors

HERE = Path(__file__).resolve().parent
DEFAULT = dict(D=3, MODE=3, EMPTY=1, FULL=1)


def paths(module, params):
    ports = module["ports"]
    drivers = {}
    for cell in module["cells"].values():
        if cell["type"] == "$scopeinfo" or "DFF" in cell["type"]:
            continue
        wires = cell["connections"]
        out, = wires["Y"]
        drivers[out] = [k for role, pins in wires.items() if role != "Y" for k in pins]

    @cache
    def roots(wire):
        if wire not in drivers:
            return {wire}
        return set().union(*(roots(p) for p in drivers[wire]))

    forward = params["MODE"] in (2, 4) and params["EMPTY"] == 2
    reverse = params["MODE"] in (1, 4) and params["FULL"] == 1
    for a, b, connected in [
        ("src_data", "dst_data", forward), ("src_valid", "dst_valid", forward),
        ("dst_ready", "src_ready", reverse),
    ]:
        for i, (src, dst) in enumerate(zip(ports[a]["bits"], ports[b]["bits"], strict=True)):
            equal(src in roots(dst), connected, (a, b, i, params))
    return dict(forward=forward, reverse=reverse)


def hardware(work, top, params, art, rows):
    inputs, outputs = ports(top, params)
    stimuli, expected_pins = [], []
    for row in rows:
        for clk, phase in enumerate(("before", "expect")):
            pins = dict(row["inputs"], clk=clk)
            stimuli.append("".join(word(pins[p], w) for p, w in inputs.items()))
            expected_pins.append([word(row[phase][p], w) for p, w in outputs.items()]
                                 if phase in row else None)
    (work / "rows.txt").write_text("\n".join(stimuli) + "\n")
    (work / "bench.v").write_text(bench(inputs, outputs, top, len(stimuli)))
    report = {}
    for fmt, read in FORMATS.items():
        source = "design." + fmt
        (work / source).write_text(art[fmt])
        call(work, "yosys", "-qp",
             f"{read} {source}; hierarchy -check -top {top}; proc; check -assert; "
             "write_verilog -noattr raw.v; synth -flatten -noabc; check -assert; "
             "scc -expect 0; write_json cells.json; write_verilog -noattr netlist.v")
        dut = json.loads((work / "cells.json").read_bytes())["modules"][top]
        check_ports(dut, inputs, outputs)
        report[fmt] = logic(dut) | paths(dut, params)
        for path in (source if fmt in ("v", "sv") else "raw.v", "netlist.v"):
            for index, (want, got) in enumerate(zip(expected_pins, simulate(work, path, top), strict=True)):
                if want is not None:
                    equal(got.split(), want, (top, params, fmt, path, index // 2 + 1, index % 2))
    return report


def identities(art, top, params):
    definitions = art["ir"]["definitions"]
    cells = definitions[top]["instances"]
    gate = definitions[cells["gate"]["definition"]]
    ram = definitions[cells["line"]["definition"]]
    payload = gate["type_parameters"]["T"]
    equal(payload, ram["type_parameters"]["T"], "queue payload")
    equal(payload["name"], "sint" if top == "motion" else "Order", top)
    bank = ram["memories"]["cells"]
    equal((bank["width"], bank["depth"], bank["read"]["mode"]),
          (params.get("W", 8), params["D"], "read_new"), top)
    if top == "relay":
        for unit in (gate, ram):
            for name in ("src_data", "dst_data"):
                equal(unit["signals"][name]["layout"], payload, name)
        equal(ram["signals"]["front"]["layout"], payload, "registered head")
    return payload["name"]


def faults(run, req, good, text):
    def edited(old, new):
        return dict(req, overlays={"/project/relay.xdl": edit(text, old, new)})

    same_shape = edit(text, "    interface Command",
                      "    struct Other { tag: uint[3], enable: bit, mask: uint[4] }\n    interface Command")
    foreign = edit(same_shape, "cut[T = Order", "cut[T = Other")
    checks = [
        ("name", dict(req, overlays={"/project/relay.xdl": foreign}), "E_TYPE"),
        ("root", dict(req, library_roots=[]), "E_IMPORT"),
        ("payload", edited("cut[T = Order", "cut[T = uint[8]"), "E_TYPE"),
        ("stall", edited("let execute = line.dst.valid & dst.ready",
                         "let execute = line.dst.valid"), "E_MISMATCH"),
    ]
    for setting, value in (("MODE", 5), ("D", 0), ("EMPTY", 3), ("FULL", 3)):
        bad = dict(req, params=dict(req["params"], **{setting: value}))
        checks.append((setting, bad, "E_PARAM" if setting == "D" else "E_CONSTRAINT"))
    report = {}
    for name, bad, code in checks:
        cold, = session(run, [bad], 1)
        start, refused, fixed = session(run, [req, bad, req], 1)
        for reply in (start, fixed):
            require(reply["ok"] and reply["trace"] == good["trace"] and
                    reply["artifacts"] == good["artifacts"], name)
        error = refused["diagnostic"]
        equal(error, cold["diagnostic"], name)
        equal(error["code"], code, name)
        where = error["primary"]
        result = dict(code=code, source=where["file"], line=where["line"])
        if code == "E_MISMATCH":
            event = error["event"]
            fields = ("index", "signal", "expected", "actual")
            equal(tuple(event[k] for k in fields), (4, "lines", 0, 3), name)
            equal(refused["trace"], good["trace"][:3], "stall prefix")
            result.update({k: event[k] for k in fields})
        report[name] = result
    return report


def check(work, compiler, lib, static, top, params, plain=False):
    rows, stats = vectors(top, params)
    if top == "relay" and params == DEFAULT:
        short = list(map(json.loads, (HERE / "short.jsonl").read_text().splitlines()))
        equal(short, rows[:16], "short relay example")
    name = top + ".xdl"
    root = Path("stdlib") if plain and not (lib / "std").is_dir() else lib
    source = ((HERE / "plain" if plain else HERE) / name).read_text()
    if not plain and (root / "std/stream.xdl").is_file():
        source = edit(source, "import trial.queue", "import std.stream as queue")
    copytree(root, work / "lib")
    (work / name).write_text(source)
    write_rows(work, rows, "samples.jsonl")
    req = dict(version=1, top=name, params={} if plain else params, library_roots=["lib"],
               sim="samples.jsonl", emit=[*FORMATS, "ir"])
    run = isolated_run(work, compiler, runtime=() if static else RUNTIME)
    good, = session(run, [req])
    require(good["ok"] and good["trace"] == expected(rows), (top, params, good.get("diagnostic")))
    if static:
        native, = session(run, [dict(req, engine="orc")])
        want = expected(rows)
        want[-1]["engine"] = "orc"
        require(native["ok"] and native["trace"] == want, (top, params, native.get("diagnostic")))
    report = dict(top=top, params=params, samples=len(rows), traffic=stats)
    if not plain:
        report["type"] = identities(good["artifacts"], top, params)
        if top == "relay" and params == DEFAULT:
            report["faults"] = faults(run, req, good, source)
    else:
        report["type"] = "packed"
    report["hardware"] = hardware(work, top, params, good["artifacts"], rows)
    return report


def configurations():
    for top in ("motion", "relay"):
        yield top, DEFAULT, True
        yield top, DEFAULT, False
    for mode in (1, 2, 3, 4):
        yield "motion", dict(MODE=mode, D=1, EMPTY=2, FULL=1, W=1), False
    for empty, full in ((1, 2), (2, 2), (1, 1), (2, 1)):
        yield "relay", dict(MODE=4, D=5, EMPTY=empty, FULL=full), False
    yield "motion", dict(MODE=1, D=2, EMPTY=1, FULL=1, W=17), False


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--library-root", type=Path, default=HERE / "lib")
    parser.add_argument("--static-orc", action="store_true")
    args = parser.parse_args()
    for case in configurations():
        with TemporaryDirectory() as tmp:
            report = check(Path(tmp), args.compiler.resolve(strict=True), args.library_root,
                           args.static_orc, *case)
            print(json.dumps(report, sort_keys=True), flush=True)
