"""Replay the same registered traces at the interpreter and both hardware boundaries."""

from experiments.holdout import submitted
from difflib import SequenceMatcher
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

from experiments.constant_math.hold.checks import invoke, trace
from experiments.constant_math.hold.hardware import FORMATS
from experiments.stage33b.__main__ import run
from experiments.stage39c import require
from experiments.stage110hold.hardware import hardware
from .fixtures import EDIT_WIDTHS, FAULTS, HOLD_WIDTHS, dispatch, scan

HERE = Path(__file__).resolve().parent
LIB = HERE.parent / "lib"
ARMS = ("inline", "trial")


def command(compiler, source, arm):
    return [compiler, source] + (["--library-root", LIB] if arm == "trial" else [])


def check_children(case, arm, top, definitions):
    if arm == "inline":
        require(len(definitions) == 1, "unexpected dependency")
        return
    children = [definitions[i["definition"]] for i in top["instances"].values()]
    expected = {LIB / "trial" / f"{name}.xum"
                for name in ("pop_count", "priority_encoder", "magnitude")}
    require(len(children) == 3 and {Path(d["source"]) for d in children} == expected,
            "incorrect trial dependencies")
    require(all(d["parameters"] == case.params for d in children), "unexpected specialization")


def simulate(work, args, case):
    inputs = "".join(json.dumps(row) + "\n" for row in case.rows)
    return invoke(work, [*args, "--sim", "-"], inputs)


def replay(work, args, case):
    sim = simulate(work, args, case)
    require(not sim.returncode, sim.stderr)
    require([json.loads(s) for s in sim.stdout.splitlines()] == trace(case), case.params)
    notices = sim.stderr.splitlines()
    require(all("NOTICE N_UNVERIFIED_PARAMS:" in line for line in notices), notices)
    return len(notices)


def check_ports(case, top):
    require(top["parameters"] == case.params, top["parameters"])
    widths = {"clk": 1, **case.inputs, **case.outputs}
    pins = {name: sig for name, sig in top["signals"].items() if sig["direction"] is not None}
    order = sorted(pins, key=lambda name: (pins[name]["at"]["line"], pins[name]["at"]["column"]))
    require(order == list(widths), order)
    for name, width in widths.items():
        role = "output" if name in case.outputs else "input"
        typ = f"uint[{width}]"
        if name == "clk":
            typ = "clock"
        elif name in ("error_in", "skew"):
            typ = f"sint[{width}]"
        elif name in ("rst", "take", "present", "alarm", "confirmed"):
            typ = "bit"
        pin = pins[name]
        require((pin["role"], pin["width"], pin["type"]) == (role, width, typ), pin)


def synthesized(work, args, case):
    costs = {}
    for fmt in FORMATS:
        cost = hardware(work, args, case, fmt)
        # stage110hold exports this exact scalarized post-synthesis simulation view.
        log = run(work, "yosys", "-p", "read_json after.json; ltp -noff")
        length, = re.findall(rf"Longest topological path in {case.top} \(length=(\d+)\):", log)
        costs[fmt] = dict(**cost, length=int(length))
    return costs


def evaluate(work, compiler, path, arm, case):
    source = work / f"{case.top}.xum"
    source.write_bytes(path.read_bytes())
    args = [*command(compiler, source.name, arm), "-P", f"W={case.params['W']}"]
    result = invoke(work, [*args, "--emit", "ir"])
    require(not result.returncode, result.stderr)
    graph = json.loads(result.stdout)
    definitions = graph.get("definitions", {case.top: graph})
    top = definitions[case.top]
    check_ports(case, top)
    check_children(case, arm, top, definitions)
    state = sum(s["width"] for d in definitions.values() for s in d["signals"].values()
                if s["role"] == "register")
    require(state == sum(case.outputs.values()), state)
    notices = replay(work, args, case)
    outside = arm == "trial" and case.params["W"] in (13, 21, 33)
    require(notices == (3 if outside else 0), notices)
    return dict(cycles=len(case.rows), state=state, notices=notices,
                formats=synthesized(work, args, case))


