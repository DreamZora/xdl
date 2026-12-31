"""Replay framed streams against a bit queue and measure both ready paths."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report, save_report
from experiments.stage78lang.replay import bench, call, compare, interpreter, require, word
from experiments.stage91.widths.cost import run_xumi
from experiments.stage92.delay import Case, replace
from experiments.stage92.mask.replay import FORMATS, gate_cost, simulate
from .oracle import WIDTHS, vectors


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
LIB = HERE / "lib"
BODY = Path("trial/gearbox.xum")
BASE = "698104c8"
REPORT = HERE / "results.json"


def replay(work, cmd, case, *, faulty=False):
    observed = interpreter(work, cmd, case.outputs, case.rows)
    diff = compare(case.rows, observed)
    require(bool(diff) == faulty, (case.name, diff))
    lines = ["".join(word(pins[k], w) for k, w in case.inputs.items()) for pins, _ in case.rows]
    (work / "rows.txt").write_text("\n".join(lines) + "\n")
    (work / "bench.v").write_text(bench(case.inputs, case.outputs, case.top, len(lines)))
    costs, cold = {}, {}
    for fmt in FORMATS:
        costs[fmt], sources = gate_cost(work, cmd, case.top, fmt, case.inputs, case.outputs)
        for source in sources:
            for event, (got, expected) in enumerate(
                    zip(simulate(work, source, case.top), observed, strict=True), 1):
                actual = dict(zip(case.outputs, got.split(), strict=True))
                if actual != expected:
                    # A fault may make a signal constant. Synthesis then removes
                    # its uninitialized register. Record that cold pin separately.
                    require(faulty and event == 1 and source == "mapped.v",
                            (case.name, fmt, source, event, actual, expected))
                    ports = json.loads((work / "generic.json").read_bytes())["modules"][case.top]["ports"]
                    cold[fmt] = {k: v for k, v in actual.items() if v != expected[k]}
                    for pin, bits in cold[fmt].items():
                        require(ports[pin]["bits"] == list(reversed(bits)), (pin, bits, fmt))
    return dict(differences=diff, mapped_cold=cold) if faulty else costs


def changed_root(work, source):
    folder = work / "lib"
    (folder / "trial").mkdir(parents=True, exist_ok=True)
    (folder / "trial/streams.xum").write_bytes((LIB / "trial/streams.xum").read_bytes())
    (folder / BODY).write_text(source)
    return folder


def errors(work, exe):
    cmd = [exe, HERE / "packetizer.xum", "--emit", "signature"]

    def failure(*args, code):
        text = call(work, *cmd, *args, fails=True)
        require(code in text, text)
        return text.replace(str(HERE), "<gear>").replace(str(work), "<work>")

    root = ["--library-root", LIB]
    run_xumi(work, *cmd, *root, "-P", "I=33", "-P", "O=1", notice=True)
    misuse = replace((LIB / BODY).read_text(), "valid = full_word", "valid = !rst & full_word")
    return dict(unbound=failure(code="E_IMPORT"),
                zero_in=failure(*root, "-P", "I=0", code="E_PARAM"),
                zero_out=failure(*root, "-P", "O=0", code="E_PARAM"),
                reset_data=failure("--library-root", changed_root(work, misuse), code="E_RESET"))


def run(work, exe):
    data = dict(errors=errors(work, exe), cases={}, faults={})
    old = call(ROOT, "git", "show", f"{BASE}:{(LIB / BODY).relative_to(ROOT).with_suffix('.xdl')}")
    previous = changed_root(work, old)
    for dims in (*WIDTHS, (8, 8, True)):
        i, o = dims[:2]
        loop = len(dims) == 3
        top = "serial_loop" if loop else "packetizer"
        params = dict(W=i) if loop else dict(I=i, O=o)
        src = HERE / (top + ".xum")
        inputs, outputs, rows, counts = vectors(*dims)
        name = top if loop else f"{i}-{o}"
        case = Case(name, top, src.read_text(), inputs, outputs, params, rows, counts)
        entry = data["cases"][name] = dict(params=params, counts=counts, samples=len(rows) // 2)
        base_cmd = [exe, src]
        for k, v in params.items():
            base_cmd += ["-P", f"{k}={v}"]
        for label, library in ((BASE, previous), ("selected", LIB)):
            cmd = [*base_cmd, "--library-root", library]
            entry[label] = replay(work, cmd, case)
        if loop:
            # The serial line is the only data link between the two halves.
            bad = work / src.name
            bad.write_text(replace(case.source, "data_in = tx.data_out", "data_in = 0"))
            data["faults"]["serial_grounded"] = replay(
                work, [exe, bad, "--library-root", LIB], case, faulty=True)

    cmd = [exe, HERE / "packetizer.xum", "--library-root", LIB]
    call(work, *cmd, "--sim", HERE / "packetizer.jsonl")
    inputs, outputs, rows, counts = vectors(3, 8)
    case = Case("3-8", "packetizer", (HERE / "packetizer.xum").read_text(), inputs, outputs,
                dict(I=3, O=8), rows, counts)
    for name, old, new in (
        ("wrong_head", "slice(buffer, O - 1, 0)", "slice(buffer, O, 1)"),
        ("tail_lost", "push ? last_in", "push ? 0"),
        ("early_pop", "let pop = valid & ready_out", "let pop = valid"),
        ("lost_replace", "push ? appended", "push ? (pop ? kept : appended)"),
    ):
        broken = changed_root(work, replace((LIB / BODY).read_text(), old, new))
        data["faults"][name] = replay(work, [*cmd[:-1], broken], case, faulty=True)
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    parser.add_argument("--write", type=new_report, metavar="NEW_FILE")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        data = run(Path(tmp), args.compiler.resolve(strict=True))
    if args.write:
        save_report(args.write, json.dumps(data, indent=2) + "\n")
    else:
        # Compare every field to the sealed result; only the source suffix changed.
        errors = data["errors"]
        require(all(".xdl" not in msg for msg in errors.values()), errors)
        archived = {k: msg.replace(".xum:", ".xdl:") for k, msg in errors.items()}
        require(dict(data, errors=archived) == json.loads(REPORT.read_bytes()), "replay differs from results.json")
    print(sum(c["samples"] for c in data["cases"].values()), "rising edges per implementation,",
          len(data["faults"]), "detected mutations,", len(data["errors"]), "rejections")


if __name__ == "__main__":
    main()
