"""Keep the predicted addresses, vendor images and native reader separate."""
import json

from ...evidence_output import save_report
from ...stage133bind.sandbox import libs
from ..td.reports import require
from ..tddata.boards import PILOT, OTHERS, RESERVE, FRESH, SERIAL
from ..tddata.__main__ import LABELS
from ..tdpins.compare import run


def mount(args, reader, src, out, groups, folders):
    for name, obj in [("tables", LABELS), ("cases", groups)]:
        path = out / (name+".json")
        save_report(path, json.dumps(obj)+"\n")
        reader.extend(["--ro-bind", path, "/"+path.name])
    for name, origin in [("predict", "tddata/predict"), ("workloads", "tddata/workloads"),
                         ("transport", "tddata/native"), ("tiles", "tdroutes/tiles")]:
        reader.extend(["--ro-bind", src/(origin+".py"), "/"+name+".py"])
    reader.extend(["--ro-bind", args.relocate[0].resolve(), "/training",
                   "--ro-bind", args.fields.resolve(), "/fields.json",
                   "--ro-bind", src/"tdclock/fields.toml", "/part"])
    board_data = []
    for folder, names in folders:
        for name in names:
            files = (folder/name/"td").resolve(strict=True)
            reader.extend(["--ro-bind", files/"design.pnl", "/plans/"+name])
            board_data.extend(["--ro-bind", files/"design.bit", "/images/"+name])
    return board_data


def compare(args, reader, src, out):
    groups = dict(initial=PILOT + OTHERS, reserve=RESERVE, fresh=FRESH, serial=SERIAL)
    board_data = mount(args, reader, src, out, groups, zip(
        args.boards, (PILOT, OTHERS, RESERVE, FRESH, SERIAL), strict=True))
    predicted, inspected = out/"predicted", out/"inspected"
    predicted.mkdir()
    inspected.mkdir()
    command = ["/usr/bin/python3", "-SB", "/tiles.py"]
    prep = run([*reader, "--bind", predicted, "/predict", *command], out/"predict.log")
    require(prep.returncode == 0, "tile prediction failed")
    save_report(out/"plan.json", prep.stdout)
    verify = run([*reader, *board_data, "--ro-bind", predicted, "/predict",
                  "--bind", inspected, "/inspect", *command], out/"check.log")
    require(verify.returncode == 0, "tile replay failed")
    save_report(out/"report.json", verify.stdout)
    serial = json.loads(verify.stdout)["groups"]["serial"]
    inspect(args.kit, out, [(args.boards[-1], name) for name in SERIAL], serial)


def inspect(kit, out, cases, totals):
    inspected = out/"inspected"
    exe = (kit/"xumi").resolve(strict=True)
    tool = ["--ro-bind", exe, "/xumi", *libs([exe]), "--chdir", "/tmp"]
    summary = dict(revision=(kit/"revision.txt").read_text().strip(), cases={}, checked=0)
    for i, (folder, case) in enumerate(cases):
        expected = json.loads((inspected/f"{i}.json").read_text())
        if not expected:
            summary["cases"][case] = dict(status="unobserved")
            continue
        image = (folder/case/"td/design.bit").resolve(strict=True)

        def query(model, label, points):
            options = [item for bit, _, _ in points for item in ("--bit", str(bit))]
            return run([*tool, "--ro-bind", inspected/model, "/data/device.toml",
                        "--ro-bind", image, "/image.bit", "/xumi", "device", "inspect",
                        "/data", "--image", "/image.bit", *options], out/(label+".log"))

        if case.startswith("hand_blink/") and "wrong_top" not in summary:
            bad = query("wrong-top.toml", "wrong-top", expected[:1])
            require(bad.returncode == 1 and not bad.stdout and
                    "E_DEVICE_INSPECT: /image.bit: invalid or truncated frame 0 at byte 301"
                    in bad.stderr, "lost top mismatch")
            summary["wrong_top"] = case
        errors = 0
        # Two arguments per bit. Keep every bwrap invocation below its
        # argument cap, including the executable and all mount arguments.
        for start in range(0, len(expected), 3000):
            points = expected[start:start+3000]
            result = query(f"{i}.toml", f"native-{i}-{start}", points)
            require(result.returncode == 0, "inspection failed")
            receipt = json.loads(result.stdout)
            require(receipt["image"] == dict(bytes=image.stat().st_size, packets=1280, skipped=0,
                                             trimmed_bytes=0), "transport mismatch")
            for (bit, value, actual), item in zip(points, receipt["matches"], strict=True):
                require(item["bit"] == bit and item["sent"] and type(item["value"]) is bool, "bit query")
                require(item["value"] == actual, "independent decoder mismatch")
                errors += item["value"] != value
        summary["cases"][case] = dict(checked=len(expected), wrong=errors)
        summary["checked"] += len(expected)
    summary["wrong"] = sum(r.get("wrong", 0) for r in summary["cases"].values())
    require((summary["checked"], summary["wrong"]) == (totals["bits"], totals["wrong"]), "totals")
    save_report(out/"native.json", json.dumps(summary, indent=2)+"\n")