def first_difference(work, args, original, altered):
    index, expected, actual = next(
        (k, row["expect"], bad["expect"])
        for k, (row, bad) in enumerate(zip(original.rows, altered.rows, strict=True), 1)
        if row["expect"] != bad["expect"])
    mismatches = [f"sample {index} phase=after signal={name} expected={value} actual={actual[name]}"
                  for name, value in expected.items() if value != actual[name]]
    failed = simulate(work, args, original)
    require(failed.returncode == 1 and "E_MISMATCH:" in failed.stderr
            and any(message in failed.stderr for message in mismatches), failed.stderr)
    return failed.stderr.strip()


def faults(work, compiler, arm):
    original = scan(3)
    source = (HERE / "scan" / f"{arm}.xum").read_text()
    top = work / "scan.xum"
    args = command(compiler, top.name, arm)
    mutations = {
        "masked_count": (("data_in = delta", "data_in = active") if arm == "trial" else
                         ("bit_at(delta, i)", "bit_at(active, i)")),
        "wrong_zone": ("delta & zone", "delta & prior"),
        "unsigned": (("let size = absolute.magnitude" if arm == "trial" else
                      "let size = error_in < 0 ? (0 -% raw) : raw"), "let size = as_uint(error_in)"),
        "exclusive": ("size >= threshold", "size > threshold"),
    }
    report = {}
    for fault in FAULTS:
        old, new = mutations[fault]
        require(source.count(old) == 1, old)
        top.write_text(source.replace(old, new))
        bad = scan(3, fault)
        error = first_difference(work, args, original, bad)
        replay(work, args, bad)
        report[fault] = dict(error=error, formats=synthesized(work, args, bad))
        top.write_text(source)
        replay(work, args, original)
    return report


def edits(work, compiler, arm):
    template = (HERE / "edit/dispatch.xum").read_text()
    root = submitted(HERE / "answers") / arm
    attempts = sorted(d for d in root.iterdir() if d.is_dir())
    require(1 <= len(attempts) <= 3, "invalid attempt count")
    total_ns = 0
    public = []
    for index, folder in enumerate(attempts, 1):
        require(str(index) == folder.name, "missing attempt")
        path = folder / "dispatch.xum"
        text = path.read_text()
        elapsed = int((folder / "end").read_text()) - int((folder / "start").read_text())
        require(elapsed > 0, "invalid time")
        total_ns += elapsed
        (work / path.name).write_text(text)
        result = invoke(work, [*command(compiler, path.name, arm), "--emit", "ir"])
        require(bool(result.returncode) == (index < len(attempts)), result.stderr)
        diff = SequenceMatcher(None, template.splitlines(), text.splitlines()).get_opcodes()
        prefix = template[:template.index("        next free_q")]
        suffix = template[template.index("        drive available"):]
        scope_ok = prefix in text and text.endswith(suffix)
        public.append(dict(ns=elapsed, exit=result.returncode, diagnostic=result.stderr.strip(),
                           scope_ok=scope_ok, added=sum(d-c for t, _, _, c, d in diff if t != "equal"),
                           removed=sum(b-a for t, a, b, _, _ in diff if t != "equal")))
    require(total_ns <= 900 * 10**9 and scope_ok, public)
    return dict(public=public, total_ns=total_ns, hidden={
        w: evaluate(work, compiler, path, arm, dispatch(w)) for w in EDIT_WIDTHS})


def main(compiler):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        template = HERE / "edit/dispatch.xum"
        (work / template.name).write_bytes(template.read_bytes())
        before = simulate(work, [compiler, template.name], dispatch(5))
        require(before.returncode and "sample 3 phase=after signal=available expected=0 actual=1"
                in before.stderr, before.stderr)
        result = {"baseline": before.stderr.strip()}
        for arm in ARMS:
            path = HERE / "scan" / f"{arm}.xum"
            result[arm] = dict(
                hold={w: evaluate(work, compiler, path, arm, scan(w)) for w in HOLD_WIDTHS},
                faults=faults(work, compiler, arm),
                edit=edits(work, compiler, arm))
        return result


if __name__ == "__main__":
    print(json.dumps(main(Path(sys.argv[1]).resolve(strict=True)), indent=2, sort_keys=True))
