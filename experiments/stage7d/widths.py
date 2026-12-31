"""Check exact and mixed-width graphs on Rust and both RTL dialects."""

import argparse
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ..stage5.runner import edit
from ..stage6a.oracle import _check, vectors_text, verify_trace
from ..stage7a.runner import invoke, success
from ..syntax.check import simulate
from ..syntax.verilog_probes import SIZING, vectors as sizing_vectors
from ..syntax.verify_rtl import ToolFailure, write_dut
from .measure import digest

WIDTHS = (1, 31, 32, 33, 63, 64, 65, 127, 128, 129, 257)

# No W+1 intermediate here, even for carry. Sizing separately crosses
# the word boundary with W+1-bit additions and 2*W+1-bit concatenations.
WORD = """module Word[W: pos = 8](
    in a: uint[W], in b: uint[W], out wrapped: uint[W], out diff: uint[W],
    out carry: bit, out sign_bit: bit, out overflow: bit, out signed_lt: bit
) {
    let total = a +% b
    let negative = bit_at(a, W - 1)
    drive wrapped = total
    drive diff = a -% b
    drive carry = total < a
    drive sign_bit = bit_at(total, W - 1)
    drive overflow = bit_at((a ^ total) & (b ^ total), W - 1)
    drive signed_lt = (negative != bit_at(b, W - 1)) ? negative : (a < b)
}"""


def word_vectors(w):
    limit = 1 << w
    half = limit // 2

    def signed(v):
        return v if v < half else v - limit

    values = sorted({0, 1, half - 1, half, (half + 1) % limit, limit - 2, limit - 1})
    for a, b in product(values, repeat=2):
        result = (a + b) % limit
        yield dict(a=a, b=b), dict(
            wrapped=result, diff=(a - b) % limit, carry=(a + b) // limit,
            sign_bit=int(result >= half), overflow=int(signed(result) != signed(a) + signed(b)),
            signed_lt=int(signed(a) < signed(b)))


def cases(w):
    yield SimpleNamespace(name="Word", source=WORD, inputs=dict(a=w, b=w),
                          outputs=dict(wrapped=w, diff=w, carry=1, sign_bit=1, overflow=1, signed_lt=1),
                          domains={}, latch=None, vectors=list(word_vectors(w)))
    yield SimpleNamespace(name="Sizing", source=SIZING, inputs=dict(a=w, b=w, choose=1),
                          outputs=dict(wrap_sum=w+1, diff_sum=w+1, mixed=w+1, selected=w+1,
                                       flags=2, joined=2*w+1),
                          domains={}, latch=None, vectors=list(sizing_vectors(w)))


def verify_events(case, stdout):
    # Both circuits are combinational. Each input is a complete observation
    # on the mask-tracking path as well as on the implicit-step path.
    lines = stdout.splitlines()
    n = len(case.vectors)
    if len(lines) != n + 1:
        raise ValueError(f"expected {n} events plus completion, got {len(lines)} lines")
    for i, ((inputs, after), line) in enumerate(zip(case.vectors, lines[:-1], strict=True), 1):
        _check(line, dict(event=i, after=after), f"event {i} inputs={inputs}")
    _check(lines[-1], dict(engine="interpreter", status="ok", events=n, checked=n), "completion")


def lost_carry(work, cmd, case, path):
    # The first wrap is 1 + (2**64 - 1). Require this mismatch on all four paths.
    path.write_text(edit(case.source, "total < a", "0"))
    for mode, where in (("--sim", "sample 14 phase=after"), ("--events", "event 14")):
        result = invoke(work, cmd, mode, "vectors.jsonl")
        fault = f"Word.xum:9:19: E_MISMATCH: {where} signal=carry expected=1 actual=0 inputs="
        if (result.returncode != 1 or len(result.stdout.splitlines()) != 13
                or not result.stderr.startswith(fault)):
            raise ValueError(f"unexpected {mode} carry diagnostic: {result.stderr[:300]}")
    for target in ("sv", "v"):
        write_dut(work, success(invoke(work, cmd, "--emit", target)), target)
        try:
            simulate(work, case, case.vectors, target)
        except ToolFailure as exc:
            if exc.tool != "vvp" or "sample 14: carry=0 expected_carry=1 " not in str(exc):
                raise
        else:
            raise ValueError(f"{target} missed the lost carry")


def check(work, compiler, case, w):
    path = work / f"{case.name}.xum"
    path.write_text(case.source)
    cmd = [compiler, path.name, "-P", f"W={w}"]
    (work / "vectors.jsonl").write_text(vectors_text(case))
    verify_trace(case, success(invoke(work, cmd, "--sim", "vectors.jsonl")))
    verify_events(case, success(invoke(work, cmd, "--events", "vectors.jsonl")))
    for target in ("sv", "v"):
        write_dut(work, success(invoke(work, cmd, "--emit", target)), target)
        simulate(work, case, case.vectors, target)
    if case.name == "Word" and w == 64:
        lost_carry(work, cmd, case, path)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", required=True, type=Path)
    compiler = cli.parse_args().compiler.resolve(strict=True)
    before = digest(compiler)
    count = samples = 0
    with TemporaryDirectory() as tmp:
        for w in WIDTHS:
            for case in cases(w):
                try:
                    check(Path(tmp), compiler, case, w)
                except (ValueError, RuntimeError) as exc:
                    raise RuntimeError(f"{case.name} W={w}: {exc}") from exc
                count += 1
                samples += len(case.vectors)
    if digest(compiler) != before:
        raise ValueError("compiler changed during run")
    print(f"{count} configurations, {samples} samples each on --sim, --events, SV and V")
    print(f"Word W=64 carry fault detected at sample 14 on all four paths, compiler sha256 {before}")


if __name__ == "__main__":
    main()