def extend(args, reader, src, out):
    from ..tddata.boards import SELECTORS, SWITCHES

    reader.extend(["--ro-bind", src/"tdroutes/sources.py", "/sources.py"])
    if args.separate:
        reader.extend(["--ro-bind", src/"tdroutes/separate.py", "/separate.py"])
    command = ["/usr/bin/python3", "-SB", "/sources.py"]
    if args.conductors:
        extended, score, serial, switches = args.conductors
        groups = dict(training=PILOT+OTHERS+RESERVE+FRESH, held=SERIAL+SWITCHES, fresh=SELECTORS)
        folders = list(zip(args.learn, (PILOT, OTHERS, RESERVE, FRESH), strict=True))
        folders += [(serial, SERIAL), (switches, SWITCHES), (args.separate, SELECTORS)]
        if args.boundary:
            from ..tddata.boards import BOUNDARY
            groups["boundary"] = BOUNDARY
            folders.append((args.boundary, BOUNDARY))
        mount(args, reader, src, out, groups, folders)
        reader.extend(["--ro-bind", extended.resolve()/"fields", "/learned",
                       "--ro-bind", score.resolve()/"predicted", "/frozen",
                       "--ro-bind", score.resolve()/"inspected", "/checked",
                       "--ro-bind", src/"tdroutes/conductors.py", "/conductors.py"])
        result = run([*reader, "--bind", out, "/diagnosis", "/usr/bin/python3", "-SB", "/conductors.py"],
                     out/"conductors.log")
        require(result.returncode == 0, "conductor audit failed")
        save_report(out/"report.json", result.stdout)
        return
    if args.learn:
        groups = dict(initial=PILOT+OTHERS, reserve=RESERVE, fresh=FRESH)
        inputs = mount(args, reader, src, out, groups, zip(args.learn, (PILOT, OTHERS, RESERVE, FRESH),
                                                           strict=True))
        fields = out/"fields"
        fields.mkdir()
        if args.separate:
            reader.extend(["--ro-bind", args.separate.resolve()/"fields", "/learned"])
            command[-1] = "/separate.py"
        fit = run([*reader, *inputs, "--bind", fields, "/learn", *command], out/"learn.log")
        require(fit.returncode == 0, "selector calibration failed")
        save_report(out/"learn.json", fit.stdout)
        return

    model, serial, switches = args.challenge
    groups = dict(serial=SERIAL, hand=SWITCHES[:12], blink=SWITCHES[12:24], monitor=SWITCHES[24:])
    folders = [(serial, SERIAL), (switches, SWITCHES)]
    if args.separate:
        groups.update(new_hand=SELECTORS[:8], new_blink=SELECTORS[8:16], new_monitor=SELECTORS[16:])
        folders.append((args.separate, SELECTORS))
    inputs = mount(args, reader, src, out, groups, folders)
    predicted, inspected = out/"predicted", out/"inspected"
    predicted.mkdir()
    inspected.mkdir()
    reader.extend(["--ro-bind", model.resolve()/"fields", "/learned"])
    prep = run([*reader, "--bind", predicted, "/predict", *command], out/"predict.log")
    require(prep.returncode == 0, "selector prediction failed")
    save_report(out/"plan.json", prep.stdout)
    check = run([*reader, *inputs, "--ro-bind", predicted, "/predict", "--bind", inspected,
                 "/inspect", *command], out/"check.log")
    require(check.returncode == 0, "selector comparison failed")
    save_report(out/"report.json", check.stdout)
    inspect(args.kit, out, [(d, n) for d, group in folders for n in group], json.loads(check.stdout)["total"])
