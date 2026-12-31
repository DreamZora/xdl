"""Compare the original and current library on identical width and unknown-bit inputs."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage5.runner import edit
from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest, version
from ..stage13.cases import narrow
from ..stage13.hardware import FORMATS, replay
from ..stage13.replay import prepare, simulate
from . import BEFORE, CURRENT, HERE
from .levels import check_trace, events, patterns, write_bench

WIDTHS = ((3, 2), (4, 2), (5, 4), (7, 3), (9, 8), (10, 8), (13, 7), (26, 8), (65, 64), (129, 128))


def check(work, compiler, orc, case, historical, words, expected):
    cmd, _ = prepare(work, compiler, case, historical=historical)
    w, n = case.params.values()
    result = dict(interpreter=simulate(work, cmd, "interpreter", case, None))
    jit = [orc, *cmd[1:]]
    if w > 128:
        error = invoke(work, jit, "--sim", "vectors.jsonl", "--engine", "orc")
        if error.returncode != 1 or error.stdout or "E_TARGET" not in error.stderr or "129 bits" not in error.stderr:
            raise ValueError(f"wrong ORC refusal {error.stderr}")
        result["orc"] = "E_TARGET"
    else:
        result["orc"] = simulate(work, jit, "orc", case, None)
    events(work, compiler, w, n, words)
    for target in FORMATS:
        code = success(invoke(work, cmd, "--emit", target))
        cost = replay(work, case, target, code, None)
        # The shared replay helper overwrites dut.v with the mapped design.
        if target in ("sv", "v"):
            raw = "source." + target
            (work / raw).write_text(code)
        else:
            raw = "raw.v"
        before = check_trace(work, raw, words, expected)
        after = check_trace(work, "mapped.v", words, expected)
        if before != after:
            raise ValueError(f"unexpected {target} four-state drift")
        result[target] = cost
    return result


def run(compiler, orc):
    tools = dict(compiler=digest(compiler), orc=digest(orc), yosys=version("yosys", "-V"),
                 iverilog=version("iverilog", "-V"))
    hashes = dict(before=digest(BEFORE), after=digest(CURRENT), probe=digest(HERE / "Probe.xum"))
    records = {}
    for w, n in WIDTHS:
        with TemporaryDirectory(prefix="xumi-narrow-") as tmp:
            work = Path(tmp)
            case = narrow(w, n)
            words = patterns(w)
            expected = write_bench(work, w, n, words)
            before, after = [check(work, compiler, orc, case, old, words, expected) for old in (True, False)]
            for target in FORMATS:
                cost = dict(before[target])
                if w == n + 1:
                    cost["combinational"] -= 3
                    cost["depth"] -= 2
                if after[target] != cost:
                    raise ValueError(f"{w}/{n} {target} {after[target]} expected {cost}")
            records[case.key] = dict(before=before, after=after, known=len(case.vectors),
                                     vectors=digest(work / "vectors.jsonl"), levels=len(words),
                                     inputs=digest(work / "inputs.mem"), events=digest(work / "events.jsonl"),
                                     expected=sha256(("\n".join(expected)+"\n").encode()).hexdigest())
            print(case.key, len(case.vectors), "known,", len(words), "four-state vectors", flush=True)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        text = edit(BEFORE.read_text(), "(head != 0) & (head != ones)",
                    "slice(data_in, W - 1, N) != slice(data_in, W - 2, N - 1)")
        (work / "XNarrow.xdl").write_text(text)
        events(work, compiler, 4, 2, ["0x10"], mutant=True)
    if (digest(compiler), digest(orc)) != (tools["compiler"], tools["orc"]):
        raise ValueError("compiler changed during replay")
    if hashes != dict(before=digest(BEFORE), after=digest(CURRENT), probe=digest(HERE / "Probe.xum")):
        raise ValueError("library or probe changed during replay")
    return dict(tools=tools, sources=hashes, cases=records,
                rejected=dict(input="0x10", clipped="1", adjacent="x"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--orc", type=Path, required=True)
    parser.add_argument("--json", type=Path, required=True)
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    orc = args.orc.resolve(strict=True)
    if args.json.resolve() in (BEFORE, CURRENT, HERE / "Probe.xum", compiler, orc):
        parser.error("use a separate output path")
    data = run(compiler, orc)
    args.json.write_text(json.dumps(data, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
