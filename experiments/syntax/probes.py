"""Independent boundary cases and error-injection controls. Requires Icarus."""

from pathlib import Path
from tempfile import TemporaryDirectory

from . import check_channels, check_fifo, check_ram
from .cases_blink import parameters, trace
from .cases_flow import buffer, pipeline
from .cases_fsm import arbiter
from .check import simulate
from .frontend import compile_source, tokenize
from .suite import VARIANTS
from .verify_rtl import ROOT, ToolFailure, run


def source(circuit, variant):
    return (ROOT / "examples" / circuit / f"{variant}.xdl").read_text()


def mutate(text, before, after):
    if text.count(before) != 1:
        raise AssertionError(f"expected one mutation site for {before!r}")
    return text.replace(before, after)


def exercise(work, design, vectors, mismatch=None):
    (work / "dut.sv").write_text(design.rtl())
    try:
        simulate(work, design, vectors)
    except ToolFailure as exc:
        if exc.tool == "vvp" and exc.code == 1 and mismatch and mismatch in str(exc):
            return
        raise
    if mismatch:
        raise AssertionError(f"mutation escaped: expected {mismatch}")


def boundaries(work, variant):
    adder = source("adder", variant)
    if compile_source(adder).rtl() != compile_source(adder, {"W": 8}).rtl():
        raise AssertionError("explicit and implicit defaults differ")
    mask = (1 << 65) - 1
    values = (0, 1, 1 << 64, mask)
    vectors = [
        (dict(a=a, b=b, cin=c), dict(sum_out=(a+b+c) & mask, carry=(a+b+c) >> 65))
        for a in values for b in values for c in (0, 1)
    ]
    exercise(work, compile_source(adder, {"W": 65}), vectors)
    # Widen only after wrapping. Sample 15 adds 1 to the largest 65-bit input.
    lost = mutate(adder, "a +& b", "(a +% b) +& 0")
    exercise(work, compile_source(lost, {"W": 65}), vectors,
             "sample 15: carry=0 expected_carry=1")

    # Known mismatching bits can decide != even when other bits are unknown.
    encoder = compile_source(source("encoder", variant))
    (work / "dut.sv").write_text(encoder.rtl())
    (work / "tb.sv").write_text("""
module tb;
    logic [3:0] req;
    wire valid;
    Encoder dut(.req(req), .valid(valid));
    initial begin
        req = 4'b00x0; #1; if (valid !== 1'bx) $fatal(1, "lost X");
        req = 4'b00z0; #1; if (valid !== 1'bx) $fatal(1, "lost Z");
        req = 4'b01x0; #1; if (valid !== 1'b1) $fatal(1, "known mismatch");
        $display("PASS");
    end
endmodule
""")
    run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", "dut.sv", "tb.sv")
    if "PASS" not in run(work, "vvp", "sim").splitlines():
        raise AssertionError("unknown-value test did not complete")


def edits(work, variant):
    blink = source("blink", variant)
    # Remove the non-terminal counter increment. A branch can legally hold.
    omitted, expected = {
        "next": ("next count = tick ? 0 : count +% 1", "E_MISSING"),
        "clocked": ("count <- count +% 1", None),
        "step": ("count +% 1, ", "E_TYPE"),
    }[variant]
    changed = blink.replace(omitted, "")
    if expected:
        try:
            compile_source(changed, parameters(3))
        except ValueError as exc:
            if expected not in str(exc):
                raise
        else:
            raise AssertionError("removed state update accepted")
    else:
        exercise(work, compile_source(changed, parameters(3)), list(trace(3)), "sample 6: led=")

    original = source("arbiter", variant)
    updated = original.replace("out grant_a: bit, out grant_b: bit",
                               "out grant_b: bit, out grant_a: bit")
    if updated == original:
        raise AssertionError("arbiter declaration changed")
    exercise(work, compile_source(updated), list(arbiter()),
             "sample 2: grant_b=" if variant == "step" else None)

    # Swap actual drivers while preserving port names and declaration order.
    if variant == "step":
        swapped = mutate(original, "emit (won_a, won_b)", "emit (won_b, won_a)")
    else:
        swapped = mutate(original, "grant_a = won_a", "grant_a = won_b")
        swapped = mutate(swapped, "grant_b = won_b", "grant_b = won_a")
    exercise(work, compile_source(swapped), list(arbiter()),
             "sample 2: grant_a=0 expected_grant_a=1")

    # Advance only the valid bit by one cycle. Keep both payload stages.
    original = source("pipeline", variant)
    if variant == "step":
        early = mutate(original, "emit (v2,", "emit (v1,")
    else:
        early = mutate(original, "valid_out = v2", "valid_out = v1")
    exercise(work, compile_source(early), list(pipeline(8)),
             "sample 3: valid_out=1 expected_valid_out=0")


