"""Check generated and handwritten frame transports in an isolated project."""
import argparse
import json
from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from experiments.stage78lang.replay import call, require, word
from experiments.stage92.mask.clients import edit
from experiments.stage132.score.hardware import hardware
from experiments.stage141events.__main__ import sandbox
from .oracle import HERE, MODES, OUTPUTS, encode, inputs, suite
from ..rejections import audit


ROOT = HERE.parents[2]
APP = HERE.relative_to(ROOT)
LIBS = ["--library-root", "../../../stdlib", "--library-root", "../../stage168/lib",
        "--library-root", "../../stage167/lib"]


def prepare(exe, work):
    root = work / "input"
    app = root / APP
    app.mkdir(parents=True)
    for pattern in ("*.json", "*.jsonl", "*.xdl", "*.toml"):
        for source in HERE.glob(pattern):
            if source.name != "results.json":
                copyfile(source, app/source.name)
    for path in ("stdlib/std", "experiments/stage167/lib", "experiments/stage168/lib", APP/"hand"):
        copytree(ROOT/path, root/path)
    (app/"generated").mkdir()
    box = sandbox(exe, root)
    box[-2] = "/case/" + str(APP)
    return app, box


def compile_chain(app, box, mode):
    file = mode + ".json"
    path = "generated/" + mode + ".xdl"
    cmd = [*box, "wiring"]
    choices = json.loads(call(app, *cmd, "plan", file, *LIBS))
    plan, = choices["candidates"]
    require(plan["choice"] == "chain", mode)
    source = call(app, *cmd, "emit", file, "chain", *LIBS)
    require(source == (HERE/path).read_text(), (mode, "stale generated XDL"))
    (app/path).write_text(source)
    checked = json.loads(call(app, *cmd, "check", file, path, *LIBS))
    require(set(plan["contract"]["checks"]) == set(checked["checked"]), mode)
    for key in ("estimate", "steps"):
        require(plan[key] == checked["chain"][key], (mode, key))
    stages = {s["name"]: s["state_bits"] for s in plan["steps"]}
    require(sum(stages.values()) == plan["estimate"]["state_bits"], stages)
    return dict(stages=stages, pins=len(checked["checked"]))


def command(box, mode, variant):
    src = "capture_cross.xdl" if mode == "cross" else "capture.xdl"
    return [*box, src, "--lib", "receiver.xdl", "--lib", f"{variant}/{mode}.xdl", *LIBS]


def matrix(app, box, manifest):
    report = json.loads(call(app, *box, "project", manifest, "--events", "--matrix"))
    require(report["order"] == list(MODES), report["order"])
    for mode, row in report["configs"].items():
        trace = row["units"]["@root"]["traces"]["frames"]
        require(trace["checked"] == trace["events"] == len(suite(mode)[0]), (mode, trace))


def faults(app, box):
    errors = {}
    for name, source, original, modified, signal in (
        ("tail", "generated/direct.xdl", "last = last,", "last = 0,", "final_item"),
        ("alias", "capture.xdl", "next held = side", "next held = samples[0]", "echo"),
        ("early", "receiver.xdl", "(valid & take)", "(valid & (take | tail))", "frame_sum"),
    ):
        file = app/source
        correct = file.read_text()
        file.write_text(edit(correct, original, modified))
        err = json.loads(call(app, *box, "project", "xdl.toml", "--events", "--matrix", fails=True))
        require(err["code"] == "E_MISMATCH" and err["config"] == "direct", err)
        event = err["diagnostic"]["event"]
        require(event["signal"] == signal, event)
        errors[name] = {k: event[k] for k in ("index", "signal", "expected", "actual")}
        if name == "alias":
            direct = command(box, "direct", "generated")[len(box):]
            diag = call(app, *box, "wiring", "check", "side.json", *direct, fails=True)
            require("capture.held" in diag and '"side"' in diag, diag)
        if name == "tail":
            diag = call(app, *box, "wiring", "check", "direct.json", source, *LIBS, fails=True)
            require("frame_path.pick.last" in diag, diag)
        file.write_text(correct)
        matrix(app, box, "xdl.toml")
    errors["contracts"] = audit(app, box, LIBS)
    return errors


