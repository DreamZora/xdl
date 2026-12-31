"""Replay the same sparse masks through the explicit and reusable circuits."""
import argparse
import json
from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory

from experiments.iteration.standalone import RUNTIME, isolated_run
from experiments.rtl_map.audit import require
from experiments.stage7a.runner import check_ports
from experiments.stage8c import bench
from experiments.stage8c.hardware import FILES
from experiments.syntax.verify_rtl import check_language, run, yosys_read
from experiments.stage13.hardware import logic
from experiments.stage96.runner import EMIT, session
from experiments.stage107.__main__ import expected, write_rows
from .traffic import exercise

HERE = Path(__file__).resolve().parent
CASES = [
    ("records", dict(A=2, B=3)), ("samples", dict(A=3, B=2, W=6)),
    ("records", dict(A=1, B=1)), ("samples", dict(A=1, B=4, W=1)),
    ("samples", dict(A=4, B=1, W=9)), ("records", dict(A=5, B=3)),
    ("records", dict(A=3, B=5)), ("samples", dict(A=2, B=3, W=65)),
]


def hardware(work, design, rows, art, fault=None):
    events = []
    for row in rows:
        if "before" in row:
            events.append((dict(row["inputs"], clk=0), row["before"]))
        events.append((dict(row["inputs"], clk=1), row["expect"]))
    bench.prepare(work, design, events, clock="clk")
    costs = {}
    for fmt, name in FILES.items():
        (work / name).write_text(art[fmt])
        if fmt in ("v", "sv"):
            check_language(work, fmt)
            load = f"{yosys_read(fmt)}; proc"
            source = name
            raw = "opt_clean; memory_collect; check -assert; write_json raw.json"
        else:
            load = f"read_rtlil {name}"
            source = "raw.v"
            raw = "splitnets; check -assert; write_json raw.json; write_verilog -noattr raw.v"
        # Split only internal wires for VVP. Wide repeated single-bit aliases
        # can otherwise dominate simulation. Confirm costs before and after.
        script = (
            f"{load}; hierarchy -check -top {design.top}; design -save original; "
            f"{raw}; design -load original; synth -top {design.top} -flatten -noabc; "
            "check -assert; scc -expect 0; select -assert-none t:$mem*; write_json mapped.json; "
            "splitnets; check -assert; write_json split.json; write_verilog -noattr split.v"
        )
        run(work, "yosys", "-q", "-p", script, timeout=90)
        for stage in ("raw", "mapped", "split"):
            module = json.loads((work / f"{stage}.json").read_text())["modules"][design.top]
            check_ports(module, design.inputs, design.outputs)
            if stage != "raw":
                # Adapt names only on the measured JSON for the ready-path probe.
                ports = module["ports"]
                ports.update(ready_in=ports["src_ready"], ready_out=ports["dst_ready"])
                if stage == "mapped":
                    costs[fmt] = logic(module)
                else:
                    require(logic(module) == costs[fmt], "split changed costs")
        if source == "raw.v":
            check_language(work, "v", "raw")
        check_language(work, "v", "split")
        bench.replay(work, design, events, source, fault)
        bench.replay(work, design, events, "split.v", fault)
    return costs


def layout(art, design, params, key):
    defs = art["ir"]["definitions"]
    parent = defs[design.top]
    name = parent["instances"]["packer"]["definition"]
    require(name.startswith(f"{key}$$repack$"), name)
    unit = defs[name]
    word = unit["type_parameters"]["T"]
    if design.top == "records":
        require(word["name"] == "Entry" and word["width"] == 9, word)
    else:
        require(word["type"] == f"sint[{params['W']}]", word)
    for pin, group, size in (("src_data", "Input", params["A"]),
                             ("dst_data", "Output", params["B"])):
        array = unit["signals"][pin]["layout"]
        require(array == parent["signals"][pin]["layout"], (array, pin))
        require(array["name"] == group and array["shape"] == [size], array)
        if design.top == "records":
            require(array["element_layout"] == word, array)
        else:
            require(array["element"] == word["type"], array)
    regs = {name: s["width"] for name, s in unit["signals"].items() if s["role"] == "register"}
    slots = params["A"] + params["B"] - 1
    require(regs == dict(count=slots.bit_length(), held=slots*word["width"], closed=1), regs)