def enable_pipeline(work, variant):
    original = source("pipeline", variant)
    text = original.replace("in rst: bit,", "in rst: bit, in enable: bit,")
    if variant == "next":
        for reg, rhs in (("v1", "valid_in"), ("v2", "v1"), ("d1", "data_in"), ("d2", "d1")):
            text = text.replace(f"next {reg} = {rhs}", f"next {reg} = enable ? {rhs} : {reg}")
    elif variant == "clocked":
        text = text.replace("v1 <-", "if enable { v1 <-").replace("d2 <- d1", "d2 <- d1 }")
    else:
        old = "(valid_in, v1, data_in, d1)"
        text = text.replace(old, f"enable ? {old} : (v1, v2, d1, d2)")

    # Retain the previous two accepted samples, including bubbles.
    history = [None, None]
    vectors = []
    for i in range(64):
        rst = int(i in (0, 11, 31))
        enable = int(i % 4 < 2)
        valid = int(i % 5 != 0)
        if rst:
            history = [None, None]
        elif enable:
            history = [history[1], i if valid else None]
        vectors.append((dict(rst=rst, enable=enable, valid_in=valid, data_in=i),
                        dict(valid_out=int(history[0] is not None), data_out=history[0] or 0)))
    exercise(work, compile_source(text), vectors)
    return len(tokenize(text)) - len(tokenize(original))


def storage_faults(work):
    # Run the same independent benches against well-typed but incorrect XDL.
    fifo = source("storage", "fifo")
    for edit, replacement, mismatch in (
        ("count != D", "count != 0 | count == 0", "sample 4: ready_in=1 expected_ready_in=0"),
        ("head == D - 1", "head == D", "sample 25: data_out=00000000 expected_data_out=00000101"),
    ):
        design = compile_source(mutate(fifo, edit, replacement), {"D": 3, "W": 8})
        exercise(work, design, list(check_fifo.vectors(8, 3)), mismatch)
        print(f"Fifo mutation detected at {mismatch}")

    for circuit, edit, replacement, bench, mismatch in (
        ("ram", "read_old", "read_new", check_ram.testbench(8, 5, "read_old")[0],
         "sample 3 q=x1x1x1x1 expected=xxxxxxxx"),
        ("event", "accept link(ready_out)", "accept link(1)",
         check_channels.testbench("EventBridge", 1, 1), "withdrew blocked item 0"),
        ("async_fifo", "drive data_out = link.data",
         "drive data_out = link.valid ? link.data ^ 1 : 0",
         check_channels.testbench("AsyncFifo", 8, 4), "item 0: data="),
    ):
        altered = mutate(source("storage", circuit), edit, replacement)
        (work / "dut.sv").write_text(compile_source(altered).rtl())
        (work / "tb.sv").write_text(bench)
        run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", "dut.sv", "tb.sv")
        try:
            run(work, "vvp", "sim")
        except ToolFailure as exc:
            if exc.tool != "vvp" or exc.code != 1 or mismatch not in str(exc):
                raise
            print(f"{circuit} mutation detected: {mismatch}")
        else:
            raise AssertionError(f"{circuit} mutation escaped: expected {mismatch}")


def main():
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        for variant in VARIANTS:
            boundaries(work, variant)
            edits(work, variant)
            extra = enable_pipeline(work, variant)
            print(f"{variant}: boundaries, mutation controls and pipeline enable passed (+{extra} tokens)")
        print("All variants detected swapped grants at sample 2, early valid at 3, lost carry at 15")
        bad = source("elastic", "next").replace(
            "full ? payload : 0", "(full & (valid_in | !ready_out)) ? payload : 0"
        )
        exercise(work, compile_source(bad), list(buffer(8, 1)), "sample 11: data_out=")
        print("Negative control: bad handshake data detected before edge 11")
        storage_faults(work)


if __name__ == "__main__":
    main()