def ready_path(work, case, fmt, top):
    # Trace a real combinational dependency, not a parameter value or depth hint.
    paths = set(top["ports"]["take"]["bits"])
    while True:
        size = len(paths)
        for cell in top["cells"].values():
            wires = cell["connections"]
            if cell["type"] == "$scopeinfo" or "DFF" in cell["type"]:
                continue
            if any(paths.intersection(bits) for k, bits in wires.items() if k != "Y"):
                paths.update(wires["Y"])
        if len(paths) == size:
            break
    depends = bool(paths.intersection(top["ports"]["ready"]["bits"]))
    require(depends == (case.name == "direct"), (case.name, fmt, "reverse path", depends))


def run(work, exe, engine, synth):
    app, box = prepare(exe, work)
    plans = {m: compile_chain(app, box, m) for m in MODES}
    result = dict(paths=plans, faults=faults(app, box))
    costs = {}
    sibling = None
    for variant, manifest in (("hand", "baseline.toml"), ("generated", "xdl.toml")):
        matrix(app, box, manifest)
        for mode, options in MODES.items():
            cmd = command(box, mode, variant)
            rows, history = suite(mode)
            require(encode(rows) == (app/f"{mode}.jsonl").read_text(), (mode, "stale stimuli"))
            call(app, *box, "wiring", "check", "side.json", *cmd[len(box):])
            data = call(app, *cmd, "--engine", engine, "--events", f"{mode}.jsonl")
            trace = list(map(json.loads, data.splitlines()))
            require(trace.pop() == dict(engine=engine, status="ok", events=len(rows), checked=len(rows)),
                    (engine, mode))
            for i, (actual, row) in enumerate(zip(trace, rows, strict=True), 1):
                require(actual == dict(event=i, after=row["expect"]), (mode, i, actual))
            # All four calendars begin with the same 16 uninterrupted clocks.
            echoes = [r["after"]["echo"] for r in trace[2:34]]
            if sibling is None:
                sibling = echoes
            require(echoes == sibling, (variant, mode, "independent branch changed"))
            usage = json.loads(call(app, *box, "resources", *cmd[len(box):]))["estimate"]
            bits = usage["state_bits"]
            require(bits == 16 + sum(plans[mode]["stages"].values()) <= options[-1], (mode, bits))
            results = dict(state_bits=bits, events=len(rows), history=history)
            require(plans[mode].setdefault("replay", results) == results, mode)
            if synth:
                cases = [(r["inputs"], {k: word(v, OUTPUTS[k]) for k, v in r["expect"].items()
                                        if v is not None}) for r in rows]
                case = SimpleNamespace(name=mode, top="capture", inputs=inputs(mode),
                                       outputs=OUTPUTS, rows=cases)
                stats = hardware(work, cmd, case, None, {}, inspect=ready_path)
                require(all(v["depth"] <= 30 for v in stats.values()), (mode, stats))
                require(costs.setdefault(mode, stats) == stats, (mode, costs[mode], stats))
    return result, costs


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("compiler", type=Path)
    p.add_argument("--jit", type=Path)
    p.add_argument("--simulation-only", action="store_true")
    options = p.parse_args()
    result = dict(engines=[])
    for exe, engine in ((options.compiler, "interpreter"), (options.jit, "orc")):
        if not exe:
            continue
        result["engines"].append(engine)
        with TemporaryDirectory() as d:
            observations, stats = run(Path(d), exe.resolve(strict=True), engine,
                                      engine == "interpreter" and not options.simulation_only)
        require(result.setdefault("observations", observations) == observations, "engine difference")
        if stats:
            result["costs"] = stats
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