def faults(work, exe, request, design, rows, replay_outputs):
    path = work / request["top"]
    body = path.read_text()
    if design.top == "records":
        want = (2, "after", "dst_last", 1, 0)
        wrong = body.replace("T = Entry", "T = uint[9]")
        # A caller must not suppress the end marker on an empty output.
        miswired = body.replace("        connect packer.dst -> dst", """        drive dst.valid = packer.dst.valid
        drive dst.keep = packer.dst.keep
        drive dst.data = packer.dst.data
        drive dst.last = packer.dst.last & (packer.dst.keep != 0)""").replace(
                "rst = rst)", "rst = rst, dst.ready = dst.ready)")
    else:
        want = (10, "after", "negatives", 0, 2)
        wrong = body.replace("T = sint[W]", "T = uint[W]")
        miswired = body.replace("packer.dst.valid & dst.ready", "packer.dst.valid")
    errors = {}
    for kind, source in (("wrong_type", wrong), ("fault", miswired)):
        bad = request | dict(overlays={str(path): source})
        check = {k: v for k, v in bad.items() if k != "sim"}
        good, built, rejected, restored = session(work, exe, [request, check, bad, request])
        cold, = session(work, exe, [bad])
        require(restored["ok"] and all(restored[k] == good[k] for k in ("artifacts", "trace")), kind)
        diag = rejected["diagnostic"]
        require(not rejected["ok"] and diag == cold["diagnostic"], diag)
        if kind == "wrong_type":
            require(diag["code"] == "E_TYPE" and not built["ok"], diag)
            errors[kind] = dict(code=diag["code"], primary=diag["primary"])
        else:
            require(built["ok"] and diag["code"] == "E_MISMATCH", diag)
            fail = diag["event"]
            first = tuple(fail[k] for k in ("index", "phase", "signal", "expected", "actual"))
            require(first == want, first)
            n, phase, signal, good_word, bad_word = want
            require(len(rejected["trace"]) == n-1, first)
            # Clock-level observation 1 is the first post-reset phase.
            witness = (2*n - (2 if phase == "before" else 1), signal, good_word, bad_word)
            if replay_outputs:
                hardware(work, design, rows[:n], built["artifacts"], witness)
            errors[kind] = first
    return errors


def verify(work, exe, key, top, params, representative, static, replay_outputs):
    design, rows, counts = exercise(top, **params)
    if representative:
        require(list(map(json.loads, (HERE / f"{top}.jsonl").read_text().splitlines()))
                == rows[:12], "example trace changed")
    write_rows(work, rows, "input.jsonl")
    report = dict(top=top, params=params, samples=len(rows), counts=counts)
    for plain in (True, False):
        filename = top + ".xum"
        body = (HERE / ("plain" if plain else "") / filename).read_text()
        if key == "std$stream":
            body = body.replace("import trial.flows", "import std.stream as flows")
        (work / filename).write_text(body)
        req = dict(version=1, top=filename, params=params, sim="input.jsonl", emit=EMIT,
                   libs=["bit_buffer.xum"] if plain else [], library_roots=[] if plain else ["lib"])
        first, again = session(work, exe, [req, req])
        require(first["ok"] and again["plan_reused"], first.get("diagnostic"))
        require(first["trace"] == again["trace"] == expected(rows), (top, params))
        art = first["artifacts"]
        require(art == again["artifacts"], "stale build")
        if not plain:
            layout(art, design, params, key)
            if representative:
                report["errors"] = faults(work, exe, req, design, rows, replay_outputs)
            isolated = isolated_run(work, exe, runtime=() if static else RUNTIME)
            args = [filename, "--library-root", "lib"]
            for name, value in params.items():
                args.extend(["-P", f"{name}={value}"])
            if representative:
                isolated(filename, "--emit", "sv", error="E_IMPORT")
                isolated(filename, "--library-root", "lib", "-P", "A=0", error="E_PARAM")
                for fmt in FILES:
                    require(b"repack" in isolated(*args, "--emit", fmt), fmt)
            for engine in (("interpreter", "orc") if static else ("interpreter",)):
                want = expected(rows)
                want[-1]["engine"] = engine
                result = isolated(*args, "--sim", "input.jsonl", "--engine", engine)
                require(list(map(json.loads, result.splitlines())) == want, (top, params, engine))
        if replay_outputs:
            report["plain" if plain else "typed"] = hardware(work, design, rows, art)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--library-root", type=Path, default=HERE / "lib")
    parser.add_argument("--static-orc", action="store_true")
    parser.add_argument("--simulation-only", action="store_true")
    args = parser.parse_args()
    root = args.library_root.resolve(strict=True)
    exe = args.compiler.resolve(strict=True)
    key = "std$stream" if (root / "std/stream.xum").is_file() else "trial$flows"
    with TemporaryDirectory() as directory:
        work = Path(directory)
        copytree(root, work / "lib")
        copyfile(HERE / "bit_buffer.xum", work / "bit_buffer.xum")
        for index, (top, params) in enumerate(CASES):
            result = verify(work, exe, key, top, params, index < 2, args.static_orc, not args.simulation_only)
            print(json.dumps(result, sort_keys=True), flush=True)
