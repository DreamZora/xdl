"""Use identical pin vectors and synthesized checks for both payload declarations."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import require
from experiments.stage96.runner import EMIT, session
from experiments.stage107.__main__ import expected, hardware, write_rows
from .vectors import cases

HERE = Path(__file__).parent


def sources(top, generic):
    folder = HERE if generic else HERE / "explicit"
    suffixes = [""] if generic else (["_frame"] if top == "sample_log" else ["_opcode", "_port_id"])
    modules = [top] + [name + suffix for suffix in suffixes for name in ("choose", "capture")]
    return {name + ".xdl": (folder / (name + ".xdl")).read_text() for name in modules}


def assert_layouts(artifacts, top):
    defs = artifacts["ir"]["definitions"]
    paths = artifacts["netmap"]["paths"]
    ports = artifacts["signature"]["inputs"]
    payloads = ({"log": "primary"} if top == "sample_log"
                else {"address": "port_a", "lane_a": "cmd_a", "lane_b": "cmd_b"})
    expected_paths = {top}
    for name, pin in payloads.items():
        slot = top + "." + name
        for path, wires in ((slot, ["a", "b", "data", "saved", "pick.data"]),
                            (slot + ".pick", ["a", "b", "data"])):
            expected_paths.add(path)
            signals = defs[paths[path]]["signals"]
            for wire in wires:
                require(signals[wire]["layout"] == ports[pin]["layout"], (path, wire))
    require(set(paths) == expected_paths and set(paths.values()) == set(defs), paths)
    if top == "command_bank":
        for suffix in ("", ".pick"):
            left, right, address = (paths[f"{top}.{k}{suffix}"] for k in ("lane_a", "lane_b", "address"))
            require(left == right != address, paths)
    return len(defs)


def checked_session(work, exe, base, rows):
    first, hot = session(work, exe, [base, base])
    require(first["ok"], first.get("diagnostic"))
    require(hot["ok"] and not hot["rebuilt"] and hot["plan_reused"], "no plan hit")
    require(first["artifacts"] == hot["artifacts"] and first["trace"] == hot["trace"] == expected(rows),
            "unexpected snapshot or simulation")
    return first


def check_edit(work, exe, base, original, delta):
    changed, undo = session(work, exe, [base, delta, base])[1:]
    cold, = session(work, exe, [delta])
    for a, b in ((changed, cold), (undo, original)):
        for key in ("ok", "diagnostic", "trace", "artifacts"):
            require(a.get(key) == b.get(key), (base["top"], key))
    return changed


def faults(work, exe, base, files, original):
    top = base["top"]
    src = files[top]
    if top == "sample_log.xdl":
        # Lose signedness consistently across the hierarchy, without changing widths.
        overlays = {str(work / key): value.replace("sint[", "uint[")
                    for key, value in files.items() if "sint[" in value}
        changed = check_edit(work, exe, base, original, dict(base, overlays=overlays))
        error = changed["diagnostic"]
        event = error["event"]
        width = original["artifacts"]["signature"]["outputs"]["reading"]["width"] - 1
        require(error["code"] == "E_MISMATCH" and
                (event["index"], event["phase"], event["signal"], event["expected"], event["actual"])
                == ((2 << width) + 4, "after", "negative", 1, 0), error)
        yield "unsigned_reading", event
    else:
        rename = {str(work / key): text.replace("Arm", "Prime")
                  for key, text in files.items() if "Arm" in text}
        changed = check_edit(work, exe, base, original, dict(base, overlays=rename))
        require(changed["ok"] and changed["trace"] == original["trace"], "enum rename")
        paths = changed["artifacts"]["netmap"]["paths"]
        same = {paths["command_bank.address"], paths["command_bank.address.pick"]}
        require(same == set(changed["reused"]) and len(changed["rebuilt"]) == 3, changed["rebuilt"])
        assert_layouts(changed["artifacts"], "command_bank")
        yield "rename_operation", dict(files=sorted(Path(f).name for f in rename), rebuilt=3, reused=2)
        for key, change in (("wrong_type", src.replace("a = cmd_a", "a = port_a", 1)),
                            ("wrong_lane", src.replace("take_b = !swap", "take_b = swap"))):
            fault = dict(base, overlays={str(work / top): change})
            changed = check_edit(work, exe, base, original, fault)
            error = changed["diagnostic"]
            if key == "wrong_type":
                require(error["code"] == "E_TYPE" and "Opcode" in error["message"]
                        and error["secondary"]["line"] > 0, error)
                yield key, dict(code=error["code"], source=error["primary"])
            else:
                event = error["event"]
                require(error["code"] == "E_MISMATCH" and
                        (event["index"], event["phase"], event["signal"], event["expected"], event["actual"])
                        == (20, "after", "right", 1, 0), error)
                yield key, error["event"]


def run(work, exe, generic, top, width, inputs, outputs, rows):
    files = sources(top, generic)
    for name, src in files.items():
        (work / name).write_text(src)
    root, *libs = files
    write_rows(work, rows, "sim.jsonl")
    req = dict(version=1, top=root, libs=libs, emit=EMIT, sim="sim.jsonl")
    edits = {}
    if width == 4:
        wider = {str(work / name): src.replace("sint[3]", "sint[4]")
                 for name, src in files.items() if "sint[3]" in src}
        edits["files_to_widen"] = sorted(Path(f).name for f in wider)
        req_old = {k: v for k, v in req.items() if k != "sim"}
        old, = session(work, exe, [req_old])
        require(old["ok"], old.get("diagnostic"))
        if not generic:
            partial = dict(req_old, overlays={str(work / root): wider[str(work / root)]})
            failure = check_edit(work, exe, req_old, old, partial)
            require(failure["diagnostic"]["code"] == "E_TYPE", failure)
            edits["one_file_only"] = failure["diagnostic"]["code"]
        new = check_edit(work, exe, req_old, old, dict(req_old, overlays=wider))
        require(new["ok"] and new["artifacts"]["signature"]["outputs"]["reading"]["width"] == 5, new)
        edits["rebuilt"] = len(new["rebuilt"])
        for name, text in wider.items():
            Path(name).write_text(text)
            files[Path(name).name] = text
    first = checked_session(work, exe, req, rows)
    count = assert_layouts(first["artifacts"], top)
    edits.update(faults(work, exe, req, files, first))
    report, _ = hardware(work, exe, top, req, inputs, outputs, rows)
    report.update(definitions=count, files=len(files), edits=edits)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--baseline", type=Path, help="also compare the old compiler on the explicit code")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    reports = {}
    build_dir = Path.cwd() / "target"
    build_dir.mkdir(exist_ok=True)
    for top, width, *pins in cases():
        pair = {}
        for version in ("explicit", "generic"):
            with TemporaryDirectory(dir=build_dir) as tmp:
                pair[version] = run(Path(tmp), compiler, version == "generic", top, width, *pins)
        require(pair["generic"]["costs"] == pair["explicit"]["costs"], top)
        if args.baseline:
            with TemporaryDirectory(dir=build_dir) as tmp:
                old = run(Path(tmp), args.baseline.resolve(strict=True), False, top, width, *pins)
                require(old == pair["explicit"], (top, "explicit results changed"))
        reports[top + (str(width) if width else "")] = pair
    print(json.dumps(reports, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
