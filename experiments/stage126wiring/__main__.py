"""Replay wiring contracts inside Bubblewrap. The legacy CLI runs only on the host."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from experiments.example_history import ROOT as HISTORY
from experiments.iteration.standalone import isolated_run
from experiments.stage12d.layouts import WORDS, synthesize, vectors
from experiments.stage106.ports.__main__ import vectors as routes

HERE = Path(__file__).parent
FIXTURE = Path("experiments/stage91/composition/fixture")
ROOTS = ["--library-root", "blocks", "--library-root", "storage"]
BINDINGS = ["--library", "demo.pipe=blocks/demo/pipe.xdl",
            "--library", "parts.regbank=storage/parts/regbank.xdl"]


def replay(root, compiler, hardware):
    run = isolated_run(root, compiler)
    result = {"endpoints": {}, "layout_vectors": {}}

    def stage(folder, *names):
        for name in names:
            shutil.copyfile(Path(folder) / name, root / Path(name).name)

    def legacy(*args, reject=False):
        # Use identical relative paths, compiler and original contracts. No
        # legacy output supplies inputs to the isolated implementation.
        proc = subprocess.run([sys.executable, "-m", "xdl_tools", "wiring", *args],
                              cwd=root, env={**os.environ, "PYTHONPATH": str(Path.cwd())},
                              timeout=60, capture_output=True)
        if proc.returncode != int(reject) or (reject and proc.stdout):
            raise AssertionError((args, proc.stderr))
        return proc.stderr if reject else proc.stdout

    def check(count, contract, *design):
        args = ("check", contract, *design)
        actual = json.loads(run("wiring", *args))
        prior = json.loads(legacy(*args, "--compiler", compiler))
        if actual != prior or len(actual["checked"]) != count:
            raise AssertionError((args, prior, actual))
        result["endpoints"][contract] = count
        return actual

    def simulate(design, rows):
        rows = list(rows)
        data = "".join(json.dumps(row) + "\n" for row in rows)
        trace = run(*design, "--sim", "-", data=data.encode()).splitlines()
        expected = {"status": "ok", "engine": "interpreter", "samples": len(rows), "checked": len(rows)}
        if len(trace) != len(rows) + 1 or json.loads(trace[-1]) != expected:
            raise AssertionError((design, trace[-1]))
        return len(rows)

    stage("experiments/stage12d", "video.json", "mcu.json")
    stage(HISTORY / "examples", "video/VideoEdge.xdl", "window/Window.xdl", "elastic/next.xdl")
    check(32, "video.json", "VideoEdge.xdl", "--lib", "Window.xdl", "--lib", "next.xdl")
    layouts = {}
    for name, (group, fields) in WORDS.items():
        args = ("layout", group + ".json", name)
        text = layouts[name] = run("wiring", *args)
        if text != legacy(*args):
            raise AssertionError(f"{name}: generated XDL changed")
        (root / (name + ".xdl")).write_bytes(text)
        result["layout_vectors"][name] = simulate([name + ".xdl"], vectors(fields))
        if hardware:
            with TemporaryDirectory() as work:
                shutil.copyfile(root / (name + ".xdl"), Path(work) / (name + ".xdl"))
                result.setdefault("synthesized", {})[name] = synthesize(Path(work), compiler, name, fields)
    (root / "overlap.json").write_text('{"layouts":{"X":{"width":3,"fields":[["a",0,2],["b",1,2]]}}}')
    run("wiring", "layout", "overlap.json", "X", error="X/fields/1: b overlap")
    (root / "overlap.json").write_text('{"layouts":{},"layouts":{}}')
    run("wiring", "layout", "overlap.json", "X", error="duplicate key")
    if run("wiring", "layout", "video.json", "Pixel") != layouts["Pixel"]:
        raise AssertionError("layout recovery changed the output")

    for group in ("blocks", "storage"):
        shutil.copytree(FIXTURE / group, root / group)
    stage(FIXTURE, "Top.xdl")
    stage("experiments/stage92/wiring", "pipeline.json")
    check(16, "pipeline.json", "Top.xdl", *BINDINGS, "-P", "N=3", "-P", "W=3")
    stage("experiments/stage106/ports", "pair.json", "pair.xdl")
    design = ["pair.xdl", *ROOTS]
    direct = check(12, "pair.json", *design)
    run("wiring", "check", "pair.json", "pair.xdl", *ROOTS[:2], error="E_IMPORT")
    cross = {"top": "pair", "links": {"pair": [
        ["right", "x.a"], ["left", "y.a"], ["x.b", "north"], ["y.b", "south"]]}}
    (root / "cross.json").write_text(json.dumps(cross))
    file = root / "pair.xdl"
    original = file.read_text()
    result["pair_cycles"] = {"direct": simulate(design, routes("direct"))}
    for mode, old, new, at in [
        ("cross", "", "", "11:30-34"),
        ("alias", "left_word = left.data", "left_word = right.data", "11:31-35"),
        ("return", "left.ready = x.a.ready", "left.ready = y.a.ready", "17:30-37"),
    ]:
        contract = "cross.json" if mode == "cross" else "pair.json"
        if old:
            file.write_text(original.replace(old, new))
            result["pair_cycles"][mode] = simulate(design, routes(mode))
        args = ("check", contract, *design)
        error = legacy(*args, "--compiler", compiler, reject=True).decode().strip()
        if not error.startswith("E_WIRING:") or f"expression at pair.xdl:{at}" not in error:
            raise AssertionError(error)
        run("wiring", *args, error=error)
        file.write_text(original)
        if json.loads(run("wiring", "check", "pair.json", *design)) != direct:
            raise AssertionError(mode + ": recovery changed the report")

    fresh = Path("experiments/stage93/boundary/fresh")
    stage(fresh, "inspection.xdl")
    shutil.copytree(fresh / "lib", root / "lib")
    stage("experiments/stage106", "inspection.json")
    design = ["inspection.xdl", "--library-root", "lib"]
    before = check(2, "inspection.json", *design)
    file = root / "inspection.xdl"
    original = file.read_text()
    file.write_text(original.replace("west.ack | ack_all", "east.ack | ack_all"))
    call = ("wiring", "check", "inspection.json", *design)
    run(*call, error="inspection.xdl:13:31-34: expected inspection.west.ack")
    file.write_text(original)
    if json.loads(run(*call)) != before:
        raise AssertionError("inspection: failed to recover")

    stage(HERE, "queue.json", "readout.json")
    stage("examples/sampling", "typed/readout.xdl", "typed/pick.xdl", "slot.xdl")
    readout = ["readout.xdl", "--lib", "pick.xdl", "--lib", "slot.xdl"]
    base = check(8, "readout.json", *readout)
    pick = root / "pick.xdl"
    original = pick.read_text()
    pick.write_text(original.replace("Grid[ROWS, COLS]", "Grid[COLS, ROWS]"))
    run("wiring", "check", "readout.json", *readout, error="E_TYPE")
    pick.write_text(original)
    if json.loads(run("wiring", "check", "readout.json", *readout)) != base:
        raise AssertionError("readout: failed to recover")
    stage("experiments/stage125/public/queue/typed", "queue.xdl", "slot.xdl")
    check(6, "queue.json", "queue.xdl", "--lib", "slot.xdl")
    stage("examples/storage", "rom.xdl", "rom.hex")
    (root / "rom.json").write_text('{"top":"Rom","checks":{"Rom.q":["drive",8,"value"]}}')
    run("wiring", "check", "rom.json", "rom.xdl", error="E_IMAGE")
    check(1, "rom.json", "rom.xdl", "--image", "CODE=rom.hex")
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("compiler", type=Path)
    cli.add_argument("--hardware", action="store_true", help="also audit every generated bit after host Yosys synthesis")
    args = cli.parse_args()
    with TemporaryDirectory() as temp:
        print(json.dumps(replay(Path(temp), args.compiler.resolve(strict=True), args.hardware), indent=2))
