"""Keep the predicted addresses, vendor images and native reader separate."""
import json

from ...evidence_output import save_report
from ...stage133bind.sandbox import libs
from ..td.reports import require
from ..tddata.boards import PILOT, OTHERS, RESERVE, FRESH, SERIAL
from ..tddata.__main__ import LABELS
from ..tdpins.compare import run


def compare(args, reader, src, out):
    groups = dict(initial=PILOT + OTHERS, reserve=RESERVE, fresh=FRESH, serial=SERIAL)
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
    for folder, names in zip(args.boards, (PILOT, OTHERS, RESERVE, FRESH, SERIAL), strict=True):
        for name in names:
            files = (folder/name/"td").resolve(strict=True)
            reader.extend(["--ro-bind", files/"design.pnl", "/plans/"+name])
            board_data.extend(["--ro-bind", files/"design.bit", "/images/"+name])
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
    exe = (args.kit/"xumi").resolve(strict=True)
    tool = ["--ro-bind", exe, "/xumi", *libs([exe]), "--chdir", "/tmp"]
    summary = dict(revision=(args.kit/"revision.txt").read_text().strip(), cases={}, checked=0)
    for i, case in enumerate(SERIAL):
        expected = json.loads((inspected/f"{i}.json").read_text())
        if not expected:
            summary["cases"][case] = dict(status="unobserved")
            continue
        options = [item for bit, _, _ in expected for item in ("--bit", str(bit))]
        image = (args.boards[-1]/case/"td/design.bit").resolve(strict=True)
        result = run([*tool, "--ro-bind", inspected/f"{i}.toml", "/data/device.toml",
                      "--ro-bind", image, "/image.bit", "/xumi", "device", "inspect",
                      "/data", "--image", "/image.bit", *options], out/f"native-{i}.log")
        require(result.returncode == 0, "inspection failed")
        receipt = json.loads(result.stdout)
        require(receipt["image"] == dict(bytes=image.stat().st_size, packets=1280, skipped=0,
                                         trimmed_bytes=0), "transport mismatch")
        errors = 0
        for (bit, value, actual), item in zip(expected, receipt["matches"], strict=True):
            require(item["bit"] == bit and item["sent"] and type(item["value"]) is bool, "bit query")
            require(item["value"] == actual, "independent decoder mismatch")
            errors += item["value"] != value
        summary["cases"][case] = dict(checked=len(expected), wrong=errors)
        summary["checked"] += len(expected)
    summary["wrong"] = sum(r.get("wrong", 0) for r in summary["cases"].values())
    serial = json.loads(verify.stdout)["groups"]["serial"]
    require((summary["checked"], summary["wrong"]) == (serial["bits"], serial["wrong"]), "totals")
    save_report(out/"native.json", json.dumps(summary, indent=2)+"\n")
