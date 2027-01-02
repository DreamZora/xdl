"""Private driver for the full-grid routing comparison."""
import json

from ...evidence_output import save_report
from ..td.reports import require
from ..tddata.boards import PILOT, OTHERS, RESERVE, FRESH, SERIAL, SWITCHES, SELECTORS, BOUNDARY, ROUTING
from ..tdpins.compare import run
from .board_check import inspect, mount


def coverage(args, reader, src, out):
    measured, controls, constants = args.coverage
    for name in ("coverage", "separate", "sources"):
        reader.extend(["--ro-bind", src/f"tdroutes/{name}.py", f"/{name}.py"])
    reader.extend(["--ro-bind", measured.resolve()/"fields", "/learned",
                   "--ro-bind", controls.resolve(), "/controls.json",
                   "--ro-bind", constants.resolve(), "/constants.json"])
    cmd = ["/usr/bin/python3", "-SB", "/coverage.py"]
    if args.columns:
        reader.extend(["--ro-bind", src/"tdroutes/columns.py", "/columns.py",
                       "--ro-bind", args.columns.resolve()/"model/inferred.json", "/inferred.json"])
        cmd[-1] = "/columns.py"
    if args.learn:
        if args.idle:
            reader.extend(["--ro-bind", src/"tdroutes/idle.py", "/idle.py"])
        if args.ownership:
            reader.extend(["--ro-bind", src/"tdroutes/idle.py", "/ownership.py"])
        groups = dict(training=PILOT+OTHERS+RESERVE+FRESH)
        inputs = mount(args, reader, src, out, groups, zip(
            args.learn, (PILOT, OTHERS, RESERVE, FRESH), strict=True))
        model = out/"model"
        model.mkdir()
        result = run([*reader, *inputs, "--bind", model, "/model", *cmd], out/"learn.log")
        require(result.returncode == 0, "field extraction failed")
        save_report(out/"learn.json", result.stdout)
        return

    candidate, serial, switches = args.challenge
    folders = [(serial, SERIAL), (switches, SWITCHES), (args.separate, SELECTORS), (args.boundary, BOUNDARY)]
    groups = dict(original=SERIAL+SWITCHES, selectors=SELECTORS, boundary=BOUNDARY)
    if args.new_designs:
        groups["new"] = ROUTING
        folders.append((args.new_designs, ROUTING))
    if args.review:
        from ..tddata.boards import OWNERSHIP
        original, held = args.review
        groups["held"] = OWNERSHIP
        folders.append((held, OWNERSHIP))
    if args.alignment:
        from ..tddata.boards import SPECIAL
        model, fresh = args.alignment
        groups["special"] = SPECIAL
        folders.append((fresh,SPECIAL))
        reader.extend(["--ro-bind", model.resolve()/"model/alignment.json", "/alignment.json"])
    inputs = mount(args, reader, src, out, groups, folders)
    reader.extend(["--ro-bind", candidate.resolve()/"model", "/profiles"])
    if args.gaps:
        if args.taps:
            return clock_taps(args, reader, src, out, folders, inputs)
        for folder, cases in folders:
            for design in cases:
                inputs.extend(["--ro-bind", (folder/design/"sample.json").resolve(), "/stats/"+design])
                if args.trees:
                    inputs.extend(["--ro-bind", (folder/design/"td/clocks.rpt").resolve(), "/clocks/"+design])
        reader.extend(["--ro-bind", src/"tdroutes/gaps.py", "/gaps.py"])
        if args.trees:
            reader.extend(["--ro-bind", src/"tdroutes/trees.py", "/trees.py",
                           "--ro-bind", args.trees.resolve(), "/buffered"])
        script = "/trees.py" if args.trees else "/gaps.py"
        result = run([*reader, *inputs, "/usr/bin/python3", "-SB", script], out/"gaps.log")
        if result.stdout:
            save_report(out/"report.json", result.stdout)
        require(result.returncode == 0, "uncovered terminal analysis failed")
        return
    predicted, inspected = out/"predicted", out/"inspected"
    predicted.mkdir()
    inspected.mkdir()
    prep = run([*reader, "--bind", predicted, "/predict", *cmd], out/"predict.log")
    require(prep.returncode == 0, "grid prediction failed")
    save_report(out/"plan.json", prep.stdout)
    if args.review and not args.columns:
        reader.extend(["--ro-bind", original.resolve()/"predicted", "/previous",
                       "--ro-bind", original.resolve()/"inspected", "/received"])
    result = run([*reader, *inputs, "--ro-bind", predicted, "/predict", "--bind", inspected, "/inspect",
                  *cmd], out/"check.log")
    require(result.returncode == 0, "grid comparison failed")
    save_report(out/"report.json", result.stdout)
    inspect(args.kit, out, [(folder, case) for folder, group in folders for case in group],
            json.loads(result.stdout)["total"])


def clock_taps(args, reader, src, out, folders, inputs):
    from ..tdclock.lanes import pairs
    primary, rest = args.taps
    for name, module in dict(trees="tdroutes/trees", mesh="tdclock/mesh_check",
                             taps="tdclock/taps").items():
        reader.extend(["--ro-bind", src/(module+".py"), "/"+name+".py"])
    for key, (tile, pair) in pairs().items():
        if pair == "12":
            root = primary if key == "pair" else rest
            for mask in range(4):
                path = (root/f"{key}-{mask}"/"td").resolve(strict=True)
                for name in ("check.pnl", "design.bit"):
                    reader.extend(["--ro-bind", path/name, f"/samples/{tile}/{mask}/{name}"])
    for folder in sorted(args.trees.glob("*/*/td")):
        name = str(folder.parent.relative_to(args.trees))
        reader.extend(["--ro-bind", (folder/"design.pnl").resolve(), "/buffers/"+name])
        inputs.extend(["--ro-bind", (folder/"design.bit").resolve(), "/controls-bit/"+name])
    predicted, inspected = out/"predicted", out/"inspected"
    predicted.mkdir()
    inspected.mkdir()
    cmd = ["/usr/bin/python3", "-SB", "/taps.py"]
    planning = run([*reader, "--bind", predicted, "/predict", *cmd], out/"predict.log")
    if planning.stdout:
        save_report(out/"plan.json", planning.stdout)
    require(planning.returncode == 0, "tap prediction failed")
    verify = run([*reader, *inputs, "--ro-bind", predicted, "/predict",
                  "--bind", inspected, "/inspect", *cmd], out/"audit.log")
    if verify.stdout:
        save_report(out/"report.json", verify.stdout)
    require(verify.returncode == 0, "tap comparison failed")
    inspect(args.kit, out, [(folder, name) for folder, group in folders for name in group],
            json.loads(verify.stdout)["boards"])
