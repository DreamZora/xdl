"""Independent recorder model, exact plan restoration and isolated V1 replay."""
import argparse
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from experiments.stage141events.__main__ import require, sandbox
from experiments.stage141hold.__main__ import compare, encode, events, run, trace

HERE = Path(__file__).resolve().parent
FORMATS = ["ir", "sv", "v", "rtlil", "gates", "timing"]


def frames(width=8, *, reverse=False, invert=False, alternate=False):
    codes = (5, 12) if alternate else (3, 9)
    result = 0
    for i in range(1, 74):
        pins = dict(rst=int(i in (1, 53)), save=int(i % 5 < 3), index=i % 2,
                    value=(i * 93 + (1 << (width - 1))) % (1 << width))
        row = dict(inputs=pins)
        if i > 1:
            row["before"] = dict(result=result)
        if pins["rst"]:
            result = 0
        elif bool(pins["save"]) != invert:
            code = codes[pins["index"]]
            data = pins["value"]
            result = (data * 16 + code) if reverse else (code * (1 << width) + data)
        yield dict(row, expect=dict(result=result))


def cases(root, engine):
    top = (HERE / "sample.xdl").read_text()
    reg = (HERE / "register.xdl").read_text()
    for name in ("sample.xdl", "lookup.xdl", "register.xdl", "code.hex", "alternate.hex"):
        copyfile(HERE / name, root / name)
    (root / "board.xdlt").write_text("timing for sample { clock clk = period(10ns) }\n")
    base = dict(version=1, top="sample.xdl", libs=["lookup.xdl", "register.xdl"],
                images=dict(CODE="code.hex"), engine=engine, emit=FORMATS, edit_history=True)
    adjusted = top.replace("code: uint[4], data: uint[W]", "data: uint[W], code: uint[4]")
    leaf = reg.replace("save ? item : prior", "save ? prior : item")
    changes = {
        "base": ({}, {}),
        "width": (dict(params=dict(W=9)), dict(width=9)),
        "layout": (dict(overlays={"/case/sample.xdl": adjusted}), dict(reverse=True)),
        "logic": (dict(overlays={"/case/register.xdl": leaf}), dict(invert=True)),
        "image": (dict(images=dict(CODE="alternate.hex")), dict(alternate=True)),
    }
    jobs = {}
    for name, (delta, variant) in changes.items():
        frameset = list(frames(**variant))
        for mode in ("sim", "events"):
            rows = list(events(frameset)) if mode == "events" else frameset
            path = f"{name}-{mode}"
            (root / path).write_text(encode(rows))
            jobs[name, mode] = (base | delta | {mode: path}, trace(rows, mode, engine))
    return jobs


def check(root, compiler, engine, baseline):
    cmd = [*sandbox(compiler, root), "--session-v1"]
    jobs = cases(root, engine)
    a = jobs["base", "sim"][0]
    ae = jobs["base", "events"][0]
    width = jobs["width", "sim"][0]
    bad_type = a | dict(overlays={"/case/register.xdl":
                                    (root / "register.xdl").read_text().replace(
                                        "save ? item : prior", "save ? save : prior")})
    bad_image = a | dict(images=dict(CODE="invalid.hex"))
    (root / "invalid.hex").write_text("1\n10\n")
    expected_fault = width | dict(sim=a["sim"], capture=True)
    sequence = [
        a, a | dict(stream_trace=True), ae, ae,
        width, expected_fault, bad_type, bad_image, ae, a,
        jobs["layout", "sim"][0], a, jobs["logic", "sim"][0], a,
        jobs["image", "events"][0], a, a | dict(timing=["board.xdlt"]), a,
        width, jobs["image", "sim"][0], a,
    ]
    if baseline:
        for req in sequence:
            req.pop("edit_history", None)
    errors = {5: "E_MISMATCH", 6: "E_TYPE", 7: "E_IMAGE"}
    results = run(root, cmd, encode(sequence), 1)
    hits = 0
    names = {req[mode]: ref for (_, mode), (req, ref) in jobs.items()}
    for i, (req, reply) in enumerate(zip(sequence, results, strict=True)):
        cold, = run(root, cmd, encode([req]), int(i in errors))
        for field in ("artifacts", "trace", "diagnostic", "bundle"):
            require(reply.get(field) == cold.get(field), (i, field))
        if i in errors:
            diag = reply["diagnostic"]
            require(not reply["ok"] and diag["code"] == errors[i], (i, diag))
            if i == 5:
                require(diag["event"]["index"] == 2 and len(reply["trace"]) == 1, diag)
                replay = [*cmd[:-1], "--replay-bundle", "fault.json"]
                (root / "fault.json").write_text(json.dumps(reply["bundle"]))
                result, = run(root, replay, "")
                require(result["reproduced"], result)
            continue
        require(reply["ok"], (i, reply.get("diagnostic")))
        compare(reply["trace"], names[req.get("sim") or req["events"]])
        hits += int(reply["plan_reused"])
        if baseline:
            continue
        edit = reply["edit"]
        require(edit["engine"] == engine and edit["mode"] == ("events" if "events" in req else "sim"),
                (i, edit))
        source = ("undo" if i in (8, 11, 13, 15) else
                  "current" if i in (1, 3, 9, 16, 17) else "compiled")
        require(edit["plan"] == source and reply["plan_reused"] == (source != "compiled"), (i, edit))
        reuse = ("fresh" if engine != "orc" or source == "compiled" else
                 "decoded" if edit["mode"] == "events" else "packed")
        require(edit["inputs"] == reuse, (i, edit))
        delta = edit["changes"]
        if i == 4:
            require(delta["params"] == ["W"] and "sample.box" in delta["specializations"], delta)
        if i == 10:
            require(delta["sources"] == ["sample.xdl"] and "sample.item" in delta["layouts"]
                    and "sample.box" in delta["specializations"], delta)
        if i == 12:
            require(delta["sources"] == ["register.xdl"] and reply["reused"] == ["lookup"], delta)
        if i == 14:
            require(delta["images"] == ["CODE"] and reply["rebuilt"] == ["lookup", "sample"], delta)
        if i in (16, 17):
            require(reply["timing_rebound"] and not reply["rebuilt"], reply["rebuilt"])
    print(engine, "requests", len(sequence), "accepted", len(sequence)-len(errors), "plan hits", hits)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--orc", action="store_true")
    parser.add_argument("--baseline", action="store_true")
    args = parser.parse_args()
    for mode in ("interpreter", "orc") if args.orc else ("interpreter",):
        with TemporaryDirectory() as temp:
            check(Path(temp), args.compiler.resolve(strict=True), mode, args.baseline)
