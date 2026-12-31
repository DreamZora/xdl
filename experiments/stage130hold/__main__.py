"""Replay the sealed calibration and console cases against a native Xumi binary."""
from experiments.holdout import submitted
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.iteration.standalone import isolated_run
from experiments.stage5.runner import edit
from experiments.stage78lang.replay import bench, call, compare, interpreter, require
from experiments.stage92.mask.replay import FORMATS, gate_cost, simulate
from experiments.stage96.runner import equal

from . import oracle

HERE = Path(__file__).resolve().parent


def binary(pins):
    return {name: int(bits, 2) for name, bits in pins.items()}


def probe(pins):
    values = {name: int(bits.replace("x", "0"), 2) for name, bits in pins.items()}
    for name in ("bank", "tap", "blank"):
        values[name + "_x"] = int("".join("1" if b == "x" else "0" for b in pins[name]), 2)
    return dict(values, clk=0, rst=0)


def layout(ir):
    fields = [dict(name="alarm", low=4, width=1, type="bit"),
              dict(name="trim", low=0, width=4, type="uint[4]")]
    cell = dict(fields=fields, name="Cell", width=5)
    for pin in [*"abcdef", "value", "center"]:
        equal(ir["signals"][pin]["layout"], cell, pin)
    for signal, name, shape in (("written", "Grid", [3, 2]), ("final_map", "Grid", [3, 2]),
                                ("columns", "Scan", [2, 3]), ("pair", "Window", [2, 1])):
        info = ir["signals"][signal]["layout"]
        equal((info["name"], info["shape"], info["element_layout"]), (name, shape, cell), signal)


def failure(error):
    location = error["primary"]
    result = dict(code=error["code"], line=location["line"], column=location["column"])
    if error["code"] == "E_MISMATCH":
        result.update((k, error["event"][k]) for k in ("index", "signal", "expected", "actual"))
    return result


def mutations(work, exe, source, rows):
    # Mount only the Xumi binary, its Linux runtime and the project inputs.
    work.mkdir()
    run = isolated_run(work, exe)

    def session(*requests, status):
        payload = "".join(json.dumps(item) + "\n" for item in requests).encode()
        replies = run("--session-v1", data=payload, status=status)
        return list(map(json.loads, replies.splitlines()))

    # Use the directly drivable subset for the native first-mismatch diagnostics.
    (work / "rows.jsonl").write_text("".join(
        json.dumps(dict(inputs=binary(i), expect=binary(o))) + "\n"
        for i, o in rows if all("x" not in word for word in i.values())))
    path = work / source.name
    path.write_text(source.read_text())
    req = dict(version=1, top=source.name, sim="rows.jsonl", emit=[*FORMATS, "ir"])
    if source.parent.name == "edit":
        starter, = session(req, status=1)
        equal(starter["diagnostic"]["code"], "E_MISMATCH", "starting circuit")
        return failure(starter["diagnostic"])
    good, = session(req, status=0)
    require(good["ok"], good.get("diagnostic"))
    # A changed declaration can be legal in isolation. It becomes invalid at
    # the slice/permutation which needs the original element/axis.
    static = {
        "oor": ("E_RANGE", 14, 41, "2"),
        "repeat": ("E_DUP", 16, 53, "1"),
        "shape": ("E_TYPE", 16, 50, "1"),
        "element": ("E_TYPE", 17, 28, "Window"),
    }
    results = {}
    for name, (before, after, kind) in oracle.FAULTS.items():
        changed = edit(path.read_text(), before, after)
        bad = dict(req, overlays={f"/project/{path.name}": changed})
        cold, = session(bad, status=1)
        initial, hot, restored = session(req, bad, req, status=1)
        for key in ("diagnostic", "trace", "artifacts"):
            equal(hot.get(key), cold.get(key), name + " cold vs. hot")
            for ok in (initial, restored):
                equal(ok.get(key), good.get(key), name + " restore")
        err = failure(hot["diagnostic"])
        if kind == "pins":
            equal(err["code"], "E_MISMATCH", name)
        else:
            code, line, col, token = static[name]
            equal(err, dict(code=code, line=line, column=col), name)
            end = hot["diagnostic"]["primary"]["end_column"]
            equal(changed.splitlines()[line-1][col-1:end-1], token, name)
        results[name] = err
    return results


def replay(work, exe, source, rows):
    cmd = [exe, source]
    top = source.stem
    inputs, outputs = [{p: len(w) for p, w in data.items()} for data in rows[0]]
    ir = json.loads(call(work, *cmd, "--emit", "ir"))
    if top == "calibration" and source.parent.name == "array":
        layout(ir)
    if top == "calibration":
        sim = [exe, source.parents[1] / "probe.xum", "--lib", source]
        vectors = [(probe(pins), want) for pins, want in rows]
    else:
        sim = cmd
        vectors = [(binary(pins), want) for pins, want in rows]
    observed = interpreter(work, sim, outputs, vectors)
    equal(compare(rows, observed), {}, f"{source} interpreter")
    (work / "bench.v").write_text(bench(inputs, outputs, top, len(rows)))
    (work / "rows.txt").write_text("".join("".join(p.values()) + "\n" for p, _ in rows))
    hardware = {}
    for fmt in FORMATS:
        costs, designs = gate_cost(work, cmd, top, fmt, inputs, outputs)
        equal(costs["flops"], 0, top)
        if top == "wiring":
            equal(costs["combinational"], 0, fmt)
        for design in designs:
            traces = [dict(zip(outputs, line.split(), strict=True))
                      for line in simulate(work, design, top)]
            equal(compare(rows, traces), {}, f"{source} {fmt} {design}")
        hardware[fmt] = costs
    return dict(ir_nodes=len(ir["nodes"]), hardware=hardware)


def check(exe, work):
    card = list(oracle.calibration())
    audio = list(oracle.console())
    wiring = [({p: pins[p] for p in "abcdef"}, {p: want[p] for p in ("prior", "scan", "window")})
              for pins, want in card if (pins["bank"], pins["tap"], pins["blank"]) == ("11", "11", "0")]
    cal = HERE / "calibration"
    report = dict(calibration=dict(inputs=len(card), partial=sum("x" in "".join(p.values())
                                                                 for p, _ in card)),
                  console=dict(inputs=len(audio)))
    starter = HERE / "edit" / "console.xum"
    report["console"]["before"] = mutations(work / "starter", exe, starter, audio)
    for arm in ("plain", "array"):
        answer = submitted(HERE / "submissions") / arm / "1" / "console.xum"
        equal(answer.read_text().split("{")[0], starter.read_text().split("{")[0], arm)
        report["console"][arm] = replay(work, exe, answer, audio)
        report["calibration"][arm] = replay(work, exe, cal / arm / "calibration.xum", card)
    report["calibration"]["faults"] = mutations(work / "card", exe, cal / "array" / "calibration.xum", card)
    report["calibration"]["wiring"] = replay(work, exe, cal / "wiring.xum", wiring)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        result = check(args.compiler.resolve(strict=True), Path(tmp))
    if args.verify:
        equal(result, json.loads((HERE / "results.json").read_text()), "archive")
    else:
        print(json.dumps(result, indent=2))
