"""Replay typed and packed image paths at their actual clock boundaries."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.rtl_map.audit import require
from experiments.stage5.runner import edit
from experiments.stage7a.runner import check_ports, invoke
from experiments.stage8c import bench
from experiments.stage8c.hardware import FILES, replay
from experiments.stage8c.simulation import trace
from experiments.stage13.cases import Case
from experiments.stage13.hardware import logic
from experiments.stage46a.hardware import measure
from experiments.stage96.runner import EMIT, session
from experiments.stage107.__main__ import expected, write_rows

from .traffic import calendar

HERE = Path(__file__).resolve().parent
LIB = HERE.parent / "lib"
SIZES = [(2, 3, 4, 4), (3, 5, 7, 2), (1, 1, 1, 2)]
PINS = "camera display rst src_data src_valid src_ready pause room consume row col present valid tile hit value negative"


def controls(work, compiler, samples, params):
    """The real stream.pipeline and stream.slot replay only local, released edges."""
    stage = (LIB / "trial/stage.xum").read_text()
    adapted = (HERE / "typed/async_slot.xum").read_text()
    require(stage.split("        reg ", 1)[1] == adapted.split("        reg ", 1)[1],
            "local reset adapter diverged from stream.stage")
    requests = []
    width = params["ROWS"] * params["COLS"] * params["W"]
    inputs = dict(clk=1, rst=1, pause=1, src_data=width, src_valid=1, dst_ready=1)
    outputs = dict(src_ready=1, dst_data=width, dst_valid=1)
    for side, rows in enumerate(samples, 1):
        name = f"side{side}.jsonl"
        write_rows(work, rows, name)
        settings = {k: v for k, v in params.items() if k != "D"}
        requests.append(dict(version=1, top=str(HERE / "local_flow.xum"), library_roots=[str(LIB)],
                             params=dict(settings, SIDE=side), sim=name, emit=EMIT))
    results = session(work, compiler, requests)
    for kind, rows, result in zip(("pipeline", "slot"), samples, results, strict=True):
        require(result["ok"] and result["trace"] == expected(rows), result.get("diagnostic"))
        art = result["artifacts"]
        graph = {key: {k: v["definition"] for k, v in unit.get("instances", {}).items()}
                 for key, unit in art["netmap"]["definitions"].items()}
        require(f"${kind}$" in graph["local_flow"]["unit"], graph)
        vectors = [(r["inputs"], r["expect"], r.get("before", r["expect"])) for r in rows]
        case = Case("local_flow", params, inputs, outputs, vectors)
        for fmt in FILES:
            cost = measure(work, case, graph, fmt, art[fmt], None)
            require(cost["flops"] == width + 1, (kind, fmt, cost))


def layout(art, typed, ROWS, COLS, W, D):
    width = ROWS * COLS * W
    defs = art["ir"]["definitions"]
    top = defs["scan"]
    inst = top["instances"]
    require(inst["capture"]["definition"] == inst["show"]["definition"], inst)
    slot = defs[inst["capture"]["definition"]]
    pick = defs[inst["cursor"]["definition"]]
    grid = dict(name="Grid", shape=[ROWS, COLS], element=f"sint[{W}]", width=width) if typed else None
    require(slot.get("type_parameters", {}).get("T") == grid, "wrong specialization")
    for module, pins in ((top, "src_data capture.dst_data show.dst_data tile"),
                         (slot, "src_data dst_data held"), (pick, "src_data")):
        for pin in pins.split():
            signal = module["signals"][pin]
            require(signal["width"] == width and signal.get("layout") == grid, signal)
    memory = top["memories"]["link$slots"]
    require((memory["width"], memory["depth"], memory["domain"], memory["read"]["mode"])
            == (width, D, "tx", "read_now"), memory)
    mapped = art["netmap"]["definitions"]
    for site, name in (("capture", "tx"), ("show", "rx")):
        require(mapped["scan"]["domains"][name]["reset"]["release_stages"] == 2, name)
        reset = mapped["scan"]["instances"][site]["pins"]["xumi$local$reset"]
        require(reset["references"] == [f"xumi${name}$reset"], reset)
        local = mapped[inst[site]["definition"]]["domains"]["local"]["reset"]
        require(local["mode"] == "async" and local["release_stages"] == 0, local)


def hardware(work, art, design, events, fault=None):
    bench.prepare(work, design, events)
    costs = {}
    for fmt, name in FILES.items():
        (work / name).write_text(art[fmt])
        replay(work, design, events, fmt, fault)
        if not fault:
            raw = json.loads((work / "raw.json").read_text())["modules"]["scan"]
            check_ports(raw, design.inputs, design.outputs)
            require(list(raw["ports"]) == PINS.split(), list(raw["ports"]))
            final = json.loads((work / "mapped.json").read_text())["modules"]["scan"]
            check_ports(final, design.inputs, design.outputs)
            costs[fmt] = logic(final)
    return costs


def edits(work, compiler, typed, req, design, events):
    main = (work / "scan.xum").read_text()
    pick = (work / "pick.xum").read_text()
    cases = [
        ("axes", "pick.xum", edit(pick, "Grid[ROWS, COLS]", "Grid[COLS, ROWS]"),
         "E_TYPE" if typed else (43, "value", 7, 12)),
        ("ignore_stall", "scan.xum", edit(main, "accept link(show.src.ready)", "accept link(1)"),
         (52, "src_ready", 0, 1)),
    ]
    if typed:
        mixed = "import trial.stream\n" + edit(main, "show = async_slot", "show = stream.slot")
        cases.append(("wrong_reset", "scan.xum", edit(mixed, "stop = 0, ", ""), "E_RESET"))
    result = {}
    for name, file, source, expected_fault in cases:
        bad = dict(req, overlays={str(work / file): source})
        check = {k: v for k, v in bad.items() if k != "events"}
        original, compiled, failed, restored = session(work, compiler, [req, check, bad, req])
        cold, = session(work, compiler, [bad])
        require(original["ok"] and restored["ok"] and all(
            original[k] == restored[k] for k in ("artifacts", "trace")), "undo changed outputs")
        error = failed["diagnostic"]
        require(not failed["ok"] and not cold["ok"] and error == cold["diagnostic"], error)
        if isinstance(expected_fault, str):
            require(not compiled["ok"] and compiled["diagnostic"] == error
                    and error["code"] == expected_fault, error)
            if name == "axes":
                require(error["primary"]["line"] == 30 and error["secondary"]["file"] == "pick.xum", error)
            else:
                require(error["instance"] == "scan.show" and "sync high(rst)" in error["message"], error)
            result[name] = dict(code=error["code"], location=error["primary"])
        else:
            require(compiled["ok"] and error["code"] == "E_MISMATCH", error)
            event = error["event"]
            require(tuple(event[k] for k in ("index", "signal", "expected", "actual")) == expected_fault, error)
            hardware(work, compiled["artifacts"], design, events[:expected_fault[0]], expected_fault)
            result[name] = expected_fault
    return result


def run(work, compiler, size):
    params = dict(zip(("ROWS", "COLS", "W", "D"), size, strict=True))
    design, events, samples, report = calendar(**params)
    report.update(params=params)
    controls(work, compiler, samples, params)
    write_rows(work, (dict(inputs=p, expect=e) for p, e in events), "events.jsonl")
    req = dict(version=1, top="scan.xum", libs=["async_slot.xum", "pick.xum"],
               library_roots=[str(LIB)], params=params, emit=EMIT, events="events.jsonl")
    for kind in ("plain", "typed"):
        for name in (req["top"], *req["libs"]):
            (work / name).write_text((HERE / kind / name).read_text())
        typed = kind == "typed"
        if size == SIZES[0]:
            report[kind + "_errors"] = edits(work, compiler, typed, req, design, events)
        result, = session(work, compiler, [req])
        require(result["ok"], result.get("diagnostic"))
        cmd = [compiler, req["top"], "--lib", req["libs"][0], "--lib", req["libs"][1]]
        for key, value in params.items():
            cmd.extend(["-P", f"{key}={value}"])
        trace(invoke(work, cmd, "--events", req["events"], "--known-bits"), design, events, True, None)
        art = result["artifacts"]
        layout(art, typed, **params)
        report[kind] = hardware(work, art, design, events)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    exe = parser.parse_args().compiler.resolve(strict=True)
    with TemporaryDirectory() as tmp:
        print(json.dumps([run(Path(tmp), exe, size) for size in SIZES], indent=2))
