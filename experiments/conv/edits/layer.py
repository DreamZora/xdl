"""Alternate the first bias and its rollback, checking both RTLs and all 2,236 cycles."""
import argparse
from fractions import Fraction
import json
from pathlib import Path
import platform
from tempfile import TemporaryDirectory

from ...stage7d.interactive import percentiles
from ...stage7d.long_session import encode
from ...stage7d.measure import digest
from ...stage8b.simulation.trace import samples
from ..oracle import corpus
from ..reference import fixtures
from .session import fingerprint, measure


def reference(rows, adjusted):
    case = fixtures()[0]
    words = list(case.quantized)
    if adjusted:
        for addr in range(0, len(words), 5):
            rounded = round(Fraction((case.sums[addr] + 384) * 3, 256))
            words[addr] = min(127, max(-128, rounded))

    def output(phase):
        if phase and phase["valid_out"]:
            return phase | dict(out_value=words[phase["out_addr"]] & 255)
        return phase

    trace = [dict(sample=i, before=output(r["before"]), after=output(r["after"]))
             for i, r in enumerate(rows, 1)]
    trace.append(dict(engine="interpreter", status="ok", checked=0, samples=len(rows)))
    return trace, words


def report(compiler, rounds):
    identity = digest(compiler)
    rows, _ = corpus(quick=True)
    refs = [reference(rows, adjusted) for adjusted in (False, True)]

    def verify(trace, adjusted):
        want, words = refs[adjusted]
        if len(trace) != len(want):
            raise ValueError("truncated or extra samples")
        if trace != want:
            i = next(i for i, pair in enumerate(zip(trace, want), 1) if pair[0] != pair[1])
            raise ValueError(f"unexpected layer response at record {i}")
        return words

    with TemporaryDirectory() as tmp:
        result = measure(Path(tmp), compiler, rounds, vectors=samples(rows),
                         verify=verify, bias_only=True)
    if digest(compiler) != identity:
        raise ValueError("compiler changed during measurement")
    for label, (trace, _) in zip(("undo_bias", "bias"), refs):
        step = result["steps"][label]
        step["layer_sha256"] = step.pop("tile_sha256")
        if step["trace_sha256"] != fingerprint(encode(trace)):
            raise ValueError("unexpected trace encoding")
    return dict(compiler_sha256=identity, python=platform.python_version(),
                kernel=platform.release(), samples=len(rows), edits=result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--rounds", type=int, default=21)
    dest = parser.add_mutually_exclusive_group()
    dest.add_argument("--json", type=Path)
    dest.add_argument("--summary", type=Path)
    args = parser.parse_args()
    if args.summary:
        data = json.loads(args.summary.read_text())
    else:
        binary = args.compiler.resolve(strict=True)
        if args.rounds < 1 or (args.json and args.json.resolve() == binary):
            parser.error("use positive rounds and a separate report file")
        data = report(binary, args.rounds)
        if args.json:
            args.json.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    for step, groups in data["edits"]["times_ns"].items():
        for mode, values in groups.items():
            print(step, mode, "P50/P95 ms", *(round(t/1e6, 3) for t in percentiles(values)))


if __name__ == "__main__":
    main()
