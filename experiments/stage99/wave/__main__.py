"""Resolve a stalled frame marker from the first bad sample to its actual specialization."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage90debug.snapshot import ask, token
from experiments.stage90debug.wave import bindings, samples
from xumi_tools.coverage import require
from xumi_tools.trace import Graph

HERE = Path(__file__).resolve().parent
REPORT = HERE.parents[2] / "docs/measurements/stage-99/wave/results.json"
TOP, LEAF = "Capture.xum", "frame_mark.xum"
FORMATS = ("v", "sv", "rtlil", "gates")
LANES = {"a": "left", "b": "right"}


def inputs():
    # Pause exactly one transfer short of the first boundary, then drain at full rate.
    for word in [7, 3, 3, 0, 0, 3, 2, 7, 1, 0, 3] + [3]*30 + list(range(4))*30:
        yield dict(rst=word >> 2, valid_a=word >> 1 & 1, valid_b=word & 1)


def reference(params, faulty=False):
    """Use total accepted samples since reset, not the RTL counter transition."""
    totals = dict.fromkeys(LANES, 0)
    outputs = dict.fromkeys(["mark_a", "mark_b"], 0)
    phases, rows = [], []
    for i, pins in enumerate(inputs(), 1):
        row = {"inputs": pins}
        if i > 1:
            row["before"] = outputs.copy()
        for after in (0, 1):
            if i == 1 and not after:
                continue
            state = dict(clk=after, **pins)
            for lane, inst in LANES.items():
                valid = pins["valid_" + lane]
                period = params[lane.upper()]
                if after:
                    totals[lane] = 0 if pins["rst"] else totals[lane] + valid
                    mark = valid and totals[lane] % period == 0
                    if faulty:
                        mark = (totals[lane] - valid) % period == period - 1
                    outputs["mark_" + lane] = int(not pins["rst"] and mark)
                position = totals[lane] % period
                local = dict(valid=valid, position=position, last=int(position == period - 1),
                             pulse=outputs["mark_" + lane])
                state.update({inst + "." + k: v for k, v in local.items()})
            phases.append({"Capture." + k: v for k, v in (state | outputs).items()})
        row["expect"] = outputs.copy()
        rows.append(row)
    return rows, phases


def run(root, *args, failed=False):
    proc = subprocess.run(args, cwd=root, capture_output=True, text=True, timeout=20)
    require(proc.returncode == int(failed), (args, proc.returncode, proc.stdout, proc.stderr))
    return proc


def hardware(root, exe, artifacts, params, rows, phases, *, replacing):
    cmd = [exe, TOP, "--lib", LEAF, "-P", f"A={params['A']}", "-P", f"B={params['B']}",
           "--verify-map", "map.json"]
    for fmt in FORMATS:
        cmd.extend(["--verify-" + fmt, "design." + fmt])
    mapping = artifacts["netmap"]
    def reject(error):
        rejected = run(root, *cmd, failed=True)
        require(not rejected.stdout and error + ":" in rejected.stderr, rejected.stderr)

    if replacing:
        reject("E_STALE_MAP")
    (root / "map.json").write_text(json.dumps(mapping))
    if replacing:
        reject("E_STALE_RTL")
    for fmt in FORMATS:
        (root / ("design." + fmt)).write_text(artifacts[fmt])
    checked = json.loads(run(root, *cmd).stdout)
    require(checked["ok"] and set(checked["verified"]) == {"map", *FORMATS}, checked)

    requested = bindings(mapping, phases[0])
    (root / "inputs.mem").write_text("".join(
        "{rst}{valid_a}{valid_b}\n".format(**row["inputs"]) for row in rows))
    fourth = {}
    for fmt in FORMATS:
        design = "design." + fmt
        if fmt in ("gates", "rtlil"):
            run(root, "yosys", "-q", "-p", f"read_rtlil {design}; hierarchy -check -top Capture; "
                "check -assert; write_verilog -noattr net.v")
            design = "net.v"
        mode = "-g2012" if fmt == "sv" else "-g2005"
        run(root, "iverilog", mode, "-tnull", design)
        run(root, "iverilog", mode, "-o", "sim", f"-DSAMPLES={len(rows)}", design, HERE / "tb.v")
        run(root, "vvp", "sim")
        with (root / "wave.vcd").open() as data:
            states = samples(data, requested, len(rows))
            for i, (got, expected) in enumerate(zip(states, phases, strict=True)):
                require(got == expected, (fmt, i, got, expected))
                if fmt == "v" and i in (5, 6):
                    fourth["fourth_before" if i == 5 else "fourth_after"] = got
    return dict(formats=list(FORMATS), samples=len(rows), phases=len(phases),
                signals=len(requested), **fourth)


def location(root, artifacts, event, faulty):
    ir, mapping = artifacts["ir"], artifacts["netmap"]
    trace = Graph(ir, mapping).trace(event["signal"], event["index"], event["phase"],
                                     edge="rising", history=0)
    lane = event["signal"][-1]
    child = LANES[lane]
    path = "Capture." + child
    rows = {row["path"]: row for row in trace["rows"]}
    output = rows["Capture." + event["signal"]]
    mark = rows[path + ".mark"]
    pulse = rows[path + ".pulse"]
    last = rows[path + ".last"]
    require(mark["parent"] == output["id"] and pulse["parent"] == mark["id"]
            and last["phase"] == "before" and pulse["phase"] == "after"
            and last["parent"] == pulse["id"] and ((path + ".valid" in rows) != faulty), trace)
    instance = mapping["definitions"]["Capture"]["instances"][child]
    unit = mapping["definitions"][pulse["definition"]]
    require(instance["definition"] == pulse["definition"] and unit["parameters"] == {"N": 3}
            and token((root / TOP).read_text(), instance["source"]) == child, instance)
    drive = unit["signals"]["pulse"]["drivers"]["next"]
    require(token((root / LEAF).read_text(), drive["source"]) == ("last" if faulty else "&")
            and unit["source"] == LEAF, drive)
    for fmt in ("v", "sv"):
        expected = "last" if faulty else "(valid & last)"
        require(token(artifacts[fmt], drive[fmt]) == expected, (fmt, drive))
    for fmt in ("gates", "rtlil"):
        span = drive[fmt]
        cell = artifacts[fmt].splitlines()[span["line"]-1:span["end_line"]]
        require("  cell " in cell[0] and r"    connect \Q \pulse" in cell, cell)
    return dict(path=path, call=instance["source"], definition=pulse["definition"],
                parameters=unit["parameters"], driver=drive)


def capture(root, exe, params):
    rows, correct = reference(params)
    (root / "rows.jsonl").write_text("".join(json.dumps(row)+"\n" for row in rows))
    (root / TOP).write_text((HERE / TOP).read_text())
    repaired = (HERE / LEAF).read_text()
    (root / LEAF).write_text(repaired.replace("valid & last", "last"))
    request = dict(version=1, top=TOP, libs=[LEAF], params=params, emit=["ir", "netmap", *FORMATS])
    simulation = dict(request, sim="rows.jsonl", capture=True)
    bad = ask(root, exe, simulation, "E_MISMATCH")
    diagnostic = bad["diagnostic"]
    event = diagnostic["event"]
    lane = "a" if params["A"] == 3 else "b"
    require(event == dict(index=4, phase="after", kind="sample", signal="mark_" + lane,
                          expected=0, actual=1, inputs=rows[3]["inputs"])
            and diagnostic["primary"]["file"] == TOP
            and diagnostic["primary"]["line"] == (8 if lane == "a" else 9)
            and diagnostic["params"] == params and diagnostic["secondary"]["line"] == 4, diagnostic)
    bundle = root / "failure.json"
    bundle.write_text(json.dumps(bad["bundle"]))
    replay = [exe, "--replay-bundle", bundle]
    require(json.loads(run(root, *replay, "--verify-files").stdout)["reproduced"], diagnostic)

    report = dict(diagnostic=diagnostic)
    for faulty in (True, False):
        if faulty:
            artifacts = ask(root, exe, request)["artifacts"]
            _, phases = reference(params, faulty=True)
        else:
            (root / LEAF).write_text(repaired)
            fixed = ask(root, exe, simulation)
            require("bundle" not in fixed and fixed["trace"][-1]["checked"] == len(rows), fixed)
            artifacts = fixed["artifacts"]
            phases = correct
        wave = hardware(root, exe, artifacts, params, rows, phases, replacing=not faulty)
        point = location(root, artifacts, event, faulty)
        report["fault" if faulty else "repair"] = dict(location=point, wave=wave)

    stale = json.loads(run(root, *replay, "--verify-files", failed=True).stdout)
    require(stale["diagnostic"]["code"] == "E_STALE", stale)
    with TemporaryDirectory() as empty:
        offline = json.loads(run(empty, *replay).stdout)
        require(offline["reproduced"] and offline["diagnostic"] == diagnostic
                and not list(Path(empty).iterdir()), offline)
    report["reproduced_offline"] = True
    report["rejected"] = ["E_STALE_MAP", "E_STALE_RTL", "E_STALE"]
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory() as work:
        reports = [capture(Path(work), args.compiler.resolve(strict=True), dict(A=a, B=b))
                   for a, b in ((3, 5), (5, 3))]
    if args.check:
        # Preserve the exact archived positions and vectors under the renamed top.
        for report in reports:
            location = report["diagnostic"]["primary"]
            require(location["file"] == TOP, location)
            location["file"] = "Capture.xdl"
        require(reports == json.loads(REPORT.read_text()), "wave or diagnostics changed")
    print(json.dumps(reports, indent=2))
