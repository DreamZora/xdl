"""Check absolute receipt order, tag lifetimes and two independent station upgrades."""
import argparse
from difflib import SequenceMatcher
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from experiments.holdout import submitted
from experiments.constant_math.hold.checks import trace
from experiments.iteration.standalone import RUNTIME, isolated_run
from experiments.stage13.hardware import logic
from experiments.stage39c.hardware import bench, expected, pack
from experiments.stage78lang.replay import call, require
from experiments.stage91.widths.cost import FORMATS
from .oracle import generate, ports

HERE = Path(__file__).resolve().parent
CONFIGS = ((3, 5), (1, 1), (4, 9), (5, 6))
ARMS = ("plain", "library")


def replay_hw(work, case, artifacts, fault=None):
    (work / "tb.sv").write_text(bench(case))
    (work / "pins.txt").write_text("".join(pack(case.inputs, r["inputs"]) + "\n" for r in case.rows))
    reference = expected(case, case.rows)
    costs = {}
    for fmt, reader in FORMATS.items():
        file = "dut." + fmt
        (work / file).write_text(artifacts[fmt])
        if fmt in ("sv", "v"):
            call(work, "iverilog", "-g2012" if fmt == "sv" else "-g2005", "-tnull", file)
        call(work, "yosys", "-qp",
             f"{reader} {file}; hierarchy -check -top {case.top}; proc; check -assert; "
             "write_verilog -noattr raw.v; synth -flatten -noabc; check -assert; scc -expect 0; "
             "write_json net.json; write_verilog -noattr mapped.v")
        top = json.loads((work / "net.json").read_text())["modules"][case.top]
        costs[fmt] = logic(top)
        for rtl in (file if fmt in ("v", "sv") else "raw.v", "mapped.v"):
            call(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", rtl, "tb.sv")
            actual = call(work, "vvp", "sim").splitlines()
            require(len(actual) == len(reference), (rtl, len(actual), len(reference)))
            first = next((i for i, (a, b) in enumerate(zip(actual, reference)) if a != b), None)
            if not fault:
                require(first is None, (case.top, fmt, rtl, first))
            else:
                index, signal, old, new = fault
                at = (index - 1) * 2  # skip first before
                high = 0
                for name, size in case.outputs.items():
                    if name == signal:
                        break
                    high += size
                require(first == at and reference[at].split()[1][high] == str(old)
                        and actual[at].split()[1][high] == str(new), (fmt, rtl, first, fault))
    return costs


def edit_counts(draft, source):
    result = dict(added=0, removed=0)
    for flag, a, b, c, d in SequenceMatcher(None, source.splitlines(), draft.splitlines(),
                                             autojunk=False).get_opcodes():
        if flag != "equal":
            result["added"] += d - c
            result["removed"] += b - a
    return result


def check_shape(ir, case, lib, width, depth, typed):
    defs = ir.get("definitions", {case.top: ir})
    design = defs[case.top]
    sig = design["signals"]
    for direction, expected_pins in (("input", {"clk": 1} | case.inputs), ("output", case.outputs)):
        pins = sorted((s["at"]["line"], s["at"]["column"], name, s["width"])
                      for name, s in sig.items() if s["direction"] == direction)
        require([(n, w) for _, _, n, w in pins] == list(expected_pins.items()), pins)
    require(design["parameters"] == dict(D=depth, W=width), design["parameters"])
    if not lib:
        require(len(defs) == 1 and not design.get("instances"), "unexpected dependency")
        return
    require(set(design["instances"]) == {"book"}, design["instances"])
    book = defs[design["instances"]["book"]["definition"]]
    require(book["module"] == lib.replace(".", "$") + "$$reorder"
            and book["parameters"]["D"] == depth, book["module"])
    expected_width = width + int(typed)
    for name in ("rsp_data", "dst_data"):
        item = book["signals"][name]
        require(item["width"] == expected_width, item)
        if typed:
            fields = item["layout"]["fields"]
            require(item["layout"]["name"] == "Fee" and
                    [(f["name"], f["low"]) for f in fields] == [("flagged", width), ("amount", 0)], fields)


def request(run, obj, status=0):
    text = "".join(json.dumps(x) + "\n" for x in obj)
    return list(map(json.loads, run("--session-v1", data=text.encode(), status=status).splitlines()))


def exercise(work, opts, arm, depth, width, station, upgraded, public=False):
    top = "station" if station else "receipt"
    filename = top + ".xum"
    folder = submitted(HERE / "answers") / arm / "1" if upgraded else HERE / arm
    source = (folder / filename).read_text()
    inputs, outputs = ports(depth, width, station, upgraded)
    rows, counts = generate(depth, width, station=station, upgraded=upgraded, public=public)
    case = SimpleNamespace(rows=rows, inputs={n: w for n, w in inputs.items() if n != "clk"},
                           outputs=outputs, top=top)
    lib = None
    req = dict(version=1, top=filename, sim="inputs.jsonl", emit=["ir", *FORMATS])
    if arm == "library":
        lib = "std.stream" if opts.std else "trial.credit"
        if opts.std:
            source = source.replace("import trial.credit", "import std.stream as credit")
        copytree(opts.std or opts.trial, work / "lib")
        req["library_roots"] = ["lib"]
    if not public:
        req["params"] = dict(W=width, D=depth)
    (work / filename).write_text(source)
    (work / "inputs.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    runners = {"interpreter": isolated_run(work, opts.compiler, runtime=RUNTIME)}
    if opts.jit:
        runners["orc"] = isolated_run(work, opts.jit, runtime=())
    result = dict(arm=arm, top=top, edit=upgraded, public=public, d=depth, w=width,
                  samples=len(rows), counts=counts, engines=list(runners))
    for engine, run in runners.items():
        good, = request(run, [dict(req, engine=engine)])
        require(good["ok"], good)
        want = trace(case)
        want[-1]["engine"] = engine
        require(good["trace"] == want, (engine, "incorrect trace"))
        check_shape(good["artifacts"]["ir"], case, lib, width, depth, not station or upgraded)
    if upgraded:
        result["edits"] = edit_counts((folder / filename).read_text(), (HERE / arm / filename).read_text())
    if not public and not opts.simulation_only:
        result["hardware"] = replay_hw(work, case, good["artifacts"])
    if lib and top == "receipt" and (depth, width) == CONFIGS[0]:
        require(list(map(json.loads, (HERE / "short.jsonl").read_text().splitlines())) == rows[:12],
                "stale short example")
        mutations = {
            "wrong_label": ("rsp_tag = ticket", "rsp_tag = ticket ^ 1", (3, "ready_reply", 1, 0)),
            "early": ("dst.ready = pay", "dst.ready = pay | reply", (8, "room", 0, 1)),
        }
        for name, (before, after, fault) in mutations.items():
            require(source.count(before) == 1, name)
            mutation = {"/project/" + filename: source.replace(before, after)}
            for engine, run in runners.items():
                initial = dict(req, engine=engine)
                bad = dict(initial, overlays=mutation)
                first, err, final = request(run, [initial, bad, initial], 1)
                diagnostic = err["diagnostic"]
                event = diagnostic["event"]
                require(diagnostic["code"] == "E_MISMATCH" and event["phase"] == "after" and
                        tuple(event[k] for k in ("index", "signal", "expected", "actual")) == fault,
                        diagnostic)
                require(err["trace"] == first["trace"][:fault[0] - 1] and
                        final["trace"] == first["trace"] and final["artifacts"] == first["artifacts"], name)
            if not opts.simulation_only:
                build_only = dict(req, overlays=mutation)
                del build_only["sim"]
                broken, = request(run, [build_only])
                replay_hw(work, case, broken["artifacts"], fault)
            result[name] = fault
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("compiler", type=Path)
    p.add_argument("--jit", type=Path, help="static ORC compiler")
    p.add_argument("--simulation-only", action="store_true")
    roots = p.add_mutually_exclusive_group()
    roots.add_argument("--trial", type=Path, default=HERE.parent / "stage148credit/lib")
    roots.add_argument("--std", type=Path, help="exercise the installed std.stream")
    opts = p.parse_args()
    opts.compiler = opts.compiler.resolve(strict=True)
    if opts.jit:
        opts.jit = opts.jit.resolve(strict=True)
    for station, upgraded, public in ((False, False, False), (True, False, False),
                                       (True, True, True), (True, True, False)):
        for depth, width in (((5, 5),) if public else CONFIGS):
            for arm in ARMS:
                with TemporaryDirectory() as folder:
                    result = exercise(Path(folder), opts, arm, depth, width, station, upgraded, public)
                    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
