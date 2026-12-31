"""Replay the independent Gray-code migration and the two isolated edits."""
from experiments.holdout import submitted
from difflib import SequenceMatcher
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from experiments.constant_math.hold.checks import invoke, trace
from experiments.constant_math.hold.hardware import FORMATS
from experiments.stage39c import require
from .hardware import hardware
from .fixtures import EDIT_WIDTHS, FAULTS, HOLD_WIDTHS, packet, ring

HERE = Path(__file__).resolve().parent
LIB = HERE.parent / "stage110/coding/lib"
ARMS = ("inline", "coding")


def build(compiler, source, arm):
    return [compiler, source] + (["--library-root", LIB] if arm == "coding" else [])


def simulate(work, args, case):
    inputs = "".join(json.dumps(row) + "\n" for row in case.rows)
    return invoke(work, [*args, "--sim", "-"], inputs)


def check(work, compiler, path, arm, case):
    source = work / f"{case.top}.xum"
    source.write_bytes(path.read_bytes())
    args = [*build(compiler, source.name, arm), "-P", f"W={case.params['W']}"]
    result = invoke(work, [*args, "--emit", "ir"])
    require(not result.returncode, result.stderr)
    ir = json.loads(result.stdout)
    definitions = ir.get("definitions", {case.top: ir})
    top = definitions[case.top]
    inputs = {"clk": 1, **case.inputs}
    for role, expected in [("input", inputs), ("output", case.outputs)]:
        pins = {n: s["width"] for n, s in top["signals"].items() if s["role"] == role}
        require(pins == expected, pins)
    ports = [n for n, s in top["signals"].items() if s.get("direction") is not None]
    ports.sort(key=lambda n: tuple(top["signals"][n]["at"][k] for k in ("line", "column")))
    require(ports == list(inputs) + list(case.outputs), ports)
    state = sum(s["width"] for d in definitions.values() for s in d["signals"].values()
                if s["role"] == "register")
    require(state == sum(case.outputs.values()), state)
    if arm == "coding":
        children = [definitions[i["definition"]] for i in top["instances"].values()]
        require(len(children) == 2 and all(d["parameters"] == case.params for d in children),
                "unexpected child parameters")
        require({Path(d["source"]) for d in children} == {
            LIB / "trial/binary_to_gray.xum", LIB / "trial/gray_to_binary.xum"}, "wrong library")
    else:
        require(len(definitions) == 1, "unexpected inline dependency")
    trial = simulate(work, args, case)
    require(not trial.returncode, trial.stderr)
    require([json.loads(s) for s in trial.stdout.splitlines()] == trace(case), case.params)
    notices = trial.stderr.splitlines()
    outside = arm == "coding" and case.params["W"] in (11, 13, 67)
    require(len(notices) == (2 if outside else 0)
            and all("NOTICE N_UNVERIFIED_PARAMS:" in s for s in notices), notices)
    costs = {fmt: hardware(work, args, case, fmt) for fmt in FORMATS}
    return dict(samples=len(case.rows), state=state, notices=len(notices), formats=costs)


def faults(work, compiler):
    correct = (HERE / "ring/coding.xum").read_text()
    top = work / "ring.xum"
    args = build(compiler, top.name, "coding")
    original = ring(5)
    mutations = {
        "source": ("let loc = rx.binary", "let loc = command"),
        "wrap": ("command +% 1", "command +% 0"),
        "endpoint": ("loc <= zone_hi", "loc < zone_hi"),
    }
    report = {}
    for fault in FAULTS:
        old, new = mutations[fault]
        require(correct.count(old) == 1, old)
        top.write_text(correct.replace(old, new))
        rejected = simulate(work, args, original)
        altered = ring(5, fault)
        index, before, after = next((i, a["expect"], b["expect"])
                                    for i, (a, b) in enumerate(zip(original.rows, altered.rows, strict=True), 1)
                                    if a["expect"] != b["expect"])
        valid = [f"sample {index} phase=after signal={k} expected={v} actual={after[k]}"
                 for k, v in before.items() if v != after[k]]
        require(rejected.returncode and "E_MISMATCH:" in rejected.stderr and
                any(text in rejected.stderr for text in valid), (rejected.stderr, valid))
        bad = simulate(work, args, altered)
        require(not bad.returncode and [json.loads(s) for s in bad.stdout.splitlines()] == trace(altered),
                bad.stderr)
        for fmt in FORMATS:
            hardware(work, args, altered, fmt)
        report[fault] = rejected.stderr.strip()
        top.write_text(correct)
        restored = simulate(work, args, original)
        require(not restored.returncode and
                [json.loads(s) for s in restored.stdout.splitlines()] == trace(original), restored.stderr)
    return report


def edits(work, compiler, arm):
    template = (HERE / "edit/packet.xum").read_text()
    folder = submitted(HERE / "answers") / arm
    public, total_ns = [], 0
    for index in (1, 2):
        original = folder / str(index)
        source = original / "packet.xum"
        text = source.read_text()
        elapsed = int((original / "end").read_text()) - int((original / "start").read_text())
        require(elapsed > 0, "missing start or end time")
        total_ns += elapsed
        (work / source.name).write_text(text)
        result = invoke(work, [*build(compiler, source.name, arm), "--emit", "ir"])
        changes = SequenceMatcher(None, template.splitlines(), text.splitlines()).get_opcodes()
        require((index == 1 and result.returncode and "E_SYNTAX" in result.stderr) or
                (index == 2 and not result.returncode), result.stderr)
        public.append(dict(ns=elapsed, exit=result.returncode, diagnostic=result.stderr.strip(),
                           added=sum(d-c for t, _, _, c, d in changes if t != "equal"),
                           removed=sum(b-a for t, a, b, _, _ in changes if t != "equal")))
    require(total_ns <= 900 * 10**9, total_ns)
    require(text[text.index("module packet"):].startswith(template[:template.index("    sync")]),
            "edited interface")
    require(text.endswith(template[template.index("        drive send_code"):]), "changed output wires")
    return dict(public=public, total_ns=total_ns, hidden={
        w: check(work, compiler, source, arm, packet(w)) for w in EDIT_WIDTHS})


def main(compiler):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        result = {}
        for arm in ARMS:
            path = HERE / "ring" / (arm + ".xum")
            result[arm] = {"hold": {w: check(work, compiler, path, arm, ring(w)) for w in HOLD_WIDTHS},
                           "edit": edits(work, compiler, arm)}
        result["serial"] = {"hold": {
            w: check(work, compiler, HERE / "ring/serial.xum", "serial", ring(w)) for w in HOLD_WIDTHS
        }}
        result["faults"] = faults(work, compiler)
        return result


if __name__ == "__main__":
    print(json.dumps(main(Path(sys.argv[1]).resolve(strict=True)), indent=2, sort_keys=True))
